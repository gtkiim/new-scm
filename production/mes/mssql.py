"""MES DB(MS-SQL)에서 생산실적 읽기. 읽기만 하고, MES가 막히지 않도록 잠금 없이(READ UNCOMMITTED) 읽는다.

어느 테이블·열을 읽을지는 서버 .env로 정한다 (MES_RESULT_TABLE, MES_COL_*).
실적 테이블에 품목코드가 없으면 MES_JOIN_TABLE(예: 작업지시 dbo.P_WO)을 MES_JOIN_KEY(예: WO_NO)로 붙이고,
그 테이블의 열은 'w.열'로 적는다 (예: MES_COL_ITEM=w.ITEM_CD, MES_FILTER=OP_CD=PACK,w.ORD_TYPE=P).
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


def col(name, joined=False):
    """열 이름. 'w.열'은 붙인 테이블(MES_JOIN_TABLE), 나머지는 실적 테이블."""
    n = (name or "").strip()
    if n[:2].lower() == "w.":
        if not joined:
            raise ValueError(f"{name!r}: w.열을 쓰려면 MES_JOIN_TABLE과 MES_JOIN_KEY를 넣어 주세요.")
        return "w." + q(n[2:])
    if "." in n:
        raise ValueError(f"잘못된 열 이름: {name!r}")
    return ("r." if joined else "") + q(n)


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
    """MES_FILTER 'CANCYN=N,OP_CD=TP|TD' → [(열, 값)]. 같다(=)만, 값을 |로 이으면 그중 하나. 열 이름은 검증."""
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

    @property
    def joined(self):
        return bool(self.conf.get("JOIN_TABLE"))

    def source(self):
        """FROM 절. 붙일 테이블이 있으면 실적 r, 붙인 테이블 w."""
        c = self.conf
        if not self.joined:
            return q(c["RESULT_TABLE"])
        key = c.get("JOIN_KEY") or ""
        if not key:
            raise ValueError("MES_JOIN_TABLE을 쓰려면 MES_JOIN_KEY(두 테이블에 같은 이름으로 있는 열)도 넣어 주세요.")
        return f"{q(c['RESULT_TABLE'])} r JOIN {q(c['JOIN_TABLE'])} w ON w.{q(key)} = r.{q(key)}"

    def where(self):
        j = self.joined
        out = ""
        for name, val in filters(self.conf.get("FILTER")):
            n = len(val.split("|"))
            out += f" AND {col(name, j)} = %s" if n == 1 else f" AND {col(name, j)} IN ({', '.join(['%s'] * n)})"
        return out

    def filter_params(self):
        return tuple(v for _, val in filters(self.conf.get("FILTER")) for v in val.split("|"))

    def sql(self):
        c, j = self.conf, self.joined
        d, item, qty = col(c["COL_DATE"], j), col(c["COL_ITEM"], j), col(c["COL_QTY"], j)
        day = d if c["DATE_FORMAT"] else f"CAST({d} AS date)"
        extra = ""
        if c["COL_NAME"]:
            extra += f", MAX({col(c['COL_NAME'], j)}) AS item_name"
        if c["COL_UNIT"]:
            extra += f", MAX({col(c['COL_UNIT'], j)}) AS unit"
        return (f"SELECT {day} AS work_date, {item} AS item_code, SUM(CAST({qty} AS decimal(19,4))) AS qty{extra} "
                f"FROM {self.source()} WHERE {d} >= %s AND {d} < %s{self.where()} GROUP BY {day}, {item}")

    def params(self, date_from, date_to):
        return (*self._bounds(date_from, date_to), *self.filter_params())

    def latest(self):
        """조건에 맞는 가장 최근 일자 (설정 확인용)."""
        sql = f"SELECT MAX({col(self.conf['COL_DATE'], self.joined)}) AS d FROM {self.source()} WHERE 1 = 1{self.where()}"
        r = rows(self.conn, sql, self.filter_params())
        return r[0]["d"] if r else None

    def _bounds(self, date_from, date_to):
        from datetime import timedelta

        end = date_to + timedelta(days=1)  # 시각이 붙은 열도 마지막 날을 다 넣도록 '다음 날 미만'
        fmt = self.conf["DATE_FORMAT"]
        if fmt:
            return date_from.strftime(fmt), end.strftime(fmt)
        return datetime.combine(date_from, datetime.min.time()), datetime.combine(end, datetime.min.time())

    def parts(self):
        """읽을 실적 설정마다 하나씩 (기본 + MES_EXTRA_*). 접속은 함께 씀."""
        out = [self]
        for extra in self.conf.get("EXTRA") or []:
            p = MssqlMes.__new__(MssqlMes)
            p.conn = getattr(self, "conn", None)
            p.conf = {**{k: v for k, v in self.conf.items() if k != "EXTRA"}, **extra}
            out.append(p)
        return out

    def _read(self, date_from, date_to):
        out = []
        for r in rows(self.conn, self.sql(), self.params(date_from, date_to)):
            out.append({"work_date": to_date(r["work_date"], self.conf["DATE_FORMAT"]),
                        "item_code": str(r["item_code"] or "").strip(), "item_name": str(r.get("item_name") or "").strip(),
                        "qty": Decimal(str(r["qty"] or 0)), "unit": str(r.get("unit") or "").strip()})
        return out

    def results(self, date_from, date_to):
        out = []
        for p in self.parts():
            out += p._read(date_from, date_to)
        return out
