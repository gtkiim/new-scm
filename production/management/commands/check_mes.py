"""MES DB(MS-SQL)에서 생산실적 테이블 찾기. 읽기만 함.

  python manage.py check_mes                 # 접속 확인 + 생산실적처럼 보이는 테이블 후보와 열
  python manage.py check_mes --table 스키마.테이블   # 그 테이블의 열과 최근 몇 줄
  python manage.py check_mes --test          # .env의 MES_RESULT_TABLE·MES_COL_* 설정으로 최근 7일 실적 읽어 보기
"""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from production.mes.mssql import MssqlMes, connect, q, rows

# 이름에 이런 말이 들어가면 점수를 줌 (대소문자 무시)
TABLE_WORDS = ["RESULT", "RSLT", "PROD", "PRD", "PERF", "OUTPUT", "WORK", "WO", "ACT", "실적", "생산", "작업", "LOT", "MES"]
DATE_WORDS = ["DATE", "DT", "YMD", "DAY", "TIME", "일자", "일시", "날짜"]
ITEM_WORDS = ["ITEM", "ITM", "PART", "MATNR", "PROD_CD", "PRODUCT", "품목", "품번", "제품"]
QTY_WORDS = ["QTY", "QUANTITY", "CNT", "GOOD", "OK", "수량", "양품", "실적"]
NUM_TYPES = {"int", "bigint", "smallint", "tinyint", "decimal", "numeric", "float", "real", "money"}
DATE_TYPES = {"date", "datetime", "datetime2", "smalldatetime", "datetimeoffset"}


def has(name, words):
    up = name.upper()
    return any(w in up for w in words)


def mask(v):
    s = "" if v is None else str(v)
    return s[:40]


class Command(BaseCommand):
    help = "MES DB(MS-SQL)에서 생산실적 테이블·열 찾기 (읽기만 함)"

    def add_arguments(self, parser):
        parser.add_argument("--table", help="이 테이블의 열과 최근 행 몇 줄 보기 (예: dbo.TB_PROD_RESULT)")
        parser.add_argument("--test", action="store_true", help=".env 설정으로 최근 7일 실적 읽어 보기")
        parser.add_argument("--top", type=int, default=15, help="후보 테이블 개수 (기본 15)")

    def handle(self, table=None, test=False, top=15, **opts):
        c = settings.MES
        self.stdout.write(f"접속: {c['HOST']}:{c['PORT']} DB={c['DB']} 사용자={c['USER']}")
        if test:
            return self.test()
        conn = connect()
        try:
            ver = rows(conn, "SELECT @@VERSION AS v")[0]["v"].splitlines()[0]
            self.stdout.write(f"접속 성공: {ver}\n")
            if table:
                return self.show_table(conn, table)
            self.find(conn, top)
        finally:
            conn.close()

    def find(self, conn, top):
        cols = rows(conn, "SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                          "ORDER BY TABLE_SCHEMA, TABLE_NAME, ORDINAL_POSITION")
        tables = {}
        for r in cols:
            tables.setdefault(f"{r['TABLE_SCHEMA']}.{r['TABLE_NAME']}", []).append((r["COLUMN_NAME"], r["DATA_TYPE"].lower()))
        self.stdout.write(f"테이블·뷰 {len(tables)}개\n")
        scored = []
        for name, cs in tables.items():
            d = [n for n, t in cs if t in DATE_TYPES or has(n, DATE_WORDS)]
            i = [n for n, t in cs if has(n, ITEM_WORDS)]
            qn = [n for n, t in cs if t in NUM_TYPES and has(n, QTY_WORDS)]
            score = (3 if has(name.split(".")[-1], TABLE_WORDS) else 0) + (2 if d else 0) + (2 if i else 0) + (3 if qn else 0)
            if d and i and qn:
                scored.append((score, name, d, i, qn))
        scored.sort(key=lambda x: (-x[0], x[1]))
        if not scored:
            self.stdout.write("일자·품목·수량 열이 모두 있는 테이블을 찾지 못했습니다. 테이블 목록:")
            for name in sorted(tables):
                self.stdout.write(f"  {name}")
            return
        self.stdout.write("생산실적 후보 (점수 높은 순)")
        for score, name, d, i, qn in scored[:top]:
            try:
                n = rows(conn, f"SELECT COUNT_BIG(*) AS n FROM {q(name)}")[0]["n"]
            except Exception as exc:
                n = f"읽기 오류 {type(exc).__name__}"
            self.stdout.write(f"\n[{score}] {name}  (행 {n})")
            self.stdout.write(f"  일자 후보: {', '.join(d[:6])}")
            self.stdout.write(f"  품목 후보: {', '.join(i[:6])}")
            self.stdout.write(f"  수량 후보: {', '.join(qn[:6])}")
        self.stdout.write("\n자세히 보려면: python manage.py check_mes --table <위의 이름>")

    def show_table(self, conn, table):
        schema, _, name = table.rpartition(".")
        cs = rows(conn, "SELECT COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = %s"
                        + (" AND TABLE_SCHEMA = %s" if schema else "") + " ORDER BY ORDINAL_POSITION",
                  (name, schema) if schema else (name,))
        if not cs:
            self.stdout.write(f"{table} 테이블을 찾지 못했습니다.")
            return
        self.stdout.write(f"{table} 열 {len(cs)}개")
        for r in cs:
            self.stdout.write(f"  {r['COLUMN_NAME']} ({r['DATA_TYPE']})")
        names = [r["COLUMN_NAME"] for r in cs]
        order = (next((r["COLUMN_NAME"] for r in cs if r["DATA_TYPE"].lower() in DATE_TYPES), None)
                 or next((n for n in names if n.upper().endswith(("DT", "DATE"))), None) or names[0])
        for r in cs:
            n = r["COLUMN_NAME"]
            if r["DATA_TYPE"].lower() in DATE_TYPES or n.upper().endswith(("DT", "DATE")):
                try:
                    mm = rows(conn, f"SELECT MIN({q(n)}) AS lo, MAX({q(n)}) AS hi FROM {q(table)}")[0]
                    self.stdout.write(f"  {n} 범위: {mask(mm['lo'])} ~ {mask(mm['hi'])}")
                except Exception as exc:
                    self.stdout.write(f"  {n} 범위: 읽기 오류 {type(exc).__name__}")
        sql = f"SELECT TOP 5 * FROM {q(table)}" + (f" ORDER BY {q(order)} DESC" if order else "")
        sample = rows(conn, sql)
        self.stdout.write(f"\n최근 {len(sample)}줄" + (f" ({order} 기준)" if order else ""))
        for r in sample:
            self.stdout.write("  " + " | ".join(f"{k}={mask(v)}" for k, v in r.items()))

    def test(self):
        today = timezone.localdate()
        src = MssqlMes()
        try:
            self.stdout.write(f"SQL: {src.sql()}")
            self.stdout.write(f"가장 최근 일자: {src.latest()}")
            res = src.results(today - timedelta(days=6), today)
        finally:
            src.close()
        total = sum(r["qty"] for r in res)
        self.stdout.write(f"최근 7일: {len(res)}줄, 품목 {len({r['item_code'] for r in res})}개, 수량 합계 {total}")
        for r in res[:10]:
            self.stdout.write(f"  {r['work_date']} {r['item_code']} {r['item_name']} {r['qty']} {r['unit']}")
