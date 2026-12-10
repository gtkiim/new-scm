"""B1에서 구매오더를 취소하면 SCM에도 반영."""
import pytest
from django.urls import reverse

from deliveries import services as dsvc
from deliveries.models import Delivery
from notify.models import Outbox
from orders import services as osvc
from sap import mock_data
from sap.models import PurchaseOrder
from sap.sources.mock import MockSource
from sap.sync import run_sync

from .test_deliveries import _open_line, _post


def _cancel_in_b1(path, doc_num):
    data = mock_data.load(path)
    mock_data.cancel_po(data, doc_num)
    mock_data.save(data, path)
    run = run_sync(source=MockSource(path))
    assert run.success, run.error
    return run


@pytest.mark.django_db
def test_b1_cancel_reaches_scm(client, login, users, synced):
    vendor = users["sup2"]
    vendor.email = "v1001@example.com"
    vendor.save()
    login(vendor)
    line = _open_line("V1001")  # 수락(확정)까지 된 발주 줄
    po = line.po
    _post(client, "V1001", {line.pk: "1"})
    d = Delivery.objects.get()

    run = _cancel_in_b1(synced, po.doc_num)
    po.refresh_from_db()
    assert po.status == PurchaseOrder.Status.CANCELED
    assert "취소된 발주" in run.counts

    # 상태는 '확정'이 아니라 '취소', 더 수락할 수 없고 납품서도 만들 수 없음
    body = client.get(reverse("orders:po_list"), {"confirm": "canceled"}).content.decode()
    assert str(po.doc_num) in body and ">취소<" in body
    assert str(po.doc_num) not in client.get(reverse("orders:po_list"), {"confirm": "confirmed"}).content.decode()
    assert not osvc.can_confirm(vendor, po)
    assert all(l.po_id != po.doc_entry for l in dsvc.deliverable_lines("V1001"))

    # 상세 화면 경고, 입고 전 납품서 경고
    detail = client.get(reverse("orders:po_detail", args=[po.doc_entry])).content.decode()
    assert "SAP(B1)에서 취소된 발주" in detail and d.number in detail
    assert "취소된 발주가 들어 있습니다" in client.get(reverse("deliveries:detail", args=[d.pk])).content.decode()
    assert "발주취소" in client.get(reverse("deliveries:list")).content.decode()
    assert "취소된 발주" in client.get(reverse("m:po_detail", args=[po.doc_entry])).content.decode()

    # 업체에 취소 알림 메일 (납품서 번호 포함), 다시 동기화해도 한 번만
    mail = Outbox.objects.get(kind="po_cancel", ref=str(po.doc_entry))
    assert mail.to == "v1001@example.com" and d.number in mail.body and str(po.doc_num) in mail.subject
    run_sync(source=MockSource(synced))
    assert Outbox.objects.filter(kind="po_cancel").count() == 1
