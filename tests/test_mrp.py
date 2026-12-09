from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from django.urls import reverse
from django.utils import timezone

from mrp.models import MrpLine, MrpPlan
from mrp.services import DemandIn, calculate, order_quantity

pytestmark = pytest.mark.django_db


def item(code, on_hand=0, on_order=0, moq=0, mult=0, lead=None, vendor="V1", price=100):
    return {"ItemCode": code, "ItemName": code, "InvntryUom": "EA", "OnHand": on_hand, "OnOrder": on_order,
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
    assert "SAP에 없는 품목코드" in html and "필요일을 입력" in html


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
        assert "구매 MRP" not in client.get(reverse("dashboard:home")).content.decode()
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
    assert "SAP에서 읽지 못했습니다" in plan.calc_error and not plan.lines.exists()


def test_item_lookup(client, login, users):
    login(users["buyer"])
    data = client.get(reverse("mrp:item_lookup"), {"q": "FG-2000"}).json()
    assert any(i["code"] == "FG-20001" for i in data["items"])
