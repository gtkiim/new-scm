import pytest
from django.urls import reverse

from accounts.models import ActivityLog
from orders.models import PoConfirmation
from sap.models import PurchaseOrder, WorkOrder

pytestmark = pytest.mark.django_db


def own_open_po(user):
    po = PurchaseOrder.objects.filter(status="open", partner__in=user.partners.all()).first()
    if po is None:
        # 예시 데이터는 오늘 날짜 기준이라 업체에 열린 발주가 없을 수 있다
        po = PurchaseOrder.objects.filter(status="open").order_by("doc_entry").first()
        user.partners.add(po.partner)
    return po


def test_supplier_sees_only_own_orders(client, login, users):
    login(users["sup1"])
    resp = client.get(reverse("orders:po_list"))
    codes = {po.partner_id for po in resp.context["page"]}
    assert codes == set(users["sup1"].partner_codes)


def test_supplier_cannot_open_other_company_po(client, login, users):
    other = own_open_po(users["sup2"]) or PurchaseOrder.objects.filter(partner__in=users["sup2"].partners.all()).first()
    login(users["sup1"])
    assert client.get(reverse("orders:po_detail", args=[other.doc_entry])).status_code == 404
    assert client.post(reverse("orders:po_confirm", args=[other.doc_entry])).status_code == 404


def test_supplier_confirms_po(client, login, users):
    po = own_open_po(users["sup1"])
    login(users["sup1"])
    resp = client.post(reverse("orders:po_confirm", args=[po.doc_entry]), REMOTE_ADDR="1.2.3.4")
    assert resp.status_code == 302
    c = PoConfirmation.objects.get(po=po, is_current=True)
    assert c.status == "confirmed" and c.confirmed_by == users["sup1"] and c.confirmed_ip == "1.2.3.4"
    from orders.services import full_snapshot

    assert c.snapshot == full_snapshot(po)
    assert ActivityLog.objects.filter(action="po_confirm").exists()
    # 두 번 확인 불가
    assert client.post(reverse("orders:po_confirm", args=[po.doc_entry])).status_code == 403


def test_purchaser_cannot_confirm_but_can_cancel(client, login, users):
    po = own_open_po(users["sup1"])
    login(users["sup1"])
    client.post(reverse("orders:po_confirm", args=[po.doc_entry]))
    login(users["buyer"])
    assert client.post(reverse("orders:po_confirm", args=[po.doc_entry])).status_code == 403
    client.post(reverse("orders:po_cancel", args=[po.doc_entry]), {"reason": "수량 재협의"})
    c = PoConfirmation.objects.get(po=po, is_current=True)
    assert c.status == "canceled" and c.cancel_reason == "수량 재협의"
    # 취소되면 공급업체가 다시 확인할 수 있음
    login(users["sup1"])
    client.post(reverse("orders:po_confirm", args=[po.doc_entry]))
    assert PoConfirmation.objects.get(po=po, is_current=True).status == "confirmed"
    assert PoConfirmation.objects.filter(po=po).count() == 2


def test_filters(client, login, users):
    login(users["buyer"])
    for f in ["todo", "due_week", "overdue", "new7", "stale"]:
        assert client.get(reverse("orders:po_list"), {"f": f}).status_code == 200
    resp = client.get(reverse("orders:po_list"), {"confirm": "confirmed"})
    assert resp.context["total"] == 0
    resp = client.get(reverse("orders:po_list"), {"q": "용기"})
    assert resp.context["total"] > 0


def test_htmx_partial(client, login, users):
    login(users["buyer"])
    resp = client.get(reverse("orders:po_list"), HTTP_HX_REQUEST="true", HTTP_HX_TARGET="po-results")
    assert b"<html" not in resp.content and "엑셀" in resp.content.decode()


def test_excel_export(client, login, users):
    login(users["sup1"])
    resp = client.get(reverse("orders:po_export"))
    assert resp.status_code == 200
    assert resp["Content-Type"].startswith("application/vnd.openxmlformats")
    from io import BytesIO

    from openpyxl import load_workbook

    ws = load_workbook(BytesIO(resp.content)).active
    codes = {row[1] for row in ws.iter_rows(min_row=2, values_only=True)}
    assert codes == set(users["sup1"].partner_codes)


def test_work_orders_scope(client, login, users):
    login(users["prod"])
    resp = client.get(reverse("orders:wo_list"))
    assert {w.partner_id for w in resp.context["page"]} <= set(users["prod"].partner_codes)
    assert resp.context["page"].paginator.count == WorkOrder.objects.filter(partner__in=users["prod"].partners.all()).count()
    # 작업지시만 받는 외주업체도 발주 화면은 열리지만 자기 발주(0건)만 보임
    resp = client.get(reverse("orders:po_list"))
    assert resp.status_code == 200 and resp.context["total"] == 0


def test_vendor_doing_both_sees_po_and_work_orders(client, login, users):
    login(users["sup1"])
    assert client.get(reverse("orders:po_list")).context["total"] > 0
    wo = client.get(reverse("orders:wo_list"))
    assert wo.context["page"].paginator.count > 0
    assert {w.partner_id for w in wo.context["page"]} == {"V1009"}
    body = client.get(reverse("dashboard:home")).content.decode()
    assert "최근 7일 새 발주" in body and "진행 중 작업지시" in body


def test_po_only_vendor_has_no_work_order_cards(client, login, users):
    login(users["sup2"])
    assert "진행 중 작업지시" not in client.get(reverse("dashboard:home")).content.decode()


@pytest.mark.parametrize("who", ["admin", "buyer", "sup1", "prod"])
def test_dashboard_by_role(client, login, users, who):
    login(users[who])
    resp = client.get(reverse("dashboard:home"))
    assert resp.status_code == 200
    body = resp.content.decode()
    expect = {"admin": "잠긴 계정", "buyer": "협력사별", "sup1": "최근 7일 새 발주", "prod": "진행 중 작업지시"}[who]
    assert expect in body


def test_admin_pages(client, login, users):
    login(users["admin"])
    for name in ["accounts:user_list", "accounts:login_history", "dashboard:sync_status"]:
        assert client.get(reverse(name)).status_code == 200
    assert client.get(reverse("accounts:login_history"), {"tab": "activity"}).status_code == 200
    assert client.get(reverse("accounts:user_edit", args=[users["sup1"].pk])).status_code == 200
    assert client.post(reverse("dashboard:sync_now")).status_code == 302


@pytest.mark.parametrize("name", ["quality:ncr_list"])
def test_new_menus_open(client, login, users, name):
    login(users["sup1"])
    resp = client.get(reverse(name))
    assert resp.status_code == 200 and "시정조치(NCR)" in resp.content.decode()
    body = client.get(reverse("dashboard:home")).content.decode()
    for label in ["발주관리", "납품관리", "납품서 생성", "납품서 조회/출력", "품질관리", "시정조치(NCR)"]:
        assert label in body


@pytest.mark.django_db
def test_bulk_accept_reject_and_print(client, login, users):
    from orders.models import PoConfirmation
    from sap.models import PurchaseOrder

    from accounts.models import Role
    from sap.models import BusinessPartner
    from tests.conftest import make_user

    from django.db.models import Count

    # 목 데이터는 오늘 날짜 기준으로 만들어지므로, 미결 발주가 3건 이상인 업체를 골라 씀
    code = (PurchaseOrder.objects.filter(status="open").values("partner_id").annotate(n=Count("pk"))
            .filter(n__gte=3).order_by("partner_id").values_list("partner_id", flat=True).first())
    v7 = make_user("v7", Role.VENDOR, [BusinessPartner.objects.get(pk=code)])
    login(v7)
    pos = list(PurchaseOrder.objects.filter(partner_id=code, status="open").order_by("doc_entry")[:3])
    assert len(pos) == 3
    body = client.get(reverse("orders:po_list")).content.decode()
    assert "신규(수락대기)" in body and "INCOTERMS" not in body and "구매그룹" not in body
    client.post(reverse("orders:po_bulk"), {"op": "accept", "ids": [pos[0].pk, pos[1].pk]})
    assert PoConfirmation.objects.filter(po__in=pos[:2], is_current=True, status="confirmed").count() == 2
    # 사유 없으면 거부 안 됨
    client.post(reverse("orders:po_bulk"), {"op": "reject", "ids": [pos[2].pk]})
    assert not PoConfirmation.objects.filter(po=pos[2]).exists()
    client.post(reverse("orders:po_bulk"), {"op": "reject", "reason": "납기 불가", "ids": [pos[2].pk]})
    c = PoConfirmation.objects.get(po=pos[2], is_current=True)
    assert c.status == "rejected" and c.reject_reason == "납기 불가"
    body = client.get(reverse("orders:po_list"), {"confirm": "rejected"}).content.decode()
    assert str(pos[2].doc_num) in body
    resp = client.get(reverse("orders:po_print", args=[pos[0].pk]))
    assert resp.status_code == 200 and "발 주 서" in resp.content.decode()
    # 다른 업체 발주는 수락 못 함
    other = PurchaseOrder.objects.filter(status="open").exclude(partner_id=code).first()
    client.post(reverse("orders:po_bulk"), {"op": "accept", "ids": [other.pk]})
    assert not PoConfirmation.objects.filter(po=other).exists()
    assert client.get(reverse("orders:po_print", args=[other.pk])).status_code == 404
