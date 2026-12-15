from datetime import timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import DecimalField, Exists, F, Min, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from accounts.models import Role
from accounts.utils import log_activity
from sap.models import GoodsReceiptLine, PurchaseOrder, PurchaseOrderLine

from .models import Delivery, DeliveryLine, ReceiptMatch

ZERO = Decimal("0")


def scoped_deliveries(user):
    qs = Delivery.objects.select_related("partner", "created_by")
    if user.role == Role.PURCHASER:
        return qs
    if user.role == Role.VENDOR:
        return qs.filter(partner_id__in=user.partner_codes)
    return qs.none()


def with_pending(qs):
    """발주 줄마다 납품서로 나갔지만 아직 SAP 입고가 안 된 수량(pending_qty)을 붙입니다.

    - 납품 예정 납품서: (납품 수량 - SAP 입고 수량)
    - 직접 입고 확인한 납품서: SAP 입고가 들어올 때까지 일정 기간(DELIVERY_MANUAL_RECEIVE_HOLD_DAYS) 같은 방식으로 뺌
    - SAP 입고된 수량은 발주 미납 잔량(open_qty)에 이미 반영되어 있음
    """
    cutoff = timezone.now() - timedelta(days=settings.DELIVERY_MANUAL_RECEIVE_HOLD_DAYS)
    pending = (
        DeliveryLine.objects.filter(po_doc_entry=OuterRef("po_id"), po_line_num=OuterRef("line_num"))
        .filter(
            Q(delivery__status=Delivery.Status.SUBMITTED)
            | Q(delivery__status=Delivery.Status.RECEIVED, delivery__received_at__gte=cutoff)
        )
        .values("po_doc_entry")
        .annotate(s=Sum(F("quantity") - F("received_qty")))
        .values("s")
    )
    dec = DecimalField(max_digits=19, decimal_places=4)
    return qs.annotate(pending_qty=Coalesce(Subquery(pending, output_field=dec), Value(ZERO, output_field=dec)))


def confirmed_q(prefix=""):
    """외주업체가 수락해서 '확정'된 발주만 납품할 수 있음 (변경·거부·신규는 안 됨)."""
    from orders.models import PoConfirmation

    ok = PoConfirmation.objects.filter(
        po=OuterRef(prefix + "pk"), is_current=True, status=PoConfirmation.Status.CONFIRMED
    )
    return Exists(ok)


def deliverable_lines(partner_code, q="", item=""):
    qs = (
        PurchaseOrderLine.objects.select_related("po")
        .filter(po__partner_id=partner_code, po__status=PurchaseOrder.Status.OPEN, line_open=True, open_qty__gt=0)
        .filter(confirmed_q("po__"))
        .order_by("ship_date", "po__doc_num", "line_num")
    )
    q, item = (q or "").strip(), (item or "").strip()
    if q:
        qs = qs.filter(po__doc_num__icontains=q)
    if item:
        qs = qs.filter(Q(item_code__icontains=item) | Q(description__icontains=item))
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
    """picks: [(po_line_id, qty, lot_no, 포장수량)]. 잔량 초과는 발주 줄을 잠근 뒤 다시 검사합니다."""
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
    confirmed = set(
        PurchaseOrderLine.objects.filter(pk__in=ids).filter(confirmed_q("po__")).values_list("pk", flat=True)
    )
    errors = []
    for line_id, qty, *_ in picks:
        line = locked.get(line_id)
        if (
            line is None
            or line.po.partner_id != partner.pk
            or line.po.status != PurchaseOrder.Status.OPEN
            or not line.line_open
        ):
            errors.append("납품할 수 없는 발주 줄이 있습니다. 화면을 새로 고쳐 주세요.")
            continue
        if line_id not in confirmed:
            errors.append(f"발주 {line.po.doc_num}은(는) 확정(수락)된 발주가 아니라 납품할 수 없습니다.")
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
    for n, (line_id, qty, lot, *rest) in enumerate(picks, start=1):
        pkg = rest[0] if rest else None
        line = locked[line_id]
        DeliveryLine.objects.create(
            delivery=d, line_no=n, po_line=line, po_doc_entry=line.po.doc_entry, po_doc_num=line.po.doc_num,
            po_line_num=line.line_num, item_code=line.item_code, description=line.description, unit=line.unit,
            quantity=qty, lot_no=lot, package_qty=pkg, price=line.price,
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
    d.received_via_sap = False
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


def _undo_canceled_receipts():
    """SAP에서 취소된 입고에 맞춰 두었던 수량을 되돌림. SAP로 자동 완료됐던 납품서는 다시 납품 예정으로."""
    stale = ReceiptMatch.objects.filter(receipt_line__receipt__canceled=True).select_related("delivery_line__delivery")
    reopened = set()
    for m in stale:
        line = m.delivery_line
        DeliveryLine.objects.filter(pk=line.pk).update(received_qty=F("received_qty") - m.quantity)
        d = line.delivery
        if d.status == Delivery.Status.RECEIVED and d.received_via_sap and d.pk not in reopened:
            Delivery.objects.filter(pk=d.pk).update(
                status=Delivery.Status.SUBMITTED, received_at=None, received_via_sap=False, receive_note=""
            )
            log_activity(None, "delivery.sap_receive_undone", d.number)
            reopened.add(d.pk)
        m.delete()
    return len(reopened)


@transaction.atomic
def match_receipts():
    """SAP 입고 줄의 수량을 같은 발주 줄의 납품서에 나눠 넣고, 다 들어온 납품서는 '입고 완료'로 바꿉니다.

    순서: 입고의 거래처 참조번호(NumAtCard)에 납품서 번호가 적혀 있으면 그 납품서부터,
    그다음은 먼저 만든 납품서부터. 입고일보다 나중에 만든 납품서에는 넣지 않습니다.
    돌려주는 값: 이번에 자동으로 입고 완료된 납품서 수.
    """
    _undo_canceled_receipts()
    waiting = DeliveryLine.objects.exclude(delivery__status=Delivery.Status.CANCELED).filter(
        received_qty__lt=F("quantity")
    )
    first = waiting.aggregate(m=Min("delivery__created_at"))["m"]
    if first is None:
        return 0
    po_entries = set(waiting.values_list("po_doc_entry", flat=True))
    dec = DecimalField(max_digits=19, decimal_places=4)
    rlines = (
        GoodsReceiptLine.objects.select_related("receipt")
        .filter(
            receipt__canceled=False,
            base_entry__in=po_entries,
            receipt__doc_date__gte=timezone.localtime(first).date(),
        )
        .annotate(used=Coalesce(Sum("matches__quantity"), Value(ZERO, output_field=dec)))
        .filter(used__lt=F("quantity"))
        .order_by("receipt__doc_date", "receipt__doc_entry", "line_num")
    )
    touched = {}
    for rl in rlines:
        left = rl.quantity - rl.used
        ref = rl.receipt.num_at_card.upper()
        cands = list(
            waiting.select_related("delivery")
            .filter(po_doc_entry=rl.base_entry, po_line_num=rl.base_line)
            .filter(received_qty__lt=F("quantity"))
        )
        cands = [c for c in cands if timezone.localtime(c.delivery.created_at).date() <= rl.receipt.doc_date]
        cands.sort(key=lambda c: (c.delivery.number.upper() not in ref if ref else True, c.delivery.created_at, c.pk))
        for c in cands:
            if left <= 0:
                break
            take = min(left, c.quantity - c.received_qty)
            ReceiptMatch.objects.create(delivery_line=c, receipt_line=rl, quantity=take)
            DeliveryLine.objects.filter(pk=c.pk).update(received_qty=F("received_qty") + take)
            left -= take
            touched.setdefault(c.delivery_id, set()).add(rl.receipt.doc_num)

    done = 0
    for d in Delivery.objects.filter(pk__in=touched, status=Delivery.Status.SUBMITTED):
        if all(l.received_qty >= l.quantity for l in d.lines.all()):
            nums = sorted(
                set(
                    ReceiptMatch.objects.filter(delivery_line__delivery=d).values_list(
                        "receipt_line__receipt__doc_num", flat=True
                    )
                )
            )
            d.status, d.received_at, d.received_by, d.received_via_sap = (
                Delivery.Status.RECEIVED, timezone.now(), None, True
            )
            d.receive_note = "구매입고 " + ", ".join(str(n) for n in nums)
            d.save()
            log_activity(None, "delivery.sap_receive", d.number, receipts=nums)
            done += 1
    return done


def receipts_for(d):
    """납품서에 들어온 SAP 입고 번호와 수량 (화면 표시용)."""
    return (
        ReceiptMatch.objects.filter(delivery_line__delivery=d)
        .values("receipt_line__receipt__doc_num", "receipt_line__receipt__doc_date")
        .annotate(qty=Sum("quantity"))
        .order_by("receipt_line__receipt__doc_date")
    )


def barcode_svg(text, module_height=12):
    """Code128 바코드 SVG. 납품서 번호(SCM 스캔용), 줄마다 발주번호·품목코드(B1 구매입고용)."""
    import barcode
    from barcode.writer import SVGWriter

    buf = BytesIO()
    barcode.Code128(text, writer=SVGWriter()).write(
        buf, options={"module_height": module_height, "module_width": 0.3, "font_size": 0, "text_distance": 1, "quiet_zone": 2}
    )
    svg = buf.getvalue().decode()
    return svg[svg.index("<svg"):]


def canceled_po_nums(d):
    """이 납품서에 들어간 발주 중 SAP에서 취소된 발주번호들 (입고 전 납품서에서 경고용)."""
    from sap.models import PurchaseOrder

    entries = {l.po_doc_entry for l in d.lines.all()}
    return list(
        PurchaseOrder.objects.filter(doc_entry__in=entries, status=PurchaseOrder.Status.CANCELED)
        .order_by("doc_num").values_list("doc_num", flat=True)
    )


# ── 반품확인 (구매담당): SAP B1 구매 반품(ORPD/RPD1) 복사본을 읽기만 함 ──

RECEIPT_OBJECT_TYPE = 20  # RPD1.BaseType: 20 = 입고(OPDN)
PO_OBJECT_TYPE = 22  # RPD1.BaseType: 22 = 발주(OPOR)


def return_lines(date_from=None, date_to=None, partner="", q="", item="", canceled=""):
    """반품 줄 목록. canceled: ""(취소 문서 빼고), "all"(모두), "Y"(취소 문서만)."""
    from sap.models import GoodsReceipt, GoodsReturnLine

    qs = GoodsReturnLine.objects.select_related("ret")
    if canceled == "Y":
        qs = qs.filter(ret__canceled=True)
    elif canceled != "all":
        qs = qs.filter(ret__canceled=False)
    if date_from:
        qs = qs.filter(ret__doc_date__gte=date_from)
    if date_to:
        qs = qs.filter(ret__doc_date__lte=date_to)
    if partner:
        qs = qs.filter(ret__partner_code=partner)
    if item:
        qs = qs.filter(Q(item_code__icontains=item) | Q(description__icontains=item))
    if q:
        cond = (Q(ret__num_at_card__icontains=q) | Q(ret__comments__icontains=q)
                | Q(ret__buyer_name__icontains=q) | Q(ret__created_by_name__icontains=q))
        if q.isdigit():
            n = int(q)
            cond |= Q(ret__doc_num=n)
            rec = list(GoodsReceipt.objects.filter(doc_num=n).values_list("doc_entry", flat=True))
            cond |= Q(base_type=RECEIPT_OBJECT_TYPE, base_entry__in=rec)
            po = list(PurchaseOrder.objects.filter(doc_num=n).values_list("doc_entry", flat=True))
            cond |= Q(base_type=PO_OBJECT_TYPE, base_entry__in=po)
            rec_from_po = GoodsReceiptLine.objects.filter(base_entry__in=po).values_list("receipt_id", flat=True)
            cond |= Q(base_type=RECEIPT_OBJECT_TYPE, base_entry__in=rec_from_po)
        qs = qs.filter(cond)
    return qs.order_by("-ret__doc_date", "-ret__doc_entry", "line_num")


def attach_return_refs(lines):
    """화면에 보일 반품 줄에 거래처명, 원본 입고번호, 발주번호, 납품서 번호를 붙입니다."""
    from sap.models import BusinessPartner, GoodsReceipt, Item

    lines = list(lines)
    rec_keys = {(l.base_entry, l.base_line) for l in lines if l.base_type == RECEIPT_OBJECT_TYPE and l.base_entry}
    receipts = {r.doc_entry: r for r in GoodsReceipt.objects.filter(doc_entry__in={k[0] for k in rec_keys})}
    rlines = {
        (rl.receipt_id, rl.line_num): rl
        for rl in GoodsReceiptLine.objects.filter(receipt_id__in=receipts).prefetch_related("matches__delivery_line__delivery")
    }
    po_entries = {rl.base_entry for rl in rlines.values() if rl.base_entry}
    po_entries |= {l.base_entry for l in lines if l.base_type == PO_OBJECT_TYPE and l.base_entry}
    pos = dict(PurchaseOrder.objects.filter(doc_entry__in=po_entries).values_list("doc_entry", "doc_num"))
    names = dict(BusinessPartner.objects.filter(card_code__in={l.ret.partner_code for l in lines})
                 .values_list("card_code", "card_name"))
    items = dict(Item.objects.filter(item_code__in={l.item_code for l in lines if not l.description})
                 .values_list("item_code", "item_name"))
    for l in lines:
        l.partner_name = l.ret.partner_name or names.get(l.ret.partner_code, l.ret.partner_code)
        l.item_name = l.description or items.get(l.item_code, "")
        l.receipt = l.po_entry = l.po_num = None
        l.deliveries = []
        if l.base_type == RECEIPT_OBJECT_TYPE:
            l.receipt = receipts.get(l.base_entry)
            rl = rlines.get((l.base_entry, l.base_line))
            if rl is not None:
                l.po_entry = rl.base_entry
                l.deliveries = sorted({m.delivery_line.delivery for m in rl.matches.all()}, key=lambda d: d.number)
        elif l.base_type == PO_OBJECT_TYPE:
            l.po_entry = l.base_entry
        l.po_num = pos.get(l.po_entry)
    return lines
