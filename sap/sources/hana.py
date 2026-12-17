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

    def partners_by_codes(self, codes):
        rows = []
        for i in range(0, len(codes), 200):
            part = codes[i:i + 200]
            sql = (
                f'SELECT "CardCode","CardName","CardType","GroupCode","validFor","frozenFor","Phone1",'
                f'"UpdateDate","UpdateTS" FROM {self.t("OCRD")} WHERE "CardCode" IN ({",".join("?" * len(part))})'
            )
            rows += list(self._query(sql, tuple(part)))
        return rows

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

    def _chunked(self, sql_head, codes, tail=""):
        rows = []
        codes = [str(c) for c in dict.fromkeys(codes) if c]
        for i in range(0, len(codes), 500):
            chunk = codes[i : i + 500]
            marks = ",".join("?" * len(chunk))
            rows.extend(self._query(sql_head.format(marks=marks) + tail, tuple(chunk)))
        return rows

    def boms(self, parent_codes):
        # ITT1.Type = 4 : 품목 줄 (자원·텍스트 줄은 뺌). OITT."Qauntity"는 SAP 열 이름 철자 그대로
        sql = (
            f'SELECT T1."Father",T0."Qauntity",T1."Code",T1."Quantity",T1."ChildNum" '
            f'FROM {self.t("ITT1")} T1 JOIN {self.t("OITT")} T0 ON T0."Code" = T1."Father" '
            f'WHERE T1."Type" = 4 AND T1."Father" IN ({{marks}})'
        )
        return self._chunked(sql, parent_codes, ' ORDER BY T1."Father",T1."ChildNum"')

    def production_orders(self, doc_nums):
        # 외주업체가 없는 사내 생산오더도 읽음 (work_orders와 달리 업체 조건 없음)
        sql = (
            f'SELECT "DocEntry","DocNum","ItemCode","ProdName","PlannedQty","CmpltQty","DueDate","Status" '
            f'FROM {self.t("OWOR")} WHERE "DocNum" IN ({{marks}})'
        )
        return self._ints(sql, doc_nums)

    def open_production_orders(self):
        # 조립가능: 계획·릴리즈 상태인 생산오더 전체. 외주업체 코드는 작업지시와 같은 UDF (비어 있으면 사내)
        vendor = q(settings.SAP_WORK_ORDER_VENDOR_FIELD)
        sql = (
            f'SELECT "DocEntry","DocNum","ItemCode","ProdName","PlannedQty","CmpltQty","DueDate","Status",'
            f'{vendor} AS "U_Vendor" FROM {self.t("OWOR")} WHERE "Status" IN (\'P\',\'R\')'
        )
        return list(self._query(sql, ()))

    def production_orders_by_entry(self, doc_entries):
        sql = (f'SELECT "DocEntry","DocNum","ItemCode","ProdName","PlannedQty","Status" FROM {self.t("OWOR")} '
               f'WHERE "DocEntry" IN ({{marks}})')
        return self._ints(sql, doc_entries)

    def production_order_lines(self, doc_entries):
        # OITM과 이어지는 줄만 = 품목 줄 (자원 줄은 OITM에 없어서 빠짐)
        sql = (
            f'SELECT T0."DocEntry",T0."LineNum",T0."ItemCode",T0."PlannedQty",T0."IssuedQty" '
            f'FROM {self.t("WOR1")} T0 JOIN {self.t("OITM")} T1 ON T1."ItemCode" = T0."ItemCode" '
            f'WHERE T0."DocEntry" IN ({{marks}})'
        )
        return self._ints(sql, doc_entries, ' ORDER BY T0."DocEntry",T0."LineNum"')

    def _ints(self, sql_head, numbers, tail=""):
        rows = []
        numbers = [int(n) for n in dict.fromkeys(numbers)]
        for i in range(0, len(numbers), 500):
            chunk = numbers[i : i + 500]
            marks = ",".join("?" * len(chunk))
            rows.extend(self._query(sql_head.format(marks=marks) + tail, tuple(chunk)))
        return rows

    @staticmethod
    def planning_columns():
        def col(name):
            return q(name) if name else "NULL"

        return (
            f'"ItemCode","ItemName","InvntryUom","BuyUnitMsr","OnHand","OnOrder","IsCommited","PrcrmntMtd",'
            f'{col(settings.SAP_ITEM_VENDOR_FIELD)} AS "U_MrpVendor",{col(settings.SAP_ITEM_MOQ_FIELD)} AS "U_MrpMoq",'
            f'{col(settings.SAP_ITEM_MULTIPLE_FIELD)} AS "U_MrpMultiple",{col(settings.SAP_ITEM_LEAD_FIELD)} AS "U_MrpLead",'
            f'{col(settings.SAP_ITEM_PRICE_FIELD)} AS "U_MrpPrice"'
        )

    def item_properties(self):
        # 품목 등록정보 이름 (OITG: ItmsTypCod 1~64 = OITM.QryGroup1~64)
        return {int(r["ItmsTypCod"]): (r["ItmsGrpNam"] or "").strip() for r in
                self._query(f'SELECT "ItmsTypCod","ItmsGrpNam" FROM {self.t("OITG")}')}

    def item_property_flags(self, item_codes):
        cols = ",".join(f'"QryGroup{n}"' for n in range(1, 65))
        sql = f'SELECT "ItemCode",{cols} FROM {self.t("OITM")} WHERE "ItemCode" IN ({{marks}})'
        return {r["ItemCode"]: [n for n in range(1, 65) if (r.get(f"QryGroup{n}") or "").upper() == "Y"]
                for r in self._chunked(sql, item_codes)}

    def property_items(self, numbers):
        nums = sorted({int(n) for n in numbers if 1 <= int(n) <= 64})
        if not nums:
            return []
        cols = ",".join(f'"QryGroup{n}"' for n in nums)
        where = " OR ".join(f'"QryGroup{n}" = \'Y\'' for n in nums)
        sql = (f'SELECT "ItemCode","ItemName","InvntryUom","PrcrmntMtd","OnHand","validFor","frozenFor",{cols} '
               f'FROM {self.t("OITM")} WHERE {where}')
        out = []
        for r in self._query(sql):
            r = dict(r)
            r["Props"] = [n for n in nums if (r.pop(f"QryGroup{n}", "") or "").upper() == "Y"]
            out.append(r)
        return out

    def goods_returns(self, updated_since, doc_date_from):
        # 반품담당자: 문서의 구매 담당자(OSLP.SlpName), 없으면 문서를 만든 사용자(OUSR.U_NAME)
        sql = (
            f'SELECT T0."DocEntry",T0."DocNum",T0."CardCode",T0."CardName",T0."DocDate",T0."NumAtCard",T0."Comments",'
            f'T0."DocTotal",T0."DocCur",T0."CANCELED",T0."UpdateDate",T0."UpdateTS",'
            f'T0."SlpCode",T1."SlpName",T2."U_NAME" '
            f'FROM {self.t("ORPD")} T0 LEFT JOIN {self.t("OSLP")} T1 ON T0."SlpCode" = T1."SlpCode" '
            f'LEFT JOIN {self.t("OUSR")} T2 ON T0."UserSign" = T2."USERID" '
        )
        if updated_since:
            sql += 'WHERE T0."UpdateDate" >= ?'
            params = (updated_since,)
        else:
            sql += 'WHERE T0."DocDate" >= ?'
            params = (doc_date_from,)
        return list(self._query(sql, params))

    def goods_return_lines(self, doc_entries):
        sql = (
            f'SELECT "DocEntry","LineNum","ItemCode","Dscription","Quantity","unitMsr","Price","LineTotal",'
            f'"BaseType","BaseEntry","BaseLine" FROM {self.t("RPD1")} WHERE "DocEntry" IN ({{marks}})'
        )
        return self._chunked(sql, [int(x) for x in doc_entries])

    def item_usage(self, date_from, date_to):
        types = [int(t) for t in settings.SAP_USAGE_TRANS_TYPES]
        sql = (
            f'SELECT "ItemCode", SUM("OutQty" - "InQty") AS "Qty" FROM {self.t("OINM")} '
            f'WHERE "DocDate" >= ? AND "DocDate" <= ? AND "TransType" IN ({",".join("?" * len(types))}) '
            f'GROUP BY "ItemCode"'
        )
        return list(self._query(sql, (date_from, date_to, *types)))

    def production_receipts(self, date_from, date_to):
        # 생산입고: 입고(OIGN) 줄 중 생산오더(BaseType 202)를 기준으로 한 줄. 취소된 문서와 취소 문서는 뺌
        sql = (
            f'SELECT T0."DocDate",T1."ItemCode",T1."Dscription",T1."Quantity",T1."unitMsr" '
            f'FROM {self.t("OIGN")} T0 JOIN {self.t("IGN1")} T1 ON T0."DocEntry" = T1."DocEntry" '
            f'WHERE T1."BaseType" = 202 AND T0."CANCELED" = \'N\' AND T0."DocDate" >= ? AND T0."DocDate" <= ?'
        )
        return list(self._query(sql, (date_from, date_to)))

    def purchase_items(self):
        sql = (
            f'SELECT {self.planning_columns()},"MinLevel" FROM {self.t("OITM")} '
            f'WHERE "PrcrmntMtd" = \'B\' AND "PrchseItem" = \'Y\' AND "validFor" = \'Y\' AND "frozenFor" <> \'Y\''
        )
        return list(self._query(sql))

    def item_planning(self, item_codes):
        sql = f'SELECT {self.planning_columns()} FROM {self.t("OITM")} WHERE "ItemCode" IN ({{marks}})'
        return self._chunked(sql, item_codes)

    def ping(self):
        """접속과 각 테이블 조회 권한 확인. 결과: {테이블: 건수 또는 오류}"""
        out = {}
        for table in ["OCRD", "OITM", "OPOR", "POR1", "OPDN", "PDN1", "OWOR", "WOR1", "OSLP", "OITT", "ITT1", "ORPD", "RPD1", "OITG",
                      "OINM", "OIGN", "IGN1"]:
            try:
                row = next(self._query(f'SELECT COUNT(*) AS "N" FROM {self.t(table)}'))
                out[table] = row["N"]
            except Exception as exc:  # 권한 없음 등
                out[table] = f"오류: {exc}"
        # 구매 MRP가 읽는 품목 마스터 열 (설정의 SAP_ITEM_*_FIELD)
        try:
            n = next(self._query(
                f'SELECT COUNT(*) AS "N" FROM (SELECT {self.planning_columns()} FROM {self.t("OITM")} LIMIT 1)'
            ))["N"]
            out["OITM 구매 MRP 열"] = f"읽기 가능 ({n})"
        except Exception as exc:
            out["OITM 구매 MRP 열"] = f"오류: {exc}"
        return out

    def planning_sample(self, limit=10):
        """구매 MRP 값이 채워진 품목 몇 개 (check_hana --mrp)."""
        sql = (
            f'SELECT {self.planning_columns()} FROM {self.t("OITM")} '
            f'WHERE "PrcrmntMtd" = \'B\' AND "ItemCode" IN (SELECT DISTINCT "Code" FROM {self.t("ITT1")} WHERE "Type" = 4) '
            f'LIMIT {int(limit)}'
        )
        return list(self._query(sql))
