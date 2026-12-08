from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import DecimalField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from accounts.models import Role
from accounts.utils import log_activity
from sap.models import PurchaseOrder, PurchaseOrderLine

from .models import Delivery, DeliveryLine

ZERO = Decimal("0")


def scoped_deliveries(user):
    qs = Delivery.objects.select_related("partner", "created_by")
    if user.role == Role.PURCHASER:
        return qs
    if user.role == Role.VENDOR:
        return qs.filter(partner_id__in=user.partner_codes)
    return qs.none()


def with_pending(qs):
    """발주 줄마다 아직 입고되지 않은(납품 예정) 수량과 납품 가능 수량을 붙입니다.

    입고 완료된 수량은 SAP 입고 처리 후 발주 미납 잔량(open_qty)에 반영된다고 봅니다.
    """
    pending = (
        DeliveryLine.objects.filter(po_line=OuterRef("pk"), delivery__status=Delivery.Status.SUBMITTED)
        .values("po_line")
        .annotate(s=Sum("quantity"))
        .values("s")
    )
    dec = DecimalField(max_digits=19, decimal_places=4)
    return qs.annotate(pending_qty=Coalesce(Subquery(pending, output_field=dec), Value(ZERO, output_field=dec)))


def deliverable_lines(partner_code, q=""):
    qs = (
        PurchaseOrderLine.objects.select_related("po")
        .filter(po__partner_id=partner_code, po__status=PurchaseOrder.Status.OPEN, line_open=True, open_qty__gt=0)
        .order_by("ship_date", "po__doc_num", "line_num")
    )
    if q:
        qs = qs.filter(Q(item_code__icontains=q) | Q(description__icontains=q) | Q(po__doc_num__icontains=q))
    rows = []
    for line in with_pending(qs):
        line.available = line.open_qty - line.pending_qty
        if line.available > 0:
            rows.append(line)
    return rows


def parse_qty(raw):
    raw = (raw or "").replace(",", "").strip()
    if not raw:
        return None
    try:
        v = Decimal(raw)
    except InvalidOperation:
        raise ValidationError("수량은 숫자로 적어 주세요.")
    if v <= 0:
        raise ValidationError("수량은 0보다 커야 합니다.")
    return v


@transaction.atomic
def create_delivery(request, partner, header, picks):
    """picks: [(po_line_id, qty, lot_no)]. 잔량 초과는 발주 줄을 잠근 뒤 다시 검사합니다."""
    user = request.user
    if user.role != Role.VENDOR or partner.pk not in user.partner_codes:
        raise PermissionDenied
    if not picks:
        raise ValidationError("납품할 품목의 수량을 하나 이상 적어 주세요.")
    ids = [p[0] for p in picks]
    locked = {
        l.pk: l
        for l in PurchaseOrderLine.objects.select_for_update().select_related("po").filter(pk__in=ids)
    }
    pend = {l.pk: l.pending_qty for l in with_pending(PurchaseOrderLine.objects.filter(pk__in=ids))}
    errors = []
    for line_id, qty, _ in picks:
        line = locked.get(line_id)
        if (
            line is None
            or line.po.partner_id != partner.pk
            or line.po.status != PurchaseOrder.Status.OPEN
            or not line.line_open
        ):
            errors.append("납품할 수 없는 발주 줄이 있습니다. 화면을 새로 고쳐 주세요.")
            continue
        available = line.open_qty - pend.get(line_id, ZERO)
        if qty > available:
            errors.append(
                f"발주 {line.po.doc_num} {line.item_code}: 납품 가능 수량 {available.normalize():f}보다 많습니다."
            )
    if errors:
        raise ValidationError(errors)

    for attempt in range(5):
        try:
            with transaction.atomic():
                d = Delivery.objects.create(number=Delivery.next_number(), partner=partner, created_by=user, **header)
            break
        except IntegrityError:
            if attempt == 4:
                raise
    for n, (line_id, qty, lot) in enumerate(picks, start=1):
        line = locked[line_id]
        DeliveryLine.objects.create(
            delivery=d, line_no=n, po_line=line, po_doc_entry=line.po.doc_entry, po_doc_num=line.po.doc_num,
            po_line_num=line.line_num, item_code=line.item_code, description=line.description, unit=line.unit,
            quantity=qty, lot_no=lot,
        )
    log_activity(request, "delivery.create", d.number, lines=len(picks))
    return d


def can_cancel(user, d):
    return d.status == Delivery.Status.SUBMITTED and (
        user.role == Role.PURCHASER or (user.role == Role.VENDOR and d.partner_id in user.partner_codes)
    )


def can_receive(user, d):
    return d.status == Delivery.Status.SUBMITTED and user.role == Role.PURCHASER


@transaction.atomic
def receive(request, d, note=""):
    d = Delivery.objects.select_for_update().get(pk=d.pk)
    if not can_receive(request.user, d):
        raise PermissionDenied
    d.status, d.received_by, d.received_at, d.receive_note = Delivery.Status.RECEIVED, request.user, timezone.now(), note
    d.save()
    log_activity(request, "delivery.receive", d.number)
    return d


@transaction.atomic
def cancel(request, d, reason):
    d = Delivery.objects.select_for_update().get(pk=d.pk)
    if not can_cancel(request.user, d):
        raise PermissionDenied
    d.status, d.canceled_by, d.canceled_at, d.cancel_reason = Delivery.Status.CANCELED, request.user, timezone.now(), reason
    d.save()
    log_activity(request, "delivery.cancel", d.number, reason=reason)
    return d


def barcode_svg(text):
    """납품서 번호를 Code128 바코드 SVG로. 입고 때 스캐너로 바로 찾을 수 있게."""
    import barcode
    from barcode.writer import SVGWriter

    buf = BytesIO()
    barcode.Code128(text, writer=SVGWriter()).write(
        buf, options={"module_height": 12, "module_width": 0.3, "font_size": 0, "text_distance": 1, "quiet_zone": 2}
    )
    svg = buf.getvalue().decode()
    return svg[svg.index("<svg"):]
