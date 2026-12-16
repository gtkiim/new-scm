"""견적 비교·단가 계약, 업체 평가, 자동 발주 제안·승인, 알림."""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role
from contracts.models import PriceContract
from contracts.services import expiring, mismatches
from evaluation.services import VendorScore, evaluate
from mrp.models import MrpPlan
from mrp.services import auto_calculate, create_daily_auto
from notify import alerts
from notify.models import Outbox
from quotes.models import Rfq, RfqVendor
from sap.models import GoodsReturn, PurchaseOrder, PurchaseOrderLine
from tests.conftest import make_user

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()


@pytest.fixture(autouse=True)
def media(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


def _rfq(client, vendors):
    data = {
        "title": "브래킷 견적", "reply_due": (TODAY + timedelta(days=7)).isoformat(), "vendors": [v.pk for v in vendors],
        "lines-TOTAL_FORMS": "2", "lines-INITIAL_FORMS": "0", "lines-MIN_NUM_FORMS": "0", "lines-MAX_NUM_FORMS": "1000",
        "lines-0-item_code": "PK-10001", "lines-0-quantity": "1000",
        "lines-1-item_code": "PK-10002", "lines-1-quantity": "500",
        "files": [SimpleUploadedFile("d.pdf", b"%PDF", content_type="application/pdf")],
    }
    assert client.post(reverse("quotes:rfq_create"), data).status_code == 302
    return Rfq.objects.latest("pk")


def _reply(client, rfq, v, p1, p2, amount="", lead="10"):
    pre = f"v{v.pk}"
    return client.post(reverse("quotes:rfq_reply", args=[rfq.pk, v.pk]), {
        f"{pre}-decision": "replied", f"{pre}-amount": amount, f"{pre}-lead_days": lead,
        f"{pre}-price_1": p1, f"{pre}-price_2": p2, f"{pre}-reply_note": "",
    })


# ── 견적 비교와 단가 계약 ──

def test_line_prices_fill_amount_compare_select_and_contract(client, login, users):
    users["buyer"].email = "buyer@co.example"
    users["buyer"].save()
    login(users["buyer"])
    rfq = _rfq(client, [users["sup1"].partners.first(), users["sup2"].partners.first()])
    v1 = rfq.vendors.get(partner=users["sup1"].partners.first())
    v2 = rfq.vendors.get(partner=users["sup2"].partners.first())

    login(users["sup1"])
    assert _reply(client, rfq, v1, "120", "300").status_code == 302  # 금액 비움 → 단가 × 수량
    v1.refresh_from_db()
    assert v1.amount == 120 * 1000 + 300 * 500 and v1.line_prices.count() == 2
    # 구매담당에게 회신 알림
    assert Outbox.objects.filter(kind="rfq_replied", to="buyer@co.example").exists()
    login(users["sup2"])
    assert _reply(client, rfq, v2, "110", "", amount="260000", lead="5").status_code == 302

    login(users["buyer"])
    html = client.get(reverse("quotes:rfq_detail", args=[rfq.pk])).content.decode()
    assert 'id="compare"' in html and "최저 +" in html
    # 단가를 일부만 넣고 금액도 없으면 오류
    login(users["sup2"])
    resp = _reply(client, rfq, v2, "110", "")
    assert resp.status_code == 200 and "품목별 단가를 모두" in resp.content.decode()

    login(users["buyer"])
    client.post(reverse("quotes:rfq_select", args=[rfq.pk, v1.pk]), {"reason": "납기·품질"})
    client.post(reverse("quotes:rfq_select", args=[rfq.pk, v2.pk]), {"reason": "최저가"})
    assert list(rfq.vendors.filter(selected=True)) == [v2]  # 한 곳만

    form = client.get(reverse("contracts:create") + f"?rfq={rfq.pk}").content.decode()
    assert "110" in form and v2.partner_id in form
    resp = client.post(reverse("contracts:create"), {
        "rfq": rfq.pk, "partner": v2.partner_id, "valid_from": TODAY.isoformat(),
        "valid_to": (TODAY + timedelta(days=20)).isoformat(),
        "l-TOTAL_FORMS": "1", "l-INITIAL_FORMS": "0", "l-MIN_NUM_FORMS": "0", "l-MAX_NUM_FORMS": "1000",
        "l-0-item_code": "PK-10001", "l-0-price": "110",
    })
    assert resp.status_code == 302
    c = PriceContract.objects.get()
    assert c.rfq == rfq and c.item_name and c.price == 110
    assert expiring(TODAY, 30) == [c]

    # 새 계약이 시작되면 앞 계약은 전날로 끝남
    resp = client.post(reverse("contracts:create"), {
        "partner": v2.partner_id, "valid_from": (TODAY + timedelta(days=10)).isoformat(),
        "valid_to": (TODAY + timedelta(days=400)).isoformat(),
        "l-TOTAL_FORMS": "1", "l-INITIAL_FORMS": "0", "l-MIN_NUM_FORMS": "0", "l-MAX_NUM_FORMS": "1000",
        "l-0-item_code": "PK-10001", "l-0-price": "115",
    })
    assert resp.status_code == 302
    c.refresh_from_db()
    assert c.valid_to == TODAY + timedelta(days=9) and "새 계약" in c.end_reason
    assert expiring(TODAY, 30) == []  # 이어지는 새 계약이 있으면 만료 알림 없음


def test_contract_mismatch_and_vendor_scope(client, login, users):
    ln = PurchaseOrderLine.objects.filter(po__partner_id="V1001", price__gt=0).exclude(
        po__status=PurchaseOrder.Status.CANCELED).select_related("po").first()
    c = PriceContract.objects.create(partner_id="V1001", item_code=ln.item_code, price=ln.price + 10,
                                     valid_from=ln.po.doc_date, valid_to=ln.po.doc_date, created_by=users["buyer"])
    rows = mismatches(ln.po.doc_date, ln.po.doc_date)
    assert any(r[0].pk == ln.pk and r[1] == c and r[2] == -10 for r in rows)
    PriceContract.objects.create(partner_id="V1009", item_code="X", price=1, valid_from=TODAY, valid_to=TODAY,
                                 created_by=users["buyer"])
    login(users["buyer"])
    html = client.get(reverse("contracts:list") + "?f=all").content.decode()
    assert ln.item_code in html and ">X <" in html
    login(users["sup2"])  # V1001: 외주업체는 단가 계약을 볼 수 없음
    assert client.get(reverse("contracts:list") + "?f=all").status_code == 403
    assert client.get(reverse("contracts:check")).status_code == 403
    assert client.get(reverse("contracts:create")).status_code == 403


# ── 업체 평가 ──

def test_score_weights_and_grades():
    v = VendorScore(code="V", name="v")
    assert v.score is None and v.grade == "-"
    v.due_lines, v.on_time_lines = 10, 9  # 45/50
    v.received_qty, v.returned_qty = D("1000"), D("10")  # 1% → 30 × 0.8 = 24
    v.orders = 3  # 단가 변동 없음 → 20
    assert round(v.score, 1) == 89.0 and v.grade == "B"
    v2 = VendorScore(code="W", name="w", due_lines=4, on_time_lines=4)  # 납기만 → 100점 환산
    assert v2.score == 100 and v2.grade == "A"


def test_evaluate_on_time_defect_and_price(synced, users):
    rows = evaluate(TODAY - timedelta(days=180), TODAY, TODAY)
    assert rows and all(r.score is None or 0 <= r.score <= 100 for r in rows)
    late = [ln for r in rows for ln in r.lines if not ln.on_time]
    assert late, "목 데이터에는 늦게 들어온 줄이 있어야 함"
    assert all(ln.days_late > 0 for ln in late)
    assert GoodsReturn.objects.exists() and any(r.returned_qty > 0 for r in rows)
    # 단가 인상률은 단가변동 화면과 같은 계산
    from analysis.services import price_changes

    r = next(r for r in rows if r.price_changes)
    same = price_changes(TODAY - timedelta(days=180), TODAY, partner=r.code)
    assert len(same) == len(r.price_changes)


def test_evaluation_pages_for_buyer_only(client, login, users):
    login(users["buyer"])
    resp = client.get(reverse("evaluation:list") + "?p=this_year")
    assert resp.status_code == 200 and "업체 평가" in resp.content.decode()
    assert client.get(reverse("evaluation:detail", args=["V1001"]) + "?p=this_year").status_code == 200
    assert client.get(reverse("evaluation:export") + "?p=this_year")["Content-Type"].startswith("application/vnd")
    login(users["sup1"])
    assert client.get(reverse("evaluation:list")).status_code == 403


# ── 자동 발주 제안과 승인 ──

def p(code, on_hand=0, on_order=0, lead=7, moq=0, mult=0, min_level=0):
    return {"ItemCode": code, "ItemName": code, "InvntryUom": "EA", "OnHand": on_hand, "OnOrder": on_order,
            "U_MrpLead": lead, "U_MrpMoq": moq, "U_MrpMultiple": mult, "U_MrpVendor": "V1001", "U_MrpPrice": 10,
            "MinLevel": min_level}


def test_auto_calculate_reorder_point_and_target():
    today = date(2027, 1, 1)
    usage = [{"ItemCode": "A", "Qty": 900}, {"ItemCode": "B", "Qty": 900}, {"ItemCode": "C", "Qty": 0}]
    rows = auto_calculate([p("A", on_hand=100, on_order=50), p("B", on_hand=5000), p("C", min_level=20, on_hand=5)],
                          usage, today, usage_days=90, cover_days=14, safety_days=7)
    # A: 하루 10, 안전 70, 발주점 10×7+70=140, 가용 150 > 140 → 제안 없음
    assert {r.item_code for r in rows} == {"C"}  # A는 아직 발주점 위, B는 재고 넉넉, C는 최소 재고 아래
    rows = auto_calculate([p("A", on_hand=60, on_order=40, moq=100, mult=50)], usage, today, 90, 14, 7)
    (a,) = rows
    assert a.daily == 10 and a.safety == 70 and a.target == 10 * 21 + 70  # 280
    assert a.shortage == 180 and a.order_qty == 200  # MOQ 100 → 배수 50으로 올림
    assert a.need_date == today + timedelta(days=3) and a.order_by == a.need_date - timedelta(days=7)


def test_auto_plan_page_daily_creation_and_approval_flow(client, login, users, settings):
    buyer, admin = users["buyer"], users["admin"]
    boss = make_user("boss", Role.PURCHASER)
    boss.can_approve, boss.email = True, "boss@co.example"
    boss.save()
    buyer.email = "buyer@co.example"
    buyer.save()

    plan = create_daily_auto(TODAY)
    assert plan is not None and plan.is_auto and plan.lines.filter(order_qty__gt=0).exists()
    assert create_daily_auto(TODAY) is None  # 하루 한 번

    login(buyer)
    assert client.get(reverse("mrp:auto_list")).status_code == 200
    html = client.get(reverse("mrp:auto_detail", args=[plan.pk])).content.decode()
    assert "계산 조건" in html and "승인 요청" in html
    # 승인권자가 있으면 바로 발주 완료로 못 바꿈
    client.post(reverse("mrp:auto_status", args=[plan.pk]))
    plan.refresh_from_db()
    assert plan.status == MrpPlan.Status.DRAFT
    client.post(reverse("mrp:auto_request", args=[plan.pk]), {"note": "급함"})
    plan.refresh_from_db()
    assert plan.status == MrpPlan.Status.REQUESTED and plan.is_locked
    assert Outbox.objects.filter(kind="approval_req", to="boss@co.example").exists()
    # 요청한 사람(승인권자 아님)은 승인 못 함
    client.post(reverse("mrp:auto_decide", args=[plan.pk]), {"decision": "approve"})
    plan.refresh_from_db()
    assert plan.status == MrpPlan.Status.REQUESTED

    login(boss)
    client.post(reverse("mrp:auto_decide", args=[plan.pk]), {"decision": "return"})  # 사유 없이 반려 안 됨
    plan.refresh_from_db()
    assert plan.status == MrpPlan.Status.REQUESTED
    client.post(reverse("mrp:auto_decide", args=[plan.pk]), {"decision": "return", "note": "수량 줄여 주세요"})
    plan.refresh_from_db()
    assert plan.status == MrpPlan.Status.DRAFT and plan.returned
    assert Outbox.objects.filter(kind="approval_done", to="buyer@co.example").exists()

    login(buyer)
    client.post(reverse("mrp:auto_request", args=[plan.pk]))
    login(boss)
    client.post(reverse("mrp:auto_decide", args=[plan.pk]), {"decision": "approve", "note": "OK"})
    login(buyer)
    client.post(reverse("mrp:auto_status", args=[plan.pk]))
    plan.refresh_from_db()
    assert plan.status == MrpPlan.Status.ORDERED

    # 다음 날: 손대지 않은 작성 중 자동 제안만 새 것으로 바뀜 (발주 완료된 것은 남음)
    stale = create_daily_auto(TODAY + timedelta(days=1))
    assert stale is not None and MrpPlan.objects.filter(pk=plan.pk).exists()


def test_purchase_mrp_without_approvers_works_as_before(client, login, users):
    plan = create_daily_auto(TODAY)
    login(users["buyer"])
    client.post(reverse("mrp:auto_status", args=[plan.pk]))
    plan.refresh_from_db()
    assert plan.status == MrpPlan.Status.ORDERED


# ── 알림 ──

def test_daily_alerts_vendor_due_and_overdue_and_buyer_summary(users, settings):
    settings.KAKAO_PROVIDER = "log"
    settings.ALERT_VENDOR_DAILY = True
    sup = users["sup2"]  # V1001
    sup.email, sup.phone, sup.notify_kakao = "v@vendor.example", "010-1234-5678", True
    sup.save()
    users["buyer"].email = "buyer@co.example"
    users["buyer"].save()
    ln = PurchaseOrderLine.objects.filter(po__partner_id="V1001").select_related("po").first()
    po = ln.po
    PurchaseOrder.objects.filter(pk=po.pk).update(status=PurchaseOrder.Status.OPEN)
    PurchaseOrderLine.objects.filter(pk=ln.pk).update(line_open=True, open_qty=ln.quantity, ship_date=TODAY + timedelta(days=2))
    other = PurchaseOrderLine.objects.filter(po=po).exclude(pk=ln.pk).first() or ln
    if other.pk != ln.pk:
        PurchaseOrderLine.objects.filter(pk=other.pk).update(line_open=True, open_qty=1, ship_date=TODAY - timedelta(days=4))

    out = alerts.daily(TODAY)
    assert out["납기 임박"] >= 1
    mail = Outbox.objects.get(kind="due_soon", ref=f"V1001-{TODAY:%Y%m%d}", channel="email")
    assert str(po.doc_num) in mail.body and mail.to == "v@vendor.example"
    assert Outbox.objects.filter(kind="due_soon", channel="kakao", to="01012345678").exists()
    assert Outbox.objects.filter(kind="buyer_daily", to="buyer@co.example").exists()
    before = Outbox.objects.count()
    alerts.daily(TODAY)  # 같은 날 다시 돌려도 겹치지 않음
    assert Outbox.objects.count() == before

    from notify.services import send_pending

    sent, failed = send_pending()
    assert failed == 0 and sent == before


def test_maybe_run_daily_once_per_day_after_hour(users, settings):
    settings.ALERT_DAILY_HOUR = 8
    tz = timezone.get_current_timezone()
    early = timezone.make_aware(timezone.datetime.combine(TODAY, timezone.datetime.min.time()).replace(hour=7), tz)
    assert alerts.maybe_run_daily(early) is None
    late = early.replace(hour=9)
    assert alerts.maybe_run_daily(late) is not None
    assert alerts.maybe_run_daily(late.replace(hour=15)) is None
    assert MrpPlan.objects.filter(kind=MrpPlan.Kind.AUTO).count() == 1


def test_po_reject_notifies_buyers(client, login, users):
    users["buyer"].email = "buyer@co.example"
    users["buyer"].save()
    from orders.services import confirm_state_filter

    po = confirm_state_filter(PurchaseOrder.objects.filter(partner_id="V1001"), "new").first()
    login(users["sup2"])
    client.post(reverse("orders:po_reject", args=[po.doc_entry]), {"reason": "납기 어려움"})
    m = Outbox.objects.get(kind="po_rejected")
    assert "납기 어려움" in m.body and m.to == "buyer@co.example"


def test_user_form_approver_and_kakao_validation(client, login, users):
    login(users["admin"])
    u = users["sup1"]
    data = {"username": u.username, "display_name": "x", "email": "", "phone": "", "role": "vendor",
            "partners": [u.partners.first().pk], "can_approve": "on", "notify_kakao": "on", "is_active": "on"}
    html = client.post(reverse("accounts:user_edit", args=[u.pk]), data).content.decode()
    assert "승인권자가 될 수 없습니다" in html and "휴대폰 번호" in html
