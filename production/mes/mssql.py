"""MES DB(MS-SQL)에서 생산실적 읽기. 읽기만 하고, MES가 막히지 않도록 잠금 없이(READ UNCOMMITTED) 읽는다.

어느 테이블·열을 읽을지는 서버 .env로 정한다 (MES_RESULT_TABLE, MES_COL_*).
처음에는 'python manage.py check_mes'로 후보 테이블과 열을 찾는다."""

import re
from datetime import date, datetime
from decimal import Decimal

from django.conf import settings

from .base import MesSource

IDENT = re.compile(r"^[A-Za-z_가-힣][A-Za-z0-9_가-힣]*$")


def q(name):
    """[스키마.]테이블 또는 열 이름을 검증해 [ ]로 감쌈. 설정값으로 들어오므로 엄격하게."""
    parts = (name or "").strip().split(".")
    if not 1 <= len(parts) <= 2 or not all(IDENT.match(p) for p in parts):
        raise ValueError(f"잘못된 이름: {name!r}")
    return ".".join(f"[{p}]" for p in parts)


def connect(conf=None):
    import pymssql

    c = conf or settings.MES
    if not c["HOST"] or not c["DB"]:
        raise RuntimeError("MES_HOST와 MES_DB를 서버 .env에 넣어 주세요.")
    kw = dict(server=c["HOST"], port=str(c["PORT"]), user=c["USER"], password=c["PASSWORD"], database=c["DB"],
              login_timeout=10, timeout=60, charset="UTF-8")
    if c.get("TDS_VERSION"):
        kw["tds_version"] = c["TDS_VERSION"]
    conn = pymssql.connect(**kw)
    cur = conn.cursor()
    cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
    cur.close()
    return conn


def rows(conn, sql, params=()):
    cur = conn.cursor(as_dict=True)
    try:
        cur.execute(sql, params)
        return list(cur.fetchall())
    finally:
        cur.close()


def filters(text):
    """MES_FILTER 'CANCYN=N,ERPIF=Y' → [(열, 값)]. 같다(=)만, 열 이름은 검증."""
    out = []
    for part in (text or "").split(","):
        if not part.strip():
            continue
        col, sep, val = part.partition("=")
        if not sep:
            raise ValueError(f"MES_FILTER는 열=값 모양이어야 합니다: {part!r}")
        q(col.strip())
        out.append((col.strip(), val.strip()))
    return out


def to_date(v, fmt=""):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    return datetime.strptime(s, fmt).date() if fmt else date.fromisoformat(s[:10])


class MssqlMes(MesSource):
    name = "mssql"

    def __init__(self, conf=None):
        self.conf = conf or settings.MES
        if not self.conf["RESULT_TABLE"] or not self.conf["COL_DATE"] or not self.conf["COL_ITEM"] or not self.conf["COL_QTY"]:
            raise RuntimeError("MES_RESULT_TABLE, MES_COL_DATE, MES_COL_ITEM, MES_COL_QTY를 서버 .env에 넣어 주세요.")
        self.conn = connect(self.conf)

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    def sql(self):
        c = self.conf
        d, item, qty = q(c["COL_DATE"]), q(c["COL_ITEM"]), q(c["COL_QTY"])
        day = d if c["DATE_FORMAT"] else f"CAST({d} AS date)"
        extra = ""
        if c["COL_NAME"]:
            extra += f", MAX({q(c['COL_NAME'])}) AS item_name"
        if c["COL_UNIT"]:
            extra += f", MAX({q(c['COL_UNIT'])}) AS unit"
        where = "".join(f" AND {q(col)} = %s" for col, _ in filters(c.get("FILTER")))
        return (f"SELECT {day} AS work_date, {item} AS item_code, SUM(CAST({qty} AS decimal(19,4))) AS qty{extra} "
                f"FROM {q(c['RESULT_TABLE'])} WHERE {d} >= %s AND {d} < %s{where} GROUP BY {day}, {item}")

    def params(self, date_from, date_to):
        return (*self._bounds(date_from, date_to), *(v for _, v in filters(self.conf.get("FILTER"))))

    def latest(self):
        """조건에 맞는 가장 최근 일자 (설정 확인용)."""
        where = " AND ".join(f"{q(col)} = %s" for col, _ in filters(self.conf.get("FILTER")))
        sql = f"SELECT MAX({q(self.conf['COL_DATE'])}) AS d FROM {q(self.conf['RESULT_TABLE'])}" + (f" WHERE {where}" if where else "")
        r = rows(self.conn, sql, tuple(v for _, v in filters(self.conf.get("FILTER"))))
        return r[0]["d"] if r else None

    def _bounds(self, date_from, date_to):
        from datetime import timedelta

        end = date_to + timedelta(days=1)  # 시각이 붙은 열도 마지막 날을 다 넣도록 '다음 날 미만'
        fmt = self.conf["DATE_FORMAT"]
        if fmt:
            return date_from.strftime(fmt), end.strftime(fmt)
        return datetime.combine(date_from, datetime.min.time()), datetime.combine(end, datetime.min.time())

    def results(self, date_from, date_to):
        out = []
        for r in rows(self.conn, self.sql(), self.params(date_from, date_to)):
            out.append({"work_date": to_date(r["work_date"], self.conf["DATE_FORMAT"]),
                        "item_code": str(r["item_code"] or "").strip(), "item_name": str(r.get("item_name") or "").strip(),
                        "qty": Decimal(str(r["qty"] or 0)), "unit": str(r.get("unit") or "").strip()})
        return out
