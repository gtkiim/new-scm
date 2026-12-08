"""실제 SAP HANA에서 읽는 구현 (읽기 전용 계정).

서버와 접속 정보가 준비되면 .env에 SAP_SOURCE=hana 와 HANA_* 값을 넣으면 됩니다.
'python manage.py check_hana'로 접속과 테이블 조회 권한을 먼저 확인하세요.

회사 DB(스키마 HYPT08)에서 확인한 내용
- OWOR.CardCode는 고객이고, 외주업체 거래처코드는 UDF U_OSBPCD에 있음 (SAP_WORK_ORDER_VENDOR_FIELD)
  → 외주업체가 지정된 작업지시만 읽음
- OITM에는 따로 규격 열이 없고 규격이 ItemName 안에 들어 있음 → SAP_ITEM_SPEC_FIELD는 비워 둠
- OWOR에 UpdateDate가 있어 바뀐 것만 읽을 수 있음
- OWOR의 SCM 관련 UDF(SCM전송여부, SCM상태)는 기존 SCM이 쓰는 값. 새 SCM은 읽기만 하므로 건드리지 않음
"""

import re
from datetime import date

from django.conf import settings

from .base import SapSource

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def q(ident):
    """SQL 식별자 따옴표 처리. 설정값으로 들어오는 열 이름을 검증."""
    if not IDENT.match(ident):
        raise ValueError(f"잘못된 식별자: {ident!r}")
    return f'"{ident}"'


class HanaSource(SapSource):
    name = "hana"

    def __init__(self, conf):
        from hdbcli import dbapi

        if not conf["HOST"] or not conf["SCHEMA"]:
            raise RuntimeError("HANA_HOST와 HANA_SCHEMA를 설정해 주세요.")
        self.schema = q(conf["SCHEMA"])
        self.conn = dbapi.connect(
            address=conf["HOST"],
            port=conf["PORT"],
            user=conf["USER"],
            password=conf["PASSWORD"],
            encrypt=conf["ENCRYPT"],
            sslValidateCertificate=conf["SSL_VALIDATE_CERTIFICATE"],
        )
        # 실수로라도 쓰지 않도록 읽기 전용 트랜잭션으로 둠
        cur = self.conn.cursor()
        try:
            cur.execute("SET TRANSACTION READ ONLY")
        except Exception:
            pass
        finally:
            cur.close()

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    def t(self, table):
        return f"{self.schema}.{q(table)}"

    def _query(self, sql, params=()):
        cur = self.conn.cursor()
        try:
            cur.execute(sql, params)
            cols = [c[0] for c in cur.description]
            for row in cur.fetchall():
                yield dict(zip(cols, row))
        finally:
            cur.close()

    def partners(self, updated_since):
        sql = (
            f'SELECT "CardCode","CardName","CardType","GroupCode","validFor","frozenFor","Phone1",'
            f'"UpdateDate","UpdateTS" FROM {self.t("OCRD")} WHERE "CardType" = \'S\''
        )
        params = ()
        if updated_since:
            sql += ' AND "UpdateDate" >= ?'
            params = (updated_since,)
        return list(self._query(sql, params))

    def items(self, updated_since):
        spec = q(settings.SAP_ITEM_SPEC_FIELD) if settings.SAP_ITEM_SPEC_FIELD else "''"
        sql = (
            f'SELECT "ItemCode","ItemName","BuyUnitMsr","validFor","frozenFor",{spec} AS "U_Spec",'
            f'"UpdateDate","UpdateTS" FROM {self.t("OITM")}'
        )
        params = ()
        if updated_since:
            sql += ' WHERE "UpdateDate" >= ?'
            params = (updated_since,)
        return list(self._query(sql, params))

    def purchase_orders(self, updated_since, doc_date_from):
        sql = (
            f'SELECT T0."DocEntry",T0."DocNum",T0."CardCode",T0."CardName",T0."DocDate",T0."DocDueDate",'
            f'T0."DocStatus",T0."CANCELED",T0."DocTotal",T0."DocCur",T0."Comments",T1."SlpName",'
            f'T0."UpdateDate",T0."UpdateTS" '
            f'FROM {self.t("OPOR")} T0 LEFT JOIN {self.t("OSLP")} T1 ON T0."SlpCode" = T1."SlpCode" '
        )
        if updated_since:
            sql += 'WHERE T0."UpdateDate" >= ?'
            params = (updated_since,)
        else:
            sql += 'WHERE T0."DocDate" >= ?'
            params = (doc_date_from,)
        return list(self._query(sql, params))

    def purchase_order_lines(self, doc_entries):
        rows = []
        for i in range(0, len(doc_entries), 500):
            chunk = [int(x) for x in doc_entries[i : i + 500]]
            if not chunk:
                continue
            marks = ",".join("?" * len(chunk))
            sql = (
                f'SELECT "DocEntry","LineNum","ItemCode","Dscription","Quantity","OpenQty","Price",'
                f'"LineTotal","unitMsr","ShipDate","LineStatus" FROM {self.t("POR1")} '
                f'WHERE "DocEntry" IN ({marks})'
            )
            rows.extend(self._query(sql, tuple(chunk)))
        return rows

    def work_orders(self, updated_since, due_date_from):
        vendor = q(settings.SAP_WORK_ORDER_VENDOR_FIELD)
        sql = (
            f'SELECT "DocEntry","DocNum","ItemCode","ProdName","PlannedQty","CmpltQty","StartDate","DueDate",'
            f'"Status",{vendor} AS "U_Vendor","UpdateDate" FROM {self.t("OWOR")} '
        )
        sql += f"WHERE {vendor} IS NOT NULL AND {vendor} <> '' "
        if updated_since:
            sql += 'AND "UpdateDate" >= ?'
            params = (updated_since,)
        else:
            sql += 'AND "DueDate" >= ?'
            params = (due_date_from,)
        return list(self._query(sql, params))

    def goods_receipts(self, updated_since, doc_date_from):
        sql = (
            f'SELECT "DocEntry","DocNum","CardCode","DocDate","NumAtCard","CANCELED","UpdateDate","UpdateTS" '
            f'FROM {self.t("OPDN")} '
        )
        if updated_since:
            sql += 'WHERE "UpdateDate" >= ?'
            params = (updated_since,)
        else:
            sql += 'WHERE "DocDate" >= ?'
            params = (doc_date_from,)
        return list(self._query(sql, params))

    def goods_receipt_lines(self, doc_entries):
        rows = []
        for i in range(0, len(doc_entries), 500):
            chunk = [int(x) for x in doc_entries[i : i + 500]]
            if not chunk:
                continue
            marks = ",".join("?" * len(chunk))
            sql = (
                f'SELECT "DocEntry","LineNum","BaseType","BaseEntry","BaseLine","ItemCode","Quantity" '
                f'FROM {self.t("PDN1")} WHERE "DocEntry" IN ({marks})'
            )
            rows.extend(self._query(sql, tuple(chunk)))
        return rows

    def ping(self):
        """접속과 각 테이블 조회 권한 확인. 결과: {테이블: 건수 또는 오류}"""
        out = {}
        for table in ["OCRD", "OITM", "OPOR", "POR1", "OPDN", "PDN1", "OWOR", "OSLP"]:
            try:
                row = next(self._query(f'SELECT COUNT(*) AS "N" FROM {self.t(table)}'))
                out[table] = row["N"]
            except Exception as exc:  # 권한 없음 등
                out[table] = f"오류: {exc}"
        return out
