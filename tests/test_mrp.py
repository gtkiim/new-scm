from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from django.urls import reverse
from django.utils import timezone

from mrp.models import MrpLine, MrpPlan
from mrp.services import DemandIn, calculate, order_quantity

PROD = MrpPlan.Kind.PRODUCTION

pytestmark = pytest.mark.django_db


def item(code, on_hand=0, on_order=0, moq=0, mult=0, lead=None, vendor="V1", price=100, mtd="B"):
    return {"ItemCode": code, "ItemName": code, "InvntryUom": "EA", "OnHand": on_hand, "OnOrder": on_order, "PrcrmntMtd": mtd,
            "U_MrpMoq": moq, "U_MrpMultiple": mult, "U_MrpLead": lead, "U_MrpVendor": vendor, "U_MrpPrice": price}


def bom(father, code, qty, base=1):
    return {"Father": father, "Qauntity": base, "Code": code, "Quantity": qty}


def test_order_quantity_rounds_up_then_moq_then_multiple():
    assert order_quantity(D("0"), D("100"), D("0")) == 0
    assert order_quantity(D("-5"), D("100"), D("0")) == 0
    assert order_quantity(D("12.2"), D("0"), D("0")) == 13
    assert order_quantity(D("30"), D("100"), D("0")) == 100
    assert order_quantity(D("130"), D("100"), D("50")) == 150
    assert order_quantity(D("30"), D("0"), D("25")) == 50


def test_parent_stock_first_then_shortage_is_need_minus_stock_minus_on_order():
    d1 = date(2027, 1, 20)
    outs, comps = calculate(
        [DemandIn("FG", D("100"), d1, key=1)],
        [bom("FG", "A", 2), bom("FG", "B", 1)],
        [item("FG", on_hand=30), item("A", on_hand=50, on_order=40, moq=10, lead=7), item("B", on_hand=500)],
    )
    assert outs[0].on_hand_used == 30 and outs[0].net_qty == 70
    a, b = comps
    assert a.gross_qty == 140 and a.shortage == 50 and a.order_qty == 50  # 140 - 50 - 40
    assert a.order_by == d1 - timedelta(days=7)
    assert b.shortage < 0 and b.order_qty == 0


def test_same_component_from_two_parents_is_summed_with_earliest_need_date_and_bom_base_qty():
    early, late = date(2027, 1, 10), date(2027, 2, 1)
    _, comps = calculate(
        [DemandIn("P1", D("10"), late, key=1), DemandIn("P2", D("200"), early, key=2)],
        [bom("P1", "C", 3), bom("P2", "C", 5, base=100)],  # P2는 100개 기준 5개
        [item("P1"), item("P2"), item("C", lead=None, moq=0)],
    )
    (c,) = comps
    assert c.gross_qty == 40 and c.need_date == early and c.order_by == early  # 제작기간 없으면 필요일 그대로
    assert {s["parent"] for s in c.sources} == {"P1", "P2"}


def test_parent_stock_used_by_earliest_line_first_and_missing_bom_flagged():
    outs, comps = calculate(
        [DemandIn("FG", D("50"), date(2027, 3, 1), key="late"), DemandIn("FG", D("50"), date(2027, 1, 1), key="early"),
         DemandIn("X", D("5"), date(2027, 1, 1), key="nobom")],
        [bom("FG", "A", 1)],
        [item("FG", on_hand=60), item("A"), item("X")],
    )
    by = {o.key: o for o in outs}
    assert by["early"].net_qty == 0 and by["late"].net_qty == 40
    assert not by["nobom"].has_bom
    assert comps[0].gross_qty == 40


def demand_post(rows, title="1월 생산분"):
    data = {"title": title, "note": "", "d-TOTAL_FORMS": str(len(rows) + 1), "d-INITIAL_FORMS": "0",
            "d-MIN_NUM_FORMS": "0", "d-MAX_NUM_FORMS": "1000"}
    for i, (code, qty, need) in enumerate(rows):
        data.update({f"d-{i}-item_code": code, f"d-{i}-quantity": str(qty), f"d-{i}-need_date": need.isoformat()})
    return data


@pytest.fixture
def plan(client, login, users):
    login(users["buyer"])
    need = timezone.localdate() + timedelta(days=10)
    resp = client.post(reverse("mrp:plan_create"), demand_post([("FG-20001", 5000, need), ("FG-20003", 3000, need)]))
    assert resp.status_code == 302
    return MrpPlan.objects.get()


def test_buyer_creates_plan_and_gets_vendor_drafts(client, plan):
    assert plan.calculated_at and not plan.calc_error
    assert plan.demands.count() == 2 and all(d.has_bom for d in plan.demands.all())
    drafts = plan.lines.filter(order_qty__gt=0)
    assert drafts.exists()
    for ln in drafts:
        assert ln.order_qty >= ln.moq and ln.order_qty >= ln.shortage
        assert ln.vendor_id  # 목 데이터는 모든 구매품에 기본 공급업체가 있음
    html = client.get(reverse("mrp:plan_detail", args=[plan.pk])).content.decode()
    assert "구매오더 초안" in html and drafts.first().item_code in html


def test_form_rejects_unknown_item_and_missing_date(client, login, users):
    login(users["buyer"])
    data = demand_post([("NOPE-1", 10, date(2027, 1, 1))])
    data["d-1-item_code"], data["d-1-quantity"] = "FG-20001", "10"
    resp = client.post(reverse("mrp:plan_create"), data)
    assert resp.status_code == 200 and not MrpPlan.objects.exists()
    html = resp.content.decode()
    assert "등록되지 않은 품목코드" in html and "필요일을 입력" in html


def test_edit_draft_quantity_and_vendor_then_recalc_resets(client, plan):
    ln = plan.lines.filter(order_qty__gt=0).first()
    other = "V1005" if ln.vendor_id != "V1005" else "V1006"
    resp = client.post(reverse("mrp:plan_save_draft", args=[plan.pk]), {f"qty_{ln.pk}": "12345", f"vendor_{ln.pk}": other})
    assert resp.status_code == 302
    ln.refresh_from_db()
    assert ln.order_qty == 12345 and ln.vendor_id == other and ln.edited
    bad = client.post(reverse("mrp:plan_save_draft", args=[plan.pk]), {f"vendor_{ln.pk}": "ZZZ"}, follow=True)
    assert "없는 업체코드" in bad.content.decode()
    client.post(reverse("mrp:plan_recalc", args=[plan.pk]))
    fresh = MrpLine.objects.get(plan=plan, item_code=ln.item_code)
    assert fresh.order_qty == fresh.suggested_qty and not fresh.edited


def test_ordered_plan_is_locked(client, plan):
    client.post(reverse("mrp:plan_status", args=[plan.pk]))
    plan.refresh_from_db()
    assert plan.is_locked
    ln = plan.lines.filter(order_qty__gt=0).first()
    client.post(reverse("mrp:plan_save_draft", args=[plan.pk]), {f"qty_{ln.pk}": "1"})
    ln.refresh_from_db()
    assert ln.order_qty != 1
    assert client.post(reverse("mrp:plan_delete", args=[plan.pk])).status_code == 302 and MrpPlan.objects.exists()


def test_excel_export(client, plan):
    from io import BytesIO

    from openpyxl import load_workbook

    resp = client.get(reverse("mrp:plan_export", args=[plan.pk]))
    wb = load_workbook(BytesIO(resp.content))
    assert wb.sheetnames == ["구매오더 초안", "계산 내역", "상위품목"]
    assert wb["구매오더 초안"].max_row - 1 == plan.lines.filter(order_qty__gt=0).count()


def test_vendors_cannot_open_mrp_but_admin_can(client, login, users, plan):
    for key in ("sup1", "sup2", "prod"):
        login(users[key])
        home = client.get(reverse("dashboard:home")).content.decode()
        assert reverse("mrp:plan_list") not in home and reverse("mrp:prod_list") not in home
        for url in (reverse("mrp:plan_list"), reverse("mrp:plan_create"), reverse("mrp:plan_detail", args=[plan.pk]),
                    reverse("mrp:plan_export", args=[plan.pk]), reverse("mrp:item_lookup") + "?q=FG"):
            assert client.get(url).status_code == 403, url
        assert client.post(reverse("mrp:plan_save_draft", args=[plan.pk])).status_code == 403
    login(users["admin"])
    assert "구매 MRP" in client.get(reverse("dashboard:home")).content.decode()
    assert client.get(reverse("mrp:plan_detail", args=[plan.pk])).status_code == 200


def test_sap_read_failure_keeps_plan_and_shows_error(client, login, users, settings, tmp_path):
    settings.SAP_MOCK_DATA_PATH = tmp_path / "missing.json"
    login(users["buyer"])
    client.post(reverse("mrp:plan_create"), demand_post([("FG-20001", 10, date(2027, 1, 1))]))
    plan = MrpPlan.objects.get()
    assert "ERP에서 읽지 못했습니다" in plan.calc_error and not plan.lines.exists()


def test_item_lookup(client, login, users):
    login(users["buyer"])
    data = client.get(reverse("mrp:item_lookup"), {"q": "FG-2000"}).json()
    assert any(i["code"] == "FG-20001" for i in data["items"])


def test_only_procurement_method_buy_is_ordered():
    _, comps = calculate(
        [DemandIn("FG", D("10"), date(2027, 1, 1), key=1)],
        [bom("FG", "BUY", 1), bom("FG", "MAKE", 1), bom("FG", "BLANK", 1)],
        [item("FG", mtd="M"), item("BUY"), item("MAKE", mtd="M"), item("BLANK", mtd=None)],
    )
    by = {c.item_code: c for c in comps}
    assert by["BUY"].order_qty == 10 and by["BUY"].in_scope
    assert by["MAKE"].order_qty == 0 and not by["MAKE"].in_scope and by["MAKE"].shortage == 10
    assert by["BLANK"].order_qty == 0 and not by["BLANK"].in_scope


def test_make_item_left_out_of_draft_with_warning(client, login, users):
    login(users["buyer"])
    resp = client.post(reverse("mrp:plan_create"), demand_post([("FG-20004", 100000, date(2027, 1, 1))]), follow=True)
    plan = MrpPlan.objects.get()
    sb = plan.lines.get(item_code="SB-10004")
    assert not sb.in_scope and sb.order_qty == 0 and sb.shortage > 0
    assert "조달방법이 구매가 아닌 부족 품목" in resp.content.decode()
    assert not plan.lines.filter(in_scope=False, order_qty__gt=0).exists()


def test_production_kind_only_takes_make_items():
    _, comps = calculate(
        [DemandIn("FG", D("10"), date(2027, 1, 1), key=1)],
        [bom("FG", "BUY", 1), bom("FG", "MAKE", 2)],
        [item("FG", mtd="M"), item("BUY"), item("MAKE", mtd="M", moq=50, lead=3)],
        kind=PROD,
    )
    by = {c.item_code: c for c in comps}
    assert by["MAKE"].in_scope and by["MAKE"].order_qty == 50 and by["MAKE"].order_by == date(2026, 12, 29)
    assert not by["BUY"].in_scope and by["BUY"].order_qty == 0


def test_production_mrp_screens(client, login, users):
    login(users["buyer"])
    home = client.get(reverse("dashboard:home")).content.decode()
    assert "구매 MRP" in home and "생산 MRP" in home
    resp = client.post(reverse("mrp:prod_create"), demand_post([("FG-20004", 100000, date(2027, 1, 1))]))
    plan = MrpPlan.objects.get()
    assert resp.url == reverse("mrp:prod_detail", args=[plan.pk])
    assert plan.kind == PROD and plan.number.startswith("P")
    drafts = list(plan.lines.filter(order_qty__gt=0).values_list("item_code", flat=True))
    assert drafts == ["SB-10004"]
    html = client.get(reverse("mrp:prod_detail", args=[plan.pk])).content.decode()
    assert "사내 생산오더 초안" in html and "최근 단가" not in html and "업체코드" not in html
    assert plan.lines.get(item_code="SB-10004").vendor_id is None
    # 구매 MRP 주소로는 생산 MRP가 열리지 않고, 목록도 나뉨
    assert client.get(reverse("mrp:plan_detail", args=[plan.pk])).status_code == 404
    assert plan.number not in client.get(reverse("mrp:plan_list") + "?status=all").content.decode()
    assert plan.number in client.get(reverse("mrp:prod_list") + "?status=all").content.decode()
    from openpyxl import load_workbook
    from io import BytesIO
    wb = load_workbook(BytesIO(client.get(reverse("mrp:prod_export", args=[plan.pk])).content))
    assert wb.sheetnames == ["생산 목록"]
    rows = list(wb.active.values)
    assert rows[0] == ("품목코드", "품목명", "단위", "생산수량", "필요일", "제작기간(일)")
    assert [r[0] for r in rows[1:]] == ["SB-10004"]
    login(users["sup1"])
    assert client.get(reverse("mrp:prod_detail", args=[plan.pk])).status_code == 403
    assert client.get(reverse("mrp:prod_list")).status_code == 403


def test_edit_form_shows_plain_quantity_not_exponent(client, login, users):
    login(users["buyer"])
    client.post(reverse("mrp:plan_create"), demand_post([("FG-20001", 200, date(2027, 1, 1))]))
    plan = MrpPlan.objects.get()
    html = client.get(reverse("mrp:plan_edit", args=[plan.pk])).content.decode()
    assert 'value="200"' in html and "2E+2" not in html


def test_production_detail_lists_only_make_items_with_short_toggle(client, login, users):
    login(users["buyer"])
    client.post(reverse("mrp:prod_create"), demand_post([("FG-20001", 30000, date(2027, 1, 1))]))
    plan = MrpPlan.objects.get()
    html = client.get(reverse("mrp:prod_detail", args=[plan.pk])).content.decode()
    assert "SB-10001" in html and "RM-10001" not in html and "PK-10002" not in html
    assert "필요품목만" in html and "구매 MRP에서 다룹니다" not in html


def test_lists_are_numbered(client, login, users, plan):
    html = client.get(reverse("mrp:plan_list")).content.decode()
    assert '<th class="c">No</th>' in html and '<td class="c muted">1</td>' in html


def test_buy_list_excel_has_four_columns(client, plan):
    from io import BytesIO

    from openpyxl import load_workbook

    resp = client.get(reverse("mrp:plan_order_list", args=[plan.pk]))
    ws = load_workbook(BytesIO(resp.content)).active
    rows = list(ws.values)
    assert rows[0] == ("업체명", "품목코드", "수량", "납기")
    drafts = plan.lines.filter(order_qty__gt=0).select_related("vendor")
    vendors = {ln.vendor_id for ln in drafts}
    blanks = [i for i, r in enumerate(rows) if not any(r)]
    assert len(blanks) == len(vendors) - 1  # 업체가 바뀔 때마다 빈 줄
    for i in blanks:
        assert rows[i - 1][0] != rows[i + 1][0]
    rows = [r for r in rows if any(r)]
    assert len(rows) - 1 == drafts.count()
    ln = drafts.first()
    assert (ln.vendor.card_name, ln.item_code, float(ln.order_qty)) in {r[:3] for r in rows[1:]}
    assert client.get(reverse("mrp:prod_order_list", args=[plan.pk])).status_code == 404


def test_button_url_opened_after_login_goes_back_to_detail(client, login, users):
    """로그인이 끊긴 뒤 다시 계산을 누르면, 로그인 후 그 주소가 GET으로 열려도 오류 없이 상세로 감."""
    login(users["buyer"])
    client.post(reverse("mrp:prod_create"), demand_post([("FG-20004", 10, date(2027, 1, 1))]))
    plan = MrpPlan.objects.get()
    calc_at = plan.calculated_at
    resp = client.get(reverse("mrp:prod_recalc", args=[plan.pk]), follow=True)
    assert resp.redirect_chain[-1][0] == reverse("mrp:prod_detail", args=[plan.pk])
    assert "로그인이 끊겨" in resp.content.decode()
    plan.refresh_from_db()
    assert plan.calculated_at == calc_at  # GET으로는 다시 계산하지 않음
    client.logout()
    resp = client.post(reverse("mrp:prod_recalc", args=[plan.pk]))
    assert resp.status_code == 302 and "/accounts/login/" in resp.url


def xlsx(rows, name="mrp.xlsx"):
    from io import BytesIO

    from django.core.files.uploadedfile import SimpleUploadedFile
    from openpyxl import Workbook

    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    buf = BytesIO()
    wb.save(buf)
    return SimpleUploadedFile(name, buf.getvalue())


@pytest.mark.parametrize("url", ["mrp:plan_create", "mrp:prod_create"])
def test_excel_upload_fills_rows(client, login, users, url):
    login(users["buyer"])
    f = xlsx([["품목코드", "필요수량", "필요일"], ["FG-20001", 1200, date(2027, 1, 15)], ["FG-20002", "300", "2027-02-01"]])
    resp = client.post(reverse(url), {"title": "엑셀분", "note": "", "do_upload": "1", "upload": f})
    html = resp.content.decode()
    assert resp.status_code == 200 and not MrpPlan.objects.exists()  # 아직 저장 안 함
    assert 'value="FG-20001"' in html and 'value="1200"' in html and 'value="2027-01-15"' in html
    assert 'value="FG-20002"' in html and 'value="2027-02-01"' in html and 'value="엑셀분"' in html


@pytest.mark.parametrize("rows,msg", [
    ([["품목코드", "필요수량", "필요일", "비고"], ["FG-20001", 10, date(2027, 1, 1)]], "세 칸만"),
    ([["품목코드", "필요수량", "필요일"], ["FG-20001", 10, date(2027, 1, 1), "x"]], "세 칸만"),
    ([["품목코드", "필요수량", "필요일"], ["NOPE-9", 10, date(2027, 1, 1)], ["FG-20001", 10, date(2027, 1, 1)]], "2번째 줄: 품목코드 NOPE-9이(가) ERP에 없습니다"),
    ([["품목코드", "필요수량", "필요일"], ["FG-20001", 0, "내일"]], "0보다 큰 숫자"),
    ([["코드", "수량", "날짜"], ["FG-20001", 10, date(2027, 1, 1)]], "제목 줄"),
])
def test_excel_upload_rejected(client, login, users, rows, msg):
    login(users["buyer"])
    resp = client.post(reverse("mrp:prod_create"), {"title": "x", "do_upload": "1", "upload": xlsx(rows),
                                                     "d-TOTAL_FORMS": "1", "d-INITIAL_FORMS": "0",
                                                     "d-0-item_code": "FG-20004", "d-0-quantity": "5", "d-0-need_date": "2027-01-01"})
    html = resp.content.decode()
    assert "엑셀을 올리지 않았습니다" in html and msg in html
    assert 'value="FG-20001"' not in html  # 일부만 올라가지 않음
    assert 'value="FG-20004"' in html  # 화면에 적어 둔 줄은 그대로


def test_upload_template_and_edit_upload(client, plan):
    from io import BytesIO

    from openpyxl import load_workbook

    ws = load_workbook(BytesIO(client.get(reverse("mrp:upload_template")).content)).active
    assert [c.value for c in ws[1]] == ["품목코드", "필요수량", "필요일"]
    resp = client.post(reverse("mrp:plan_edit", args=[plan.pk]),
                       {"title": plan.title, "do_upload": "1",
                        "upload": xlsx([["품목코드", "필요수량", "필요일"], ["FG-20004", 7, date(2027, 3, 3)]])})
    assert 'value="FG-20004"' in resp.content.decode()


# ── 생산오더번호 MRP ──

ORDER = MrpPlan.Kind.ORDER


def mock_orders(path):
    import json

    data = json.loads(path.read_text(encoding="utf-8"))
    fg = {"FG-20001", "FG-20002", "FG-20003", "FG-20004"}
    open_ = [o for o in data["OWOR"] if o["Status"] in ("P", "R") and o["PlannedQty"] > o["CmpltQty"] and o["ItemCode"] in fg]
    closed = [o for o in data["OWOR"] if o["Status"] == "L"]
    return data, open_, closed


def order_post(rows, title="오더분"):
    data = {"title": title, "note": "", "d-TOTAL_FORMS": str(len(rows) + 1), "d-INITIAL_FORMS": "0",
            "d-MIN_NUM_FORMS": "0", "d-MAX_NUM_FORMS": "1000"}
    for i, (num, qty, need) in enumerate(rows):
        data.update({f"d-{i}-order_num": str(num), f"d-{i}-quantity": "" if qty is None else str(qty),
                     f"d-{i}-need_date": need.isoformat() if need else ""})
    return data


def test_order_rows_use_unissued_component_qty_scaled_by_demand():
    from types import SimpleNamespace

    from mrp.services import order_rows

    need = date(2027, 1, 20)
    d = SimpleNamespace(pk=1, order_num=500, quantity=D("50"), need_date=need)
    orders = {500: {"DocEntry": 9, "DocNum": 500, "PlannedQty": 100, "CmpltQty": 0, "Status": "R"}}
    lines = [{"DocEntry": 9, "ItemCode": "S1", "PlannedQty": 40, "IssuedQty": 10},  # 남은 30
             {"DocEntry": 9, "ItemCode": "S2", "PlannedQty": 5, "IssuedQty": 5}]  # 다 출고됨
    inputs, rows = order_rows([d], orders, lines)
    outs, comps = calculate(inputs, rows, [item("S1", on_hand=3, mtd="M")], ORDER)
    (c,) = comps
    assert outs[0].on_hand_used == 0 and outs[0].net_qty == 50  # 상위품목 재고 차감 없음
    assert c.item_code == "S1" and c.gross_qty == 15 and c.order_qty == 12 and c.in_scope  # 30 × 50/100 - 재고 3
    assert c.sources[0]["parent"] == "생산오더 500"


def test_order_mrp_from_erp_production_order(client, login, users, mock_path):
    data, open_, closed = mock_orders(mock_path)
    o = open_[0]
    login(users["buyer"])
    assert "생산오더번호 MRP 등록" in client.get(reverse("mrp:prod_list")).content.decode()
    resp = client.post(reverse("mrp:word_create"), order_post([(o["DocNum"], None, None)]))
    assert resp.status_code == 302
    plan = MrpPlan.objects.get()
    assert plan.kind == ORDER and plan.number.startswith("W") and not plan.calc_error
    d = plan.demands.get()
    assert d.order_num == o["DocNum"] and d.item_code == o["ItemCode"]
    assert d.quantity == o["PlannedQty"] - o["CmpltQty"] and d.need_date.isoformat() == o["DueDate"]  # 비우면 오더 값
    want = {r["ItemCode"]: D(str(r["PlannedQty"])) - D(str(r["IssuedQty"])) for r in data["WOR1"] if r["DocEntry"] == o["DocEntry"]}
    lines = list(plan.lines.all())
    assert lines and all(ln.item_code in want for ln in lines)
    for ln in lines:
        assert abs(ln.gross_qty - want[ln.item_code]) < D("0.001")
        assert ln.vendor_id is None
    html = client.get(reverse("mrp:word_detail", args=[plan.pk])).content.decode()
    assert "생산오더번호 MRP" in html and str(o["DocNum"]) in html and "구매 목록 엑셀" not in html
    assert client.get(reverse("mrp:word_order_list", args=[plan.pk])).status_code == 404
    assert client.get(reverse("mrp:prod_detail", args=[plan.pk])).status_code == 404  # 종류가 다르면 안 열림
    lst = client.get(reverse("mrp:word_list"), {"q": str(o["DocNum"])}).content.decode()
    assert plan.number in lst


def test_order_form_rejects_missing_closed_and_duplicate(client, login, users, mock_path):
    _, open_, closed = mock_orders(mock_path)
    login(users["buyer"])
    need = date(2027, 1, 1)
    for rows, msg in [([(99999999, 10, need)], "ERP에 없습니다"), ([(closed[0]["DocNum"], 10, need)], "마감 상태"),
                      ([(open_[0]["DocNum"], 10, need), (open_[0]["DocNum"], 5, need)], "두 번")]:
        resp = client.post(reverse("mrp:word_create"), order_post(rows))
        assert resp.status_code == 200 and msg in resp.content.decode()
    assert not MrpPlan.objects.exists()


def test_order_excel_upload_and_lookup(client, login, users, mock_path):
    from io import BytesIO

    from openpyxl import load_workbook

    _, open_, closed = mock_orders(mock_path)
    o1, o2 = open_[0], open_[1]
    login(users["buyer"])
    ws = load_workbook(BytesIO(client.get(reverse("mrp:word_upload_template")).content)).active
    assert [c.value for c in ws[1]] == ["생산오더번호", "필요수량", "필요일"]
    f = xlsx([["생산오더번호", "필요수량", "필요일"], [o1["DocNum"], 100, date(2027, 1, 15)], [str(o2["DocNum"]), None, None]])
    html = client.post(reverse("mrp:word_create"), {"title": "엑셀", "do_upload": "1", "upload": f}).content.decode()
    assert f'value="{o1["DocNum"]}"' in html and 'value="100"' in html and 'value="2027-01-15"' in html
    assert f'value="{o2["DocNum"]}"' in html and f'value="{o2["DueDate"]}"' in html  # 비운 칸은 오더 값으로
    assert not MrpPlan.objects.exists()
    for rows, msg in [([["생산오더번호", "필요수량", "필요일"], [o1["DocNum"], 1, None, "x"]], "세 칸만"),
                      ([["품목코드", "필요수량", "필요일"], [o1["DocNum"], 1, None]], "제목 줄"),
                      ([["생산오더번호", "필요수량", "필요일"], [closed[0]["DocNum"], 1, None], [o1["DocNum"], 1, None]], "마감 상태"),
                      ([["생산오더번호", "필요수량", "필요일"], ["ABC", 1, None]], "숫자여야")]:
        html = client.post(reverse("mrp:word_create"), {"title": "x", "do_upload": "1", "upload": xlsx(rows)}).content.decode()
        assert "엑셀을 올리지 않았습니다" in html and msg in html, msg
        assert f'value="{o1["DocNum"]}"' not in html
    j = client.get(reverse("mrp:word_lookup"), {"n": o1["DocNum"]}).json()
    assert j["problem"] is None and j["item_code"] == o1["ItemCode"]
    assert "마감" in client.get(reverse("mrp:word_lookup"), {"n": closed[0]["DocNum"]}).json()["problem"]


def test_vendor_cannot_open_order_mrp(client, login, users):
    login(users["sup1"])
    assert client.get(reverse("mrp:word_list")).status_code in (302, 403)
