"""발주 긴급도: 구매담당이 긴급/우선/보통을 정하고, 외주업체는 보기만."""

import pytest
from django.urls import reverse

from accounts.models import ActivityLog
from orders.models import PoUrgency
from sap.models import PurchaseOrder

from .test_orders import own_open_po

pytestmark = pytest.mark.django_db

PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148"


def _set(client, po, level, htmx=True):
    headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
    return client.post(reverse("orders:po_urgency", args=[po.doc_entry]), {"level": level}, **headers)


def test_buyer_sets_urgency_from_po_list(client, login, users):
    po = own_open_po(users["sup2"])
    login(users["buyer"])
    body = client.get(reverse("orders:po_list")).content.decode()
    assert 'name="level"' in body and "긴급도" in body

    r = _set(client, po, "urgent")
    assert r.status_code == 200 and "urg-urgent" in r.content.decode()
    assert PoUrgency.objects.get(po=po).level == 1
    _set(client, po, "high")
    assert PoUrgency.objects.get(po=po).level == 2
    _set(client, po, "normal")
    assert not PoUrgency.objects.filter(po=po).exists()  # 보통은 저장하지 않음
    assert ActivityLog.objects.filter(action="po_urgency").count() == 3

    r = _set(client, po, "nonsense")
    assert r.status_code == 400


def test_buyer_sets_urgency_from_detail_without_htmx(client, login, users):
    po = own_open_po(users["sup2"])
    login(users["buyer"])
    r = _set(client, po, "urgent", htmx=False)
    assert r.status_code == 302 and r.url == reverse("orders:po_detail", args=[po.doc_entry])
    body = client.get(r.url).content.decode()
    assert 'class="urg-select urg-urgent' in body


def test_vendor_sees_urgency_but_cannot_change(client, login, users):
    po = own_open_po(users["sup2"])
    PoUrgency.objects.create(po=po, level=1, updated_by=users["buyer"])
    login(users["sup2"])
    assert _set(client, po, "normal").status_code == 403
    assert PoUrgency.objects.get(po=po).level == 1

    body = client.get(reverse("orders:po_list")).content.decode()
    assert 'name="level"' not in body and '<span class="urg urg-urgent"' in body
    detail = client.get(reverse("orders:po_detail", args=[po.doc_entry])).content.decode()
    assert "'긴급' 발주로 표시했습니다" in detail
    home = client.get(reverse("dashboard:home")).content.decode()
    assert "긴급·우선 미결 발주" in home


def test_filter_and_sort_by_urgency(client, login, users):
    login(users["buyer"])
    pos = list(PurchaseOrder.objects.filter(status="open").order_by("doc_entry")[:3])
    PoUrgency.objects.create(po=pos[0], level=2, updated_by=users["buyer"])
    PoUrgency.objects.create(po=pos[1], level=1, updated_by=users["buyer"])

    page = client.get(reverse("orders:po_list") + "?urg=hot").context["page"]
    assert {p.doc_entry for p in page} == {pos[0].doc_entry, pos[1].doc_entry}
    page = client.get(reverse("orders:po_list") + "?urg=urgent").context["page"]
    assert [p.doc_entry for p in page] == [pos[1].doc_entry]
    page = client.get(reverse("orders:po_list") + "?f=urgent").context["page"]
    assert {p.doc_entry for p in page} == {pos[0].doc_entry, pos[1].doc_entry}
    page = client.get(reverse("orders:po_list") + "?urg=normal").context["page"]
    assert pos[0].doc_entry not in {p.doc_entry for p in page}
    # 긴급도 정렬: 긴급 → 우선 → 보통
    page = list(client.get(reverse("orders:po_list") + "?o=urg").context["page"])
    assert [p.doc_entry for p in page[:2]] == [pos[1].doc_entry, pos[0].doc_entry]

    r = client.get(reverse("orders:po_export") + "?urg=hot")
    from io import BytesIO

    from openpyxl import load_workbook

    ws = load_workbook(BytesIO(r.content)).active
    assert ws["P1"].value == "긴급도"  # 기존 칸 순서는 그대로 두고 맨 뒤에
    assert {row[15].value for row in ws.iter_rows(min_row=2)} == {"긴급", "우선"}


def test_urgency_on_phone(client, login, users):
    po = own_open_po(users["sup2"])
    PoUrgency.objects.create(po=po, level=1, updated_by=users["buyer"])
    login(users["sup2"])
    home = client.get(reverse("m:home"), HTTP_USER_AGENT=PHONE).content.decode()
    assert "긴급·우선 미결 발주" in home
    r = client.get(reverse("m:po_list") + "?f=urgent", HTTP_USER_AGENT=PHONE)
    assert [p.doc_entry for p in r.context["rows"]] == [po.doc_entry]
    assert "urg-urgent" in r.content.decode()
    detail = client.get(reverse("m:po_detail", args=[po.doc_entry]), HTTP_USER_AGENT=PHONE).content.decode()
    assert "긴급</b> 발주로 표시했습니다" in detail


def test_vendor_gets_mail_when_urgency_changes(client, login, users):
    from django.utils import timezone

    from notify.models import Outbox

    po = own_open_po(users["sup2"])
    users["sup2"].email = "sup2@vendor.example"
    users["sup2"].save()
    login(users["buyer"])

    def mails():
        return Outbox.objects.filter(kind="po_urgency", to="sup2@vendor.example")

    _set(client, po, "urgent")
    m = mails().get()
    assert "'긴급' 발주로 지정" in m.subject and f"/orders/po/{po.doc_entry}/" in m.body

    # 보내기 전에 또 바꾸면 마지막 값만 남음
    _set(client, po, "high")
    assert [x.subject for x in mails()] == [f"[{m.subject.split(']')[0][1:]}] 발주 {po.doc_num} '우선' 발주로 지정 (납기 {po.doc_due_date:%m/%d})"]
    # 업체가 받은 적 없는 '보통'으로 되돌리면 아무것도 안 보냄
    r = _set(client, po, "normal")
    assert r.status_code == 200, r.content
    assert not PoUrgency.objects.filter(po=po).exists()
    assert not mails().exists()

    # 보낸 뒤에 바꾸면 새로 알림
    _set(client, po, "urgent")
    mails().update(sent_at=timezone.now())
    _set(client, po, "normal")
    assert mails().filter(sent_at__isnull=True).get().subject.endswith("보통으로 바뀜")


def test_no_urgency_mail_for_closed_po(client, login, users):
    from notify.models import Outbox

    po = PurchaseOrder.objects.exclude(status="open").first()
    users["sup2"].partners.add(po.partner)
    users["sup2"].email = "sup2@vendor.example"
    users["sup2"].save()
    login(users["buyer"])
    _set(client, po, "urgent")
    assert PoUrgency.objects.filter(po=po).exists()
    assert not Outbox.objects.filter(kind="po_urgency").exists()
