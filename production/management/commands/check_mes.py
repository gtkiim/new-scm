"""MES DB(MS-SQL)에서 생산실적 테이블 찾기. 읽기만 함.

  python manage.py check_mes                 # 접속 확인 + 생산실적처럼 보이는 테이블 후보와 열
  python manage.py check_mes --table 스키마.테이블   # 그 테이블의 열과 최근 몇 줄
  python manage.py check_mes --test          # .env의 MES_RESULT_TABLE·MES_COL_* 설정으로 최근 7일 실적 읽어 보기
  python manage.py check_mes --vs-sap --from 2026-12-01 --to 2026-12-16   # ERP 생산입고와 품목별 수량 비교
  python manage.py check_mes --compare       # 회사 MES에서 생산실적이 될 만한 곳들의 최근 7일 수량을 나란히 비교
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
        parser.add_argument("--vs-sap", action="store_true", help="같은 기간 ERP 생산입고(OIGN, 생산오더 기준)와 품목별 수량 비교")
        parser.add_argument("--from", dest="date_from", help="--vs-sap 시작일 YYYY-MM-DD (기본: 이달 1일)")
        parser.add_argument("--to", dest="date_to", help="--vs-sap 끝일 YYYY-MM-DD (기본: 오늘)")
        parser.add_argument("--compare", action="store_true", help="생산실적 후보들의 최근 일별 수량 비교")
        parser.add_argument("--days", type=int, default=7, help="--compare 기간 (기본 7일)")

    def handle(self, table=None, test=False, top=15, compare=False, days=7, vs_sap=False, date_from=None, date_to=None, **opts):
        c = settings.MES
        self.stdout.write(f"접속: {c['HOST']}:{c['PORT']} DB={c['DB']} 사용자={c['USER']}")
        if test:
            return self.test()
        if vs_sap:
            return self.vs_sap(date_from, date_to)
        conn = connect()
        try:
            ver = rows(conn, "SELECT @@VERSION AS v")[0]["v"].splitlines()[0]
            self.stdout.write(f"접속 성공: {ver}\n")
            if compare:
                return self.compare(conn, days)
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
            for p in src.parts():
                self.stdout.write(f"SQL: {p.sql()}")
                self.stdout.write(f"가장 최근 일자: {p.latest()}")
                part = p._read(today - timedelta(days=6), today)
                self.stdout.write(f"  최근 7일 {len(part)}줄, 수량 {sum(r['qty'] for r in part)}")
            res = src.results(today - timedelta(days=6), today)
        finally:
            src.close()
        total = sum(r["qty"] for r in res)
        self.stdout.write(f"최근 7일: {len(res)}줄, 품목 {len({r['item_code'] for r in res})}개, 수량 합계 {total}")
        for r in res[:10]:
            self.stdout.write(f"  {r['work_date']} {r['item_code']} {r['item_name']} {r['qty']} {r['unit']}")

    # 회사 MES(HYPT)에서 생산실적이 될 만한 곳. (이름, 일자 식, 품목 식, 수량 식, FROM·WHERE)
    # 일자는 TRY_CONVERT로 날짜·'20261216'·'2026-12-16' 모두 받음
    CANDIDATES = [
        ("생산입고 IFR_MES_WOIGN (지금 설정)", "TRY_CONVERT(date, i.DOCDT)", "i.ITEMCD", "i.QTY",
         "dbo.IFR_MES_WOIGN i WHERE i.CANCYN = 'N'"),
        ("공정실적 P_WO_OPER_RSLT 공정={op} 오더유형={typ}", "TRY_CONVERT(date, r.WRK_DT)", "w.ITEM_CD", "r.PRD_QTY",
         "dbo.P_WO_OPER_RSLT r JOIN dbo.P_WO w ON w.WO_NO = r.WO_NO WHERE r.OP_CD = %s AND w.ORD_TYPE = %s"),
        ("작업지시 완료 P_WO 완료일 기준 오더유형={typ}", "TRY_CONVERT(date, w.CLS_DT)", "w.ITEM_CD", "w.WRK_QTY",
         "dbo.P_WO w WHERE w.CLS_DT IS NOT NULL AND w.ORD_TYPE = %s"),
    ]

    def compare(self, conn, days):
        today = timezone.localdate()
        lo, hi = today - timedelta(days=days - 1), today + timedelta(days=1)
        self.stdout.write(f"기간: {lo} ~ {today}\n")

        def safe(sql, params=()):
            try:
                return rows(conn, sql, params)
            except Exception as exc:
                self.stdout.write(f"  읽기 오류: {type(exc).__name__} {str(exc)[:200]}")
                return None

        ops = safe("SELECT r.OP_CD AS op, w.ORD_TYPE AS typ, COUNT(*) AS n FROM dbo.P_WO_OPER_RSLT r "
                   "JOIN dbo.P_WO w ON w.WO_NO = r.WO_NO WHERE TRY_CONVERT(date, r.WRK_DT) >= %s "
                   "AND TRY_CONVERT(date, r.WRK_DT) < %s GROUP BY r.OP_CD, w.ORD_TYPE ORDER BY r.OP_CD, w.ORD_TYPE",
                   (lo, hi)) or []
        types = safe("SELECT ORD_TYPE AS typ, COUNT(*) AS n FROM dbo.P_WO WHERE ORD_DT >= %s GROUP BY ORD_TYPE",
                     (lo - timedelta(days=60),)) or []
        self.stdout.write("공정·오더유형별 실적 줄 수: " + ", ".join(f"{r['op']}/{r['typ']} {r['n']}" for r in ops))
        self.stdout.write("최근 오더유형별 작업지시 수: " + ", ".join(f"{r['typ']} {r['n']}" for r in types) + "\n")

        jobs = [(self.CANDIDATES[0][0], self.CANDIDATES[0], ())]
        for r in ops:
            name = self.CANDIDATES[1][0].format(op=r["op"], typ=r["typ"])
            jobs.append((name, self.CANDIDATES[1], (r["op"], r["typ"])))
        for r in types:
            jobs.append((self.CANDIDATES[2][0].format(typ=r["typ"]), self.CANDIDATES[2], (r["typ"],)))

        kinds = self.sap_kinds()
        for name, (_, d, item, qty, src), params in jobs:
            self.stdout.write(f"[{name}]")
            sql = (f"SELECT {d} AS day, COUNT(DISTINCT {item}) AS items, SUM(CAST({qty} AS decimal(19,4))) AS qty "
                   f"FROM {src} AND {d} >= %s AND {d} < %s GROUP BY {d} ORDER BY {d}")
            res = safe(sql, (*params, lo, hi))
            if res is None:
                continue
            total = sum((r["qty"] or 0) for r in res)
            self.stdout.write("  " + "  ".join(f"{r['day']:%m-%d} {r['qty'] or 0:g}개({r['items']}품목)" for r in res))
            top = safe(f"SELECT TOP 5 {item} AS item, SUM(CAST({qty} AS decimal(19,4))) AS qty FROM {src} "
                       f"AND {d} >= %s AND {d} < %s GROUP BY {item} ORDER BY 2 DESC", (*params, lo, hi)) or []
            self.stdout.write(f"  합계 {total:g}개 · 많은 품목: " + ", ".join(f"{r['item']} {r['qty']:g}" for r in top))
            if kinds is not None:
                per = safe(f"SELECT {item} AS item, SUM(CAST({qty} AS decimal(19,4))) AS qty FROM {src} "
                           f"AND {d} >= %s AND {d} < %s GROUP BY {item}", (*params, lo, hi)) or []
                self.stdout.write("  " + self.kind_line(per, kinds))
            self.stdout.write("")

    def sap_kinds(self):
        """품목코드 → ERP 품목 등록정보 품종 이름을 찾는 함수. ERP에 못 붙으면 None."""
        from mrp.assembly import item_kinds
        from sap.sources import get_source

        try:
            sap = get_source()
            props = sap.item_properties()
        except Exception as exc:
            self.stdout.write(f"ERP 품목 등록정보를 읽지 못해 품종 확인은 건너뜁니다: {type(exc).__name__}\n")
            return None

        def lookup(codes):
            flags = sap.item_property_flags(codes) if codes else {}
            return flags, item_kinds(flags, props)
        return lookup

    def kind_line(self, per, lookup):
        codes = [str(r["item"] or "").strip() for r in per if str(r["item"] or "").strip()]
        try:
            flags, kmap = lookup(codes)
        except Exception as exc:
            return f"품종 확인 오류: {type(exc).__name__}"
        qty = {str(r["item"] or "").strip(): (r["qty"] or 0) for r in per}
        found = [c for c in codes if c in flags]
        kinded = [c for c in codes if kmap.get(c)]
        total = sum(qty.values()) or 1
        share = sum(qty[c] for c in kinded) / total * 100
        names = {}
        for c in kinded:
            for k in kmap[c]:
                names[k] = names.get(k, 0) + qty[c]
        top = sorted(names.items(), key=lambda x: -x[1])[:6]
        missing = [c for c in codes if c not in flags][:5]
        return (f"ERP 품목 마스터에 있는 품목 {len(found)}/{len(codes)}, 품종 붙은 품목 {len(kinded)}개(수량의 {share:.0f}%)"
                + (" · 품종: " + ", ".join(f"{k} {v:g}" for k, v in top) if top else "")
                + (" · 마스터에 없음: " + ", ".join(missing) if missing else ""))

    def vs_sap(self, date_from, date_to):
        """SCM 생산실적(지금 .env 설정)과 ERP 생산입고를 품목·일자별로 맞춰 봄."""
        from datetime import date

        from production import mes
        from production.mes.sap import SapReceipts

        today = timezone.localdate()
        lo = date.fromisoformat(date_from) if date_from else today.replace(day=1)
        hi = date.fromisoformat(date_to) if date_to else today
        src = mes.get_source()
        try:
            ours = list(src.results(lo, hi))
        finally:
            src.close()
        sap = SapReceipts()
        try:
            theirs = sap.results(lo, hi)
        finally:
            sap.close()

        def by(rows, key):
            out = {}
            for r in rows:
                k = key(r)
                out[k] = out.get(k, 0) + r["qty"]
            return out

        def day(r):
            d = r["work_date"]
            return d.date() if hasattr(d, "date") else d

        a_item, b_item = by(ours, lambda r: r["item_code"]), by(theirs, lambda r: r["item_code"])
        a_day, b_day = by(ours, day), by(theirs, day)
        self.stdout.write(f"기간 {lo} ~ {hi} · SCM({mes.LABELS.get(src.name, src.name)}) {sum(a_item.values()):g}개, "
                          f"ERP 생산입고 {sum(b_item.values()):g}개\n")
        self.stdout.write("일자별 (SCM / ERP), 다른 날만")
        for d in sorted(set(a_day) | set(b_day)):
            x, y = a_day.get(d, 0), b_day.get(d, 0)
            if x != y:
                self.stdout.write(f"  {d} {x:g} / {y:g}  차이 {x - y:+g}")
        diffs = sorted(((a_item.get(c, 0) - b_item.get(c, 0), c) for c in set(a_item) | set(b_item)),
                       key=lambda t: (-abs(t[0]), t[1]))
        diffs = [t for t in diffs if t[0]]
        self.stdout.write(f"\n품목별 (SCM / ERP), 다른 품목 {len(diffs)}개")
        for d, c in diffs[:40]:
            note = " (SCM에만)" if c not in b_item else " (ERP에만)" if c not in a_item else ""
            self.stdout.write(f"  {c} {a_item.get(c, 0):g} / {b_item.get(c, 0):g}  차이 {d:+g}{note}")
