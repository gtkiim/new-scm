from datetime import datetime, date
from decimal import Decimal as D

import pytest
from django.urls import reverse

from production import services
from production.mes.mssql import MssqlMes, q

pytestmark = pytest.mark.django_db


def rec(d, code, qty, name=""):
    return {"work_date": d, "item_code": code, "item_name": name or code, "qty": D(qty), "unit": "EA"}


class FakeMes:
    name = "mock"

    def __init__(self, records):
        self.records = records

    def results(self, date_from, date_to):
        return [r for r in self.records if date_from <= r["work_date"] <= date_to]

    def close(self):
        pass


class FakeSap:
    def item_properties(self):
        return {1: "스킨케어", 2: "선케어", 3: "품목 등록정보 3", 4: "클렌징"}

    def item_property_flags(self, codes):
        return {"A": [1], "B": [2, 4], "C": [3]}

    def item_planning(self, codes):
        return [{"ItemCode": c, "ItemName": c + " 마스터 이름", "InvntryUom": "EA"} for c in codes]

    def close(self):
        pass


RECORDS = [rec(date(2026, 12, 1), "A", 100), rec(date(2026, 12, 2), "A", 50), rec(date(2026, 12, 2), "B", 300),
           rec(date(2026, 12, 8), "C", 20), rec(date(2026, 11, 30), "A", 999)]


def load(**kw):
    args = dict(date_from=date(2026, 12, 1), date_to=date(2026, 12, 31))
    args.update(kw)
    return services.load(args.pop("date_from"), args.pop("date_to"), source=FakeMes(RECORDS), sap=FakeSap(), **args)


def test_totals_per_item_in_period_sorted_by_qty():
    rep = load()
    assert [(r.item_code, r.qty, r.work_days) for r in rep.rows] == [("B", 300, 1), ("A", 150, 2), ("C", 20, 1)]
    assert rep.total == 470
    b = rep.rows[0]
    assert b.kinds == ["선케어", "클렌징"]
    assert rep.rows[2].kinds == []  # 기본 이름 등록정보는 품종이 아님
    assert rep.kind_names == ["스킨케어", "선케어", "클렌징"]


def test_missing_names_come_from_item_master():
    recs = [{"work_date": date(2026, 12, 1), "item_code": "A", "item_name": "", "qty": D(5), "unit": ""}]
    rep = services.load(date(2026, 12, 1), date(2026, 12, 31), source=FakeMes(recs), sap=FakeSap())
    assert rep.rows[0].item_name == "A 마스터 이름" and rep.rows[0].unit == "EA"


def test_multiple_kinds_filter_and_group():
    rep = load(kinds_selected=["클렌징", "스킨케어"], sort="kind")
    assert [(r.item_code, r.group) for r in rep.rows] == [("B", "클렌징"), ("A", "스킨케어")]
    assert rep.groups == [("클렌징", 1, D(300)), ("스킨케어", 1, D(150))]
    assert [r.item_code for r in load(kinds_selected=[services.NO_KIND]).rows] == ["C"]


def test_split_by_week_and_month():
    rep = load(split="week")
    assert [label for _, label in rep.columns] == ["12/01~", "12/07~", "12/14~", "12/21~", "12/28~"]
    a = next(r for r in rep.rows if r.item_code == "A")
    assert a.cells[:2] == [150, 0]
    assert rep.col_totals[:2] == [450, 20]
    rep = load(date_from=date(2026, 11, 1), split="month")
    assert [label for _, label in rep.columns] == ["2026-11", "2026-12"]
    assert next(r for r in rep.rows if r.item_code == "A").cells == [999, 150]


def test_too_many_day_columns_turns_split_off():
    rep = load(date_from=date(2026, 1, 1), split="day")
    assert rep.too_many_columns and rep.columns == []


def test_page_menu_and_filters(users, login):
    c = login(users["buyer"])
    res = c.get(reverse("production:results"))
    assert res.status_code == 200
    labels = [g["label"] for g in res.context["MENU"]]
    assert labels.index("생산실적") == labels.index("조립가능") + 1
    prod = next(g for g in res.context["MENU"] if g["label"] == "생산실적")
    assert [i["label"] for i in prod["items"]] == ["생산실적", "가공생산순서"]
    assert res.context["rows"], "테스트 데이터로 실적이 나와야 함"
    res = c.get(reverse("production:results"), {"p": "last3", "kind": ["스킨케어", "선케어"], "sort": "kind", "split": "month"})
    assert res.status_code == 200
    assert {r.group for r in res.context["rows"]} <= {"스킨케어", "선케어"}
    assert len(res.context["chosen"]) == 2
    res = c.get(reverse("production:sequence"))
    assert res.status_code == 200
    rows = res.context["rows"]
    assert rows and [r.no for r in rows] == list(range(1, len(rows) + 1))
    assert [r.seq for r in rows] == sorted(r.seq for r in rows)  # 조립가능 재고 배정 순서


def test_vendor_cannot_open(users, login):
    c = login(users["sup1"])
    assert c.get(reverse("production:results")).status_code == 403
    assert c.get(reverse("production:sequence")).status_code == 403


def test_mssql_sql_is_safe_and_grouped(settings):
    conf = dict(settings.MES, RESULT_TABLE="dbo.TB_PROD", COL_DATE="WORK_DT", COL_ITEM="ITEM_CD", COL_QTY="GOOD_QTY",
                COL_NAME="ITEM_NM", COL_UNIT="", DATE_FORMAT="%Y%m%d", FILTER="CANCYN=N")
    src = MssqlMes.__new__(MssqlMes)
    src.conf = conf
    sql = src.sql()
    assert "FROM [dbo].[TB_PROD]" in sql and "GROUP BY [WORK_DT], [ITEM_CD]" in sql and "MAX([ITEM_NM])" in sql
    assert "AND [CANCYN] = %s" in sql
    assert src.params(date(2026, 12, 1), date(2026, 12, 31)) == ("20261201", "20270101", "N")
    with pytest.raises(ValueError):
        q("TB; DROP TABLE x")


def test_mssql_join_takes_item_from_work_order(settings):
    conf = dict(settings.MES, RESULT_TABLE="dbo.P_WO_OPER_RSLT", COL_DATE="WRK_DT", COL_ITEM="w.ITEM_CD",
                COL_QTY="PRD_QTY", COL_NAME="", COL_UNIT="w.UNIT", DATE_FORMAT="", FILTER="OP_CD=PACK,w.ORD_TYPE=P",
                JOIN_TABLE="dbo.P_WO", JOIN_KEY="WO_NO")
    src = MssqlMes.__new__(MssqlMes)
    src.conf = conf
    sql = src.sql()
    assert "FROM [dbo].[P_WO_OPER_RSLT] r JOIN [dbo].[P_WO] w ON w.[WO_NO] = r.[WO_NO]" in sql
    assert "w.[ITEM_CD] AS item_code" in sql and "SUM(CAST(r.[PRD_QTY]" in sql and "MAX(w.[UNIT])" in sql
    assert "AND r.[OP_CD] = %s AND w.[ORD_TYPE] = %s" in sql and "GROUP BY CAST(r.[WRK_DT] AS date), w.[ITEM_CD]" in sql
    assert src.params(date(2026, 12, 1), date(2026, 12, 1))[2:] == ("PACK", "P")
    src.conf = dict(conf, JOIN_TABLE="")
    with pytest.raises(ValueError):
        src.sql()  # w.열은 붙인 테이블이 있어야 함


def test_mssql_extra_source_is_added(settings, monkeypatch):
    from production.mes import mssql

    extra = {"RESULT_TABLE": "dbo.P_WO", "COL_DATE": "CLS_DT", "COL_ITEM": "ITEM_CD", "COL_QTY": "WRK_QTY",
             "COL_NAME": "", "COL_UNIT": "UNIT", "DATE_FORMAT": "", "FILTER": "ORD_TYPE=M", "JOIN_TABLE": "", "JOIN_KEY": ""}
    conf = dict(settings.MES, RESULT_TABLE="dbo.IFR_MES_WOIGN", COL_DATE="DOCDT", COL_ITEM="ITEMCD", COL_QTY="QTY",
                COL_NAME="", COL_UNIT="", DATE_FORMAT="%Y%m%d", FILTER="CANCYN=N", JOIN_TABLE="", JOIN_KEY="", EXTRA=[extra])
    src = MssqlMes.__new__(MssqlMes)
    src.conf, src.conn = conf, None
    seen = []

    def fake_rows(conn, sql, params=()):
        seen.append((sql, params))
        if "IFR_MES_WOIGN" in sql:
            return [{"work_date": "20261216", "item_code": "PM1", "qty": 3}]
        return [{"work_date": datetime(2026, 12, 16, 10, 0), "item_code": "PA1", "qty": 1, "unit": "EA"}]

    monkeypatch.setattr(mssql, "rows", fake_rows)
    res = src.results(date(2026, 12, 16), date(2026, 12, 16))
    assert [(r["item_code"], r["qty"], r["work_date"]) for r in res] == [("PM1", 3, date(2026, 12, 16)), ("PA1", 1, date(2026, 12, 16))]
    assert "CAST([CLS_DT] AS date)" in seen[1][0] and seen[1][1][-1] == "M"


def test_sequence_puts_urgent_first_and_skips_assembly(users, login, monkeypatch):
    from mrp.models import AssemblyPriority
    from production import views

    c = login(users["buyer"])
    rows = c.get(reverse("production:sequence")).context["rows"]
    last = rows[-1].doc_num
    AssemblyPriority.objects.create(doc_num=last, priority=1)
    rows = c.get(reverse("production:sequence")).context["rows"]
    assert rows[0].doc_num == last and rows[0].priority_label == "긴급"
    monkeypatch.setattr(views, "is_assembly", lambda r: r.doc_num == last)
    rows = c.get(reverse("production:sequence")).context["rows"]
    assert last not in [r.doc_num for r in rows]


def test_assembly_property_is_not_a_kind_and_marks_orders(settings):
    from mrp import assembly

    settings.SAP_ASSEMBLY_PROPERTY = 64
    props = {1: "스킨케어", 64: "조립"}
    assert assembly.property_names(props) == {1: "스킨케어"}
    flags = {"X": [1, 64], "Y": [1]}
    assert assembly.assembly_items(flags) == {"X"}
    o = lambda n, item: {"DocEntry": n, "DocNum": n, "ItemCode": item, "ProdName": item, "PlannedQty": 1, "CmpltQty": 0,
                         "DueDate": date(2027, 1, 1), "Status": "R"}
    rows = assembly.calculate([o(1, "X"), o(2, "Y")], [], [], kinds=assembly.item_kinds(flags, props), assembly_codes={"X"})
    by = {r.doc_num: r for r in rows}
    assert by[1].is_assembly and not by[2].is_assembly and by[1].kinds == ["스킨케어"]


def test_sequence_skips_assembly_items(users, login):
    c = login(users["buyer"])
    rows = c.get(reverse("production:sequence")).context["rows"]
    assert rows and all(r.item_code != "FG-20003" for r in rows)  # 테스트 데이터에서 FG-20003이 조립
    asm = c.get(reverse("mrp:asm_list")).content.decode()
    assert "asm-ktag-asm" in asm


def test_results_excel_matches_screen(users, login):
    from io import BytesIO

    from openpyxl import load_workbook

    c = login(users["buyer"])
    page = c.get(reverse("production:results"), {"p": "this_year", "sort": "kind"})
    assert "엑셀 다운로드" in page.content.decode()
    resp = c.get(reverse("production:results_export"), {"p": "this_year", "sort": "kind"})
    assert resp.status_code == 200 and resp["Content-Disposition"].endswith('.xlsx"')
    ws = load_workbook(BytesIO(resp.content)).active
    assert ws.cell(row=2, column=4).value == "품목코드"
    values = [[c.value for c in r] for r in ws.iter_rows(min_row=3)]
    assert values[-1][0] == "합계"
    assert len([v for v in values if isinstance(v[0], int)]) == len(page.context["rows"])


def test_results_excel_vendor_forbidden(users, login):
    c = login(users["sup1"])
    assert c.get(reverse("production:results_export")).status_code == 403


def test_sequence_excel(users, login):
    from io import BytesIO

    from openpyxl import load_workbook

    c = login(users["buyer"])
    page = c.get(reverse("production:sequence"))
    assert "엑셀 다운로드" in page.content.decode()
    resp = c.get(reverse("production:sequence_export"))
    assert resp.status_code == 200
    wb = load_workbook(BytesIO(resp.content))
    assert wb.sheetnames == ["가공생산순서", "부족 자재"]
    ws = wb["가공생산순서"]
    assert ws.max_row - 1 == len(page.context["rows"])
    assert [ws.cell(row=n, column=3).value for n in range(2, ws.max_row + 1)] == [r.doc_num for r in page.context["rows"]]
    assert login(users["sup1"]).get(reverse("production:sequence_export")).status_code == 403


def test_sequence_state_filter_and_shortages(users, login):
    c = login(users["buyer"])
    rows = c.get(reverse("production:sequence")).context["rows"]
    blocked = [r for r in rows if r.state == "blocked"]
    resp = c.get(reverse("production:sequence"), {"state": "blocked"})
    assert [r.doc_num for r in resp.context["rows"]] == [r.doc_num for r in blocked]
    st = {x["key"]: x for x in resp.context["states"]}
    assert st["blocked"]["on"] and "state" not in st["blocked"]["link"]  # 다시 누르면 풂
    assert "state=ready" in st["ready"]["link"]
    html = resp.content.decode()
    if any(r.shortages for r in blocked):
        assert "seq-short" in html and "부족 자재" in html
    assert c.get(reverse("production:sequence"), {"state": "nope"}).context["state"] == ""


def test_sequence_kind_filter(users, login):
    c = login(users["buyer"])
    page = c.get(reverse("production:sequence"))
    kinds = {k["name"]: k["count"] for k in page.context["kinds"]}
    assert kinds and "pr-kind-pick" in page.content.decode()
    name = next(k for k, n in kinds.items() if n)
    rows = c.get(reverse("production:sequence"), {"kind": name}).context["rows"]
    assert len(rows) == kinds[name] and all(name in (r.kinds or ["품종 없음"]) for r in rows)


def test_order_check_finds_mismatches_and_shows_alert(users, login):
    from production import ordercheck
    from production.models import OrderCheck

    chk = ordercheck.run()
    assert not chk.error, chk.error
    assert chk.missing_in_mes and chk.done_in_mes and chk.extra_in_mes and chk.qty_diff
    assert chk.mismatch and chk.mismatch_count == len(chk.missing_in_mes) + len(chk.done_in_mes) + len(chk.extra_in_mes)
    assert chk.extra_in_mes[0]["sap_status"] in ("종료", "계획", "취소")
    c = login(users["buyer"])
    html = c.get(reverse("production:results")).content.decode()
    assert "오더수량 불일치" in html and reverse("production:order_check") in html
    page = c.get(reverse("production:order_check"))
    assert page.status_code == 200 and "MES에 작업지시가 없음" in page.content.decode()
    OrderCheck.objects.update(missing_in_mes=[], done_in_mes=[], extra_in_mes=[])
    assert "오더수량 불일치" not in c.get(reverse("production:results")).content.decode()
    assert c.post(reverse("production:order_check")).status_code == 302
    assert OrderCheck.objects.count() == 2
    assert login(users["sup1"]).get(reverse("production:order_check")).status_code == 403


def test_order_check_error_is_recorded():
    from production import ordercheck

    class Broken:
        def open_production_orders(self):
            raise RuntimeError("down")

    chk = ordercheck.run(source=Broken())
    assert chk.error.startswith("RuntimeError") and not chk.mismatch


def test_period_yesterday():
    from production.views import PRESETS, period

    assert [k for k, _ in PRESETS][:3] == ["today", "yesterday", "this_week"]
    assert period({"p": "yesterday"}, date(2026, 12, 17)) == (date(2026, 12, 16), date(2026, 12, 16), "yesterday")
