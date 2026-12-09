import pytest
from django.urls import reverse

from deliveries.models import Delivery
from orders import services as osvc
from sap.models import PurchaseOrder

from .test_deliveries import _open_line, _post

PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148"


@pytest.mark.django_db
def test_phone_goes_to_mobile_and_can_switch_to_pc(client, login, users):
    login(users["sup2"])
    r = client.get(reverse("dashboard:home"), HTTP_USER_AGENT=PHONE)
    assert r.status_code == 302 and r.url == reverse("m:home")
    assert client.get(reverse("m:home"), HTTP_USER_AGENT=PHONE).status_code == 200
    client.get(reverse("m:pc"))
    assert client.get(reverse("dashboard:home"), HTTP_USER_AGENT=PHONE).status_code == 200
    client.get(reverse("m:pc") + "?m=1")
    assert client.get(reverse("dashboard:home"), HTTP_USER_AGENT=PHONE).status_code == 302
    # PC 브라우저는 그대로
    assert client.get(reverse("dashboard:home"), HTTP_USER_AGENT="Mozilla/5.0 (Windows NT 10.0)").status_code == 200


@pytest.mark.django_db
def test_vendor_accepts_and_rejects_on_phone(client, login, users):
    from accounts.models import Role
    from sap.models import BusinessPartner
    from tests.conftest import make_user

    v7 = make_user("v7", Role.VENDOR, [BusinessPartner.objects.get(pk="V1007")])
    login(v7)
    new = osvc.confirm_state_filter(osvc.scoped_orders(v7), "new").order_by("doc_entry")
    po1, po2 = list(new[:2])
    body = client.get(reverse("m:po_list") + "?f=new").content.decode()
    assert str(po1.doc_num) in body
    assert client.get(reverse("m:po_detail", args=[po1.doc_entry])).status_code == 200
    client.post(reverse("m:po_accept", args=[po1.doc_entry]))
    assert osvc.current_confirmation(po1).status == "confirmed"
    r = client.post(reverse("m:po_reject", args=[po2.doc_entry]), {"reason": ""})
    assert osvc.current_confirmation(po2) is None or osvc.current_confirmation(po2).status != "rejected"
    client.post(reverse("m:po_reject", args=[po2.doc_entry]), {"reason": "단가 확인 필요"})
    assert osvc.current_confirmation(po2).status == "rejected"


@pytest.mark.django_db
def test_vendor_cannot_see_other_company_on_phone(client, login, users):
    other = PurchaseOrder.objects.exclude(partner_id="V1001").first()
    login(users["sup2"])
    assert client.get(reverse("m:po_detail", args=[other.doc_entry])).status_code == 404
    assert client.get(reverse("m:scan")).status_code == 403


@pytest.mark.django_db
def test_buyer_scans_and_receives(client, login, users):
    login(users["sup2"])
    line = _open_line("V1001")
    _post(client, "V1001", {line.pk: "1"})
    d = Delivery.objects.get()
    login(users["buyer"])
    r = client.get(reverse("m:scan"), {"code": d.number.lower()})
    assert r.status_code == 302 and r.url == reverse("m:dn_detail", args=[d.number])
    body = client.get(r.url).content.decode()
    assert line.item_code in body and "입고 확인" in body
    assert "찾지 못했습니다" in client.get(reverse("m:scan"), {"code": "D0000-9999"}, follow=True).content.decode()
    client.post(reverse("m:dn_receive", args=[d.number]), {"note": "이상 없음"})
    d.refresh_from_db()
    assert d.status == Delivery.Status.RECEIVED and d.receive_note == "이상 없음"
