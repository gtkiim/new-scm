
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from deliveries import services
from deliveries.models import Delivery
from sap.models import PurchaseOrder, PurchaseOrderLine


def _confirm(po):
    """외주업체가 수락한 것처럼 (납품은 확정된 발주만 가능)."""
    from accounts.models import Role, User
    from orders.models import PoConfirmation
    from orders.services import full_snapshot

    if not PoConfirmation.objects.filter(po=po, is_current=True, status="confirmed").exists():
        PoConfirmation.objects.filter(po=po, is_current=True).update(is_current=False)
        who = User.objects.filter(role=Role.VENDOR).first()
        PoConfirmation.objects.create(po=po, confirmed_by=who, snapshot=full_snapshot(po))


def _open_line(partner_code, confirm=True):
    line = (
        PurchaseOrderLine.objects.filter(
            po__partner_id=partner_code, po__status=PurchaseOrder.Status.OPEN, line_open=True, open_qty__gt=1
        )
        .select_related("po")
        .first()
    )
    if line is not None and confirm:
        _confirm(line.po)
    return line


def _post(client, partner, picks, **extra):
    today = timezone.localdate()
    data = {"partner": partner, "ship_date": today.isoformat(), "arrival_date": today.isoformat(), "vehicle": "12가3456",
            "ids": [str(k) for k in picks]}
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

    resp = _post(client, "V1001", {line.pk: "1"}, **{f"pkg_{line.pk}": "2"})
    assert resp.status_code == 302
    d = Delivery.objects.get()
    assert d.number.startswith("D") and d.partner_id == "V1001" and d.status == Delivery.Status.SUBMITTED
    dl = d.lines.get()
    assert dl.quantity == 1 and dl.package_qty == 2 and dl.price == line.price and dl.po_doc_num == line.po.doc_num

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
    assert "골라 주세요" in resp.content.decode()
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


# ── SAP 입고 → 자동 입고 완료 ──
from datetime import timedelta  # noqa: E402

from sap import mock_data  # noqa: E402
from sap.sources.mock import MockSource  # noqa: E402
from sap.sync import run_sync  # noqa: E402


def _sap_receive(path, delivery, qty=None, ref=True, day=None, line=None):
    data = mock_data.load(path)
    picks = [(l.po_doc_entry, l.po_line_num, float(qty if qty is not None else l.quantity))
             for l in delivery.lines.all() if line is None or l.pk == line.pk]
    num = mock_data.post_receipt(data, delivery.partner_id, picks, delivery.number if ref else "", today=day)
    mock_data.save(data, path)
    run = run_sync(source=MockSource(path))
    assert run.success, run.error
    return num, run


def _make(client, line, qty):
    _post(client, line.po.partner_id, {line.pk: str(qty)})
    return Delivery.objects.order_by("-pk").first()


@pytest.mark.django_db
def test_sap_receipt_marks_delivery_received(client, login, users, synced):
    login(users["sup2"])
    line = _open_line("V1001")
    d = _make(client, line, 2)
    num, run = _sap_receive(synced, d)
    d.refresh_from_db()
    assert d.status == Delivery.Status.RECEIVED and d.received_via_sap and str(num) in d.receive_note
    assert d.lines.get().received_qty == 2
    assert run.counts["자동 입고 완료된 납품서"] == 1
    # 발주 줄은 동기화 뒤에도 같은 줄 (납품서 연결이 끊기지 않음)
    assert d.lines.get().po_line_id == line.pk
    # 잔량: SAP 미납 잔량이 2 줄었고 납품 예정분은 없음
    line.refresh_from_db()
    rows = {r.pk: r for r in services.deliverable_lines("V1001")}
    if line.open_qty > 0:
        assert rows[line.pk].pending_qty == 0
    body = client.get(reverse("deliveries:detail", args=[d.pk])).content.decode()
    assert "자동으로 입고 완료" in body and str(num) in body


@pytest.mark.django_db
def test_partial_receipt_keeps_waiting(client, login, users, synced):
    login(users["sup2"])
    line = _open_line("V1001")
    qty = min(Decimal("3"), line.open_qty)
    d = _make(client, line, qty)
    _sap_receive(synced, d, qty=1)
    d.refresh_from_db()
    assert d.status == Delivery.Status.SUBMITTED and d.lines.get().received_qty == 1
    rows = {r.pk: r for r in services.deliverable_lines("V1001")}
    if line.pk in rows:
        assert rows[line.pk].pending_qty == qty - 1
    assert ">일부<" in client.get(reverse("deliveries:list")).content.decode()


@pytest.mark.django_db
def test_fifo_without_reference_and_old_receipts_ignored(client, login, users, synced):
    login(users["sup2"])
    line = _open_line("V1001")
    d1 = _make(client, line, 1)
    d2 = _make(client, line, 1)
    # 납품서보다 먼저 날짜의 입고는 맞추지 않음
    _sap_receive(synced, d1, ref=False, day=timezone.localdate() - timedelta(days=3))
    d1.refresh_from_db()
    assert d1.status == Delivery.Status.SUBMITTED
    # 참조번호 없는 오늘 입고 1개 → 먼저 만든 d1
    _sap_receive(synced, d1, ref=False)
    d1.refresh_from_db(); d2.refresh_from_db()
    assert d1.status == Delivery.Status.RECEIVED and d2.status == Delivery.Status.SUBMITTED
    # 참조번호가 있으면 그 납품서로
    login(users["sup2"])
    d3 = _make(client, line, 1)
    _sap_receive(synced, d3)
    d2.refresh_from_db(); d3.refresh_from_db()
    assert d3.status == Delivery.Status.RECEIVED and d2.status == Delivery.Status.SUBMITTED


@pytest.mark.django_db
def test_canceled_receipt_reopens_delivery(client, login, users, synced):
    login(users["sup2"])
    d = _make(client, _open_line("V1001"), 1)
    num, _ = _sap_receive(synced, d)
    d.refresh_from_db()
    assert d.status == Delivery.Status.RECEIVED
    data = mock_data.load(synced)
    mock_data.cancel_receipt(data, num)
    mock_data.save(data, synced)
    assert run_sync(source=MockSource(synced)).success
    d.refresh_from_db()
    assert d.status == Delivery.Status.SUBMITTED and d.lines.get().received_qty == 0 and not d.received_via_sap


@pytest.mark.django_db
def test_manual_receive_then_sap_receipt_absorbed(client, login, users, synced):
    login(users["sup2"])
    line = _open_line("V1001")
    d1 = _make(client, line, 1)
    d2 = _make(client, line, 1)
    login(users["buyer"])
    client.post(reverse("deliveries:receive", args=[d1.pk]), {"note": ""})
    # 직접 입고 확인한 수량은 SAP 입고 전까지 잔량에서 계속 빠져 있음
    rows = {r.pk: r for r in services.deliverable_lines("V1001")}
    if line.pk in rows:
        assert rows[line.pk].pending_qty == 2
    _sap_receive(synced, d1, ref=False)
    d1.refresh_from_db(); d2.refresh_from_db()
    assert d1.lines.get().received_qty == 1 and not d1.received_via_sap
    assert d2.status == Delivery.Status.SUBMITTED



@pytest.mark.django_db
def test_only_confirmed_orders_are_deliverable(client, login, users):
    login(users["sup2"])
    line = _open_line("V1001", confirm=False)
    from orders.models import PoConfirmation

    PoConfirmation.objects.filter(po=line.po).delete()
    assert line.pk not in {r.pk for r in services.deliverable_lines("V1001")}
    resp = _post(client, "V1001", {line.pk: "1"})
    assert resp.status_code == 200 and Delivery.objects.count() == 0
    _confirm(line.po)
    assert line.pk in {r.pk for r in services.deliverable_lines("V1001")}


@pytest.mark.django_db
def test_list_lines_bulk_print_and_cancel(client, login, users):
    login(users["sup2"])
    line = _open_line("V1001")
    _post(client, "V1001", {line.pk: "1"})
    _post(client, "V1001", {line.pk: "1"})
    d1, d2 = Delivery.objects.order_by("pk")
    body = client.get(reverse("deliveries:list")).content.decode()
    assert d1.number in body and d2.number in body and "업체코드" not in body
    l1, l2 = d1.lines.get(), d2.lines.get()
    resp = client.get(reverse("deliveries:print_many"), {"ids": [l1.pk, l2.pk]})
    assert resp.status_code == 200 and resp.content.decode().count("납 품 서") == 4  # 2건 x 공급자용·공급받는자용
    assert resp.content.decode().count("공급받는자 보관용") == 2
    client.post(reverse("deliveries:bulk"), {"op": "cancel", "reason": "중복", "ids": [l2.pk]})
    d2.refresh_from_db()
    assert d2.status == Delivery.Status.CANCELED
    # 다른 업체 줄은 처리 안 됨
    login(users["sup1"])
    client.post(reverse("deliveries:bulk"), {"op": "cancel", "reason": "x", "ids": [l1.pk]})
    d1.refresh_from_db()
    assert d1.status == Delivery.Status.SUBMITTED
    login(users["buyer"])
    client.post(reverse("deliveries:bulk"), {"op": "receive", "ids": [l1.pk]})
    d1.refresh_from_db()
    assert d1.status == Delivery.Status.RECEIVED
