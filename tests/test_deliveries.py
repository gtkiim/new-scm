
import pytest
from django.urls import reverse
from django.utils import timezone

from deliveries import services
from deliveries.models import Delivery
from sap.models import PurchaseOrder, PurchaseOrderLine


def _open_line(partner_code):
    return (
        PurchaseOrderLine.objects.filter(
            po__partner_id=partner_code, po__status=PurchaseOrder.Status.OPEN, line_open=True, open_qty__gt=1
        )
        .select_related("po")
        .first()
    )


def _post(client, partner, picks, **extra):
    today = timezone.localdate()
    data = {"partner": partner, "ship_date": today.isoformat(), "arrival_date": today.isoformat(), "vehicle": "12가3456"}
    for line_id, qty in picks.items():
        data[f"qty_{line_id}"] = qty
    data.update(extra)
    return client.post(reverse("deliveries:create"), data)


@pytest.mark.django_db
def test_vendor_creates_delivery_and_remaining_shrinks(client, login, users):
    login(users["sup2"])
    line = _open_line("V1001")
    assert line is not None
    resp = client.get(reverse("deliveries:create"))
    assert resp.status_code == 200 and line.item_code in resp.content.decode()

    resp = _post(client, "V1001", {line.pk: "1"}, **{f"lot_{line.pk}": "L-01"})
    assert resp.status_code == 302
    d = Delivery.objects.get()
    assert d.number.startswith("D") and d.partner_id == "V1001" and d.status == Delivery.Status.SUBMITTED
    dl = d.lines.get()
    assert dl.quantity == 1 and dl.lot_no == "L-01" and dl.po_doc_num == line.po.doc_num

    rows = {r.pk: r for r in services.deliverable_lines("V1001")}
    if line.open_qty - 1 > 0:
        assert rows[line.pk].available == line.open_qty - 1

    # 남은 수량보다 많이 적으면 거절
    resp = _post(client, "V1001", {line.pk: str(line.open_qty)})
    assert resp.status_code == 200 and "납품 가능 수량" in resp.content.decode()
    assert Delivery.objects.count() == 1


@pytest.mark.django_db
def test_create_rejects_other_partner_lines_and_empty(client, login, users):
    login(users["sup2"])
    other = _open_line("V1002")
    resp = _post(client, "V1001", {other.pk: "1"})
    assert resp.status_code == 200 and Delivery.objects.count() == 0
    resp = _post(client, "V1001", {})
    assert "하나 이상" in resp.content.decode()
    resp = _post(client, "V1001", {_open_line("V1001").pk: "-3"})
    assert "0보다" in resp.content.decode()


@pytest.mark.django_db
def test_purchaser_cannot_create(client, login, users):
    login(users["buyer"])
    assert client.get(reverse("deliveries:create")).status_code == 403


@pytest.mark.django_db
def test_scoping_receive_cancel_print(client, login, users):
    login(users["sup2"])
    line = _open_line("V1001")
    _post(client, "V1001", {line.pk: "1"})
    d = Delivery.objects.get()

    # 다른 외주업체는 볼 수 없음
    login(users["sup1"])
    assert client.get(reverse("deliveries:detail", args=[d.pk])).status_code == 404
    assert d.number not in client.get(reverse("deliveries:list"), {"status": "all"}).content.decode()

    # 외주업체는 입고 확인 불가
    login(users["sup2"])
    assert client.post(reverse("deliveries:receive", args=[d.pk])).status_code == 403
    page = client.get(reverse("deliveries:print", args=[d.pk])).content.decode()
    assert "납 품 서" in page and "<svg" in page
    d.refresh_from_db()
    assert d.print_count == 1

    # 구매관리자가 목록에서 보고 입고 확인
    login(users["buyer"])
    assert d.number in client.get(reverse("deliveries:list")).content.decode()
    assert d.number in client.get(reverse("deliveries:list"), {"q": str(line.po.doc_num), "status": "all"}).content.decode()
    client.post(reverse("deliveries:receive", args=[d.pk]), {"note": "이상 없음"})
    d.refresh_from_db()
    assert d.status == Delivery.Status.RECEIVED and d.received_by == users["buyer"]
    # 입고 완료 후에는 취소 불가
    client.post(reverse("deliveries:cancel", args=[d.pk]), {"reason": "x"})
    d.refresh_from_db()
    assert d.status == Delivery.Status.RECEIVED


@pytest.mark.django_db
def test_cancel_returns_quantity(client, login, users):
    login(users["sup2"])
    line = _open_line("V1001")
    _post(client, "V1001", {line.pk: str(line.open_qty)})
    d = Delivery.objects.get()
    assert line.pk not in {r.pk for r in services.deliverable_lines("V1001")}
    client.post(reverse("deliveries:cancel", args=[d.pk]), {"reason": "수량 착오"})
    d.refresh_from_db()
    assert d.status == Delivery.Status.CANCELED and d.cancel_reason == "수량 착오"
    rows = {r.pk: r for r in services.deliverable_lines("V1001")}
    assert rows[line.pk].available == line.open_qty


def test_barcode_svg():
    svg = services.barcode_svg("D2612-0001")
    assert svg.startswith("<svg") and "rect" in svg


@pytest.mark.django_db
def test_dashboard_delivery_cards(client, login, users):
    login(users["sup2"])
    _post(client, "V1001", {_open_line("V1001").pk: "1"})
    login(users["buyer"])
    body = client.get(reverse("dashboard:home")).content.decode()
    assert "오늘 입고 예정 납품서" in body
