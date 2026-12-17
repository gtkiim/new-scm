from datetime import timedelta
from io import BytesIO

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef, Q, Value
from django.db.models.functions import Coalesce
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from notify.services import pending_deliveries_for
from sap.models import PurchaseOrder, PurchaseOrderLine, WorkOrder

from . import services, urgency
from .forms import SORTS, CancelForm, DrawingForm, PoFilterForm
from .models import Drawing


def filtered_orders(request):
    user = request.user
    form = PoFilterForm(request.GET or None, user=user)
    qs = services.scoped_orders(user)
    today = timezone.localdate()
    if form.is_valid():
        d = form.cleaned_data
        if d.get("q"):
            q = d["q"].strip()
            cond = Q(Exists(PurchaseOrderLine.objects.filter(po=OuterRef("pk")).filter(
                Q(item_code__icontains=q) | Q(description__icontains=q))))
            if q.isdigit():
                cond |= Q(doc_num=int(q))
            qs = qs.filter(cond)
        if d.get("partner"):
            qs = qs.filter(partner=d["partner"])
        if d.get("urg"):
            qs = services.urgency_filter(qs, d["urg"])
        if d.get("confirm") == "closed":
            qs = qs.filter(status=PurchaseOrder.Status.CLOSED)
        elif d.get("confirm") == "canceled":
            qs = qs.filter(status=PurchaseOrder.Status.CANCELED)
        elif d.get("confirm"):
            qs = services.confirm_state_filter(qs, d["confirm"]).exclude(status=PurchaseOrder.Status.CANCELED)
        if d.get("date_from"):
            qs = qs.filter(doc_date__gte=d["date_from"])
        if d.get("date_to"):
            qs = qs.filter(doc_date__lte=d["date_to"])
        if d.get("due_from"):
            qs = qs.filter(doc_due_date__gte=d["due_from"])
        if d.get("due_to"):
            qs = qs.filter(doc_due_date__lte=d["due_to"])
        quick = d.get("f")
        if quick == "todo":
            qs = services.confirm_state_filter(qs, "todo")
        elif quick == "due_week":
            start, end = services.week_range(today)
            qs = qs.filter(status=PurchaseOrder.Status.OPEN, doc_due_date__range=(start, end))
        elif quick == "overdue":
            qs = qs.filter(
                status=PurchaseOrder.Status.OPEN,
                doc_due_date__lt=today,
                lines__open_qty__gt=0,
            ).distinct()
        elif quick == "new7":
            qs = qs.filter(doc_date__gte=today - timedelta(days=7))
        elif quick == "unconfirmed":
            qs = services.confirm_state_filter(qs, "unconfirmed")
        elif quick == "stale":
            qs = services.confirm_state_filter(qs, "todo").filter(
                doc_date__lte=today - timedelta(days=settings.UNCONFIRMED_ALERT_DAYS)
            )
        elif quick == "urgent":
            qs = services.urgency_filter(qs, "hot").filter(status=PurchaseOrder.Status.OPEN)
    qs = services.with_urgency(services.with_confirm_state(qs))
    # 긴급도 정렬: 긴급(1) → 우선(2) → 보통
    qs = qs.annotate(urg_rank=Coalesce("urgency_level", Value(9)))
    sort = (form.cleaned_data.get("o") if form.is_valid() else "") or ""
    field = SORTS.get(sort.lstrip("-"))
    if field:
        qs = qs.order_by(("-" if sort.startswith("-") else "") + field, "-doc_num")
    else:
        qs = qs.order_by("-doc_date", "-doc_num")
    return form, qs


def mark_urgency(po):
    """화면에 쓸 긴급도 키·이름을 붙임 (urgency_level 주석이 있어야 함)"""
    level = getattr(po, "urgency_level", None)
    po.urg_level, po.urg_key, po.urg_label = level, urgency.key(level), urgency.label(level)
    return po


def row_state(po):
    """발주조회 표의 상태 칸: (글자, 색)"""
    c = po.confirm_status
    if po.status == PurchaseOrder.Status.CANCELED:  # SAP에서 취소되면 수락 여부와 관계없이 취소
        return "취소", "bad"
    if c == "confirmed":
        return "확정", "ok"
    if c == "needs_reconfirm":
        return "변경", "bad"
    if c == "rejected":
        return "거부", "muted"
    if po.status == PurchaseOrder.Status.OPEN:
        return "신규", "warn"
    return "마감", "muted"


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def po_list(request):
    form, qs = filtered_orders(request)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    sort = params.get("o", "")
    params_nosort = params.copy()
    params_nosort.pop("o", None)
    start = (page.number - 1) * page.paginator.per_page
    for i, po in enumerate(page, start=start + 1):
        po.no = i
        po.state_label, po.state_tone = row_state(po)
        po.changed = po.confirm_status == "needs_reconfirm"
        po.done_at = po.confirmed_at if po.confirm_status in ("confirmed", "needs_reconfirm", "rejected") else None
        mark_urgency(po)
        po.selectable = request.user.is_vendor and po.status == PurchaseOrder.Status.OPEN and po.confirm_status != "confirmed"
    cols = [("urg", "긴급도"), ("doc_num", "발주번호"), ("partner", "업체명"), ("cur", "통화"), ("total", "발주금액"), ("buyer", "발주자"),
            ("date", "발주일"), ("due", "납기일"), ("state", "상태"), (None, "발주변경"), ("done", "처리일시")]
    headers = [
        {"label": label, "key": key,
         "dir": ("desc" if sort == key else "asc" if sort == "-" + key else "") if key else "",
         "url": ("?" + (params_nosort.urlencode() + "&" if params_nosort else "") + "o=" + ("-" + key if sort == key else key)) if key else ""}
        for key, label in cols
    ]
    ctx = {
        "form": form, "page": page, "querystring": params.urlencode(), "total": page.paginator.count,
        "new_count": services.confirm_state_filter(qs, "new").count(), "headers": headers,
        "can_bulk": request.user.is_vendor,
        "can_set_urgency": services.can_set_urgency(request.user), "urgency_levels": urgency.LEVELS,
    }
    if request.headers.get("HX-Request") and request.headers.get("HX-Target") == "po-results":
        return render(request, "orders/_po_table.html", ctx)
    return render(request, "orders/po_list.html", ctx)


STATUS_LABEL = dict(services.PoConfirmation.Status.choices)


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def po_export(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    _, qs = filtered_orders(request)
    wb = Workbook()
    ws = wb.active
    ws.title = "발주"
    head = ["발주번호", "거래처코드", "거래처", "발주일", "납기일", "발주 상태", "확인 여부", "줄", "품목코드", "품목명",
            "수량", "미납 잔량", "단가", "금액", "줄 납기일", "긴급도"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
    lines = PurchaseOrderLine.objects.filter(po__in=qs.values("pk")).order_by("po_id", "line_num")
    by_po = {}
    for ln in lines:
        by_po.setdefault(ln.po_id, []).append(ln)
    for po in qs[:5000]:
        state = STATUS_LABEL.get(po.confirm_status, "미확인") if po.confirm_status != "canceled" else "미확인"
        for ln in by_po.get(po.doc_entry, []) or [None]:
            ws.append([
                po.doc_num, po.partner_id, po.partner.card_name, po.doc_date, po.doc_due_date, po.get_status_display(), state,
                ln and ln.line_num + 1, ln and ln.item_code, ln and ln.description, ln and float(ln.quantity),
                ln and float(ln.open_qty), ln and float(ln.price), ln and float(ln.line_total), ln and ln.ship_date,
                urgency.label(po.urgency_level),
            ])
    for col, width in zip("ABCDEFGHIJKLMNOP", [10, 10, 22, 12, 12, 9, 12, 5, 12, 22, 10, 10, 10, 14, 12, 8]):
        ws.column_dimensions[col].width = width
    buf = BytesIO()
    wb.save(buf)
    services.log_activity(request, "po_export", "발주 목록 엑셀", rows=qs.count())
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="po_{timezone.localdate():%Y%m%d}.xlsx"'
    return resp


def _get_po(request, doc_entry):
    try:
        return services.scoped_orders(request.user).get(doc_entry=doc_entry)
    except PurchaseOrder.DoesNotExist:
        # 다른 회사 발주는 '없음'과 똑같이 응답
        raise Http404


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def po_detail(request, doc_entry):
    po = _get_po(request, doc_entry)
    po.urgency_level = services.urgency_of(po)
    mark_urgency(po)
    current = services.current_confirmation(po)
    diff = []
    if current and current.status == services.PoConfirmation.Status.NEEDS_RECONFIRM:
        diff = services.snapshot_diff(current.snapshot, services.full_snapshot(po))
    lines = list(po.lines.all())
    codes = {ln.item_code for ln in lines}
    latest = services.current_drawings(codes)
    for ln in lines:
        ln.drawing = latest.get(ln.item_code)
    drawings = Drawing.objects.filter(item_code__in=codes).select_related("uploaded_by").order_by("item_code", "-uploaded_at")
    if not request.user.is_purchaser:
        drawings = drawings.filter(is_active=True)
    for d in drawings:
        d.is_current = latest.get(d.item_code) == d
    return render(request, "orders/po_detail.html", {
        "po": po,
        "lines": lines,
        "drawings": drawings,
        "drawing_form": DrawingForm(po=po) if request.user.is_purchaser else None,
        "current": current,
        "history": po.confirmations.select_related("confirmed_by", "canceled_by").order_by("-confirmed_at"),
        "diff": diff,
        "can_confirm": services.can_confirm(request.user, po),
        "can_reject": services.can_reject(request.user, po),
        "can_cancel": services.can_cancel(request.user, po),
        "cancel_form": CancelForm(),
        "can_set_urgency": services.can_set_urgency(request.user), "urgency_levels": urgency.LEVELS,
        "pending_dns": pending_deliveries_for(po) if po.status == PurchaseOrder.Status.CANCELED else [],
    })


@require_POST
@role_required(Role.VENDOR)
def po_confirm(request, doc_entry):
    po = _get_po(request, doc_entry)
    if not services.can_confirm(request.user, po):
        raise PermissionDenied
    services.confirm(request, po)
    messages.success(request, f"발주 {po.doc_num}을(를) 수락했습니다.")
    return redirect("orders:po_detail", doc_entry=po.doc_entry)


@require_POST
@role_required(Role.VENDOR)
def po_bulk(request):
    """발주조회에서 고른 발주를 한꺼번에 수락하거나 거부."""
    action = request.POST.get("op")
    reason = request.POST.get("reason", "").strip()[:1000]
    ids = [int(x) for x in request.POST.getlist("ids") if x.isdigit()][:200]
    back = request.POST.get("next") or reverse("orders:po_list")
    if not back.startswith("/"):
        back = reverse("orders:po_list")
    if action not in ("accept", "reject") or not ids:
        messages.error(request, "발주를 하나 이상 골라 주세요.")
        return redirect(back)
    if action == "reject" and not reason:
        messages.error(request, "거부 사유를 적어 주세요.")
        return redirect(back)
    done, skipped = [], []
    for po in services.scoped_orders(request.user).filter(doc_entry__in=ids):
        ok = services.can_confirm(request.user, po) if action == "accept" else services.can_reject(request.user, po)
        if not ok:
            skipped.append(po.doc_num)
            continue
        if action == "accept":
            services.confirm(request, po)
        else:
            services.reject(request, po, reason)
        done.append(po.doc_num)
    word = "수락" if action == "accept" else "거부"
    if done:
        messages.success(request, f"발주 {len(done)}건을 {word}했습니다.")
    if skipped:
        messages.warning(request, f"{len(skipped)}건은 {word}할 수 없는 상태라 건너뛰었습니다: {', '.join(map(str, skipped[:10]))}")
    return redirect(back)


@require_POST
@role_required(Role.VENDOR)
def po_reject(request, doc_entry):
    po = _get_po(request, doc_entry)
    reason = request.POST.get("reason", "").strip()[:1000]
    if not services.can_reject(request.user, po):
        raise PermissionDenied
    if not reason:
        messages.error(request, "거부 사유를 적어 주세요.")
    else:
        services.reject(request, po, reason)
        messages.success(request, f"발주 {po.doc_num}을(를) 거부했습니다.")
    return redirect("orders:po_detail", doc_entry=po.doc_entry)


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def po_print(request, doc_entry):
    po = _get_po(request, doc_entry)
    lines = list(po.lines.order_by("line_num"))
    services.log_activity(request, "po_print", f"PO {po.doc_num}", doc_entry=po.doc_entry)
    return render(request, "orders/po_print.html", {
        "po": po, "lines": lines, "company": settings.MAIL_COMPANY_NAME,
        "subtotal": sum(l.line_total for l in lines), "printed_at": timezone.localtime(),
        "blank_rows": range(max(0, 12 - len(lines))),
    })


@require_POST
@role_required(Role.PURCHASER)
def po_urgency(request, doc_entry):
    """구매담당이 발주의 긴급도(긴급/우선/보통)를 바꿈. 외주업체는 보기만."""
    po = _get_po(request, doc_entry)
    key = request.POST.get("level", "")
    if key not in urgency.BY_KEY:
        return HttpResponse("긴급도를 다시 골라 주세요.", status=400)
    level = urgency.BY_KEY[key]
    services.set_urgency(request, po, level)
    po.urgency_level = level
    mark_urgency(po)
    if request.headers.get("HX-Request"):
        return render(request, "orders/_urgency_select.html", {
            "po": po, "urgency_levels": urgency.LEVELS, "saved": True})
    messages.success(request, f"발주 {po.doc_num}의 긴급도를 '{po.urg_label}'(으)로 바꿨습니다.")
    back = request.POST.get("next") or ""
    return redirect(back if back.startswith("/") and not back.startswith("//") else reverse("orders:po_detail", args=[po.doc_entry]))


@require_POST
@role_required(Role.PURCHASER)
def po_cancel(request, doc_entry):
    po = _get_po(request, doc_entry)
    form = CancelForm(request.POST)
    if not services.can_cancel(request.user, po):
        raise PermissionDenied
    if not form.is_valid():
        messages.error(request, "취소 사유를 입력해 주세요.")
    else:
        services.cancel(request, po, form.cleaned_data["reason"])
        messages.success(request, f"발주 {po.doc_num}의 확인을 취소했습니다.")
    return redirect("orders:po_detail", doc_entry=po.doc_entry)


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def wo_list(request):
    qs = WorkOrder.objects.select_related("partner")
    if request.user.is_vendor:
        qs = qs.filter(partner_id__in=request.user.partner_codes)
    today = timezone.localdate()
    f = request.GET.get("f", "")
    status = request.GET.get("status", "")
    q = request.GET.get("q", "").strip()
    if f == "active":
        qs = qs.filter(status__in=[WorkOrder.Status.PLANNED, WorkOrder.Status.RELEASED])
    elif f == "due_week":
        start, end = services.week_range(today)
        qs = qs.filter(status__in=[WorkOrder.Status.PLANNED, WorkOrder.Status.RELEASED], due_date__range=(start, end))
    elif f == "overdue":
        qs = qs.filter(status__in=[WorkOrder.Status.PLANNED, WorkOrder.Status.RELEASED], due_date__lt=today)
    if status:
        qs = qs.filter(status=status)
    if q:
        cond = Q(item_code__icontains=q) | Q(item_name__icontains=q)
        if q.isdigit():
            cond |= Q(doc_num=int(q))
        qs = qs.filter(cond)
    page = Paginator(qs.order_by("due_date", "doc_num"), 50).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "orders/wo_list.html", {
        "page": page, "f": f, "status": status, "q": q, "statuses": WorkOrder.Status.choices,
        "querystring": params.urlencode(), "today": today,
    })


@require_POST
@role_required(Role.PURCHASER)
def drawing_upload(request, doc_entry):
    po = _get_po(request, doc_entry)
    form = DrawingForm(request.POST, request.FILES, po=po)
    if form.is_valid():
        d = form.cleaned_data
        drawing, flagged = services.add_drawing(request, po, d["item_code"], d["revision"], d["file"], d["note"])
        msg = f"{drawing.item_code} 도면 Rev.{drawing.revision}을(를) 올렸습니다."
        if flagged:
            msg += f" 이미 확인된 발주 {flagged}건을 '재확인 필요'로 바꿨습니다."
        messages.success(request, msg)
    else:
        errors = " ".join(str(e) for errs in form.errors.values() for e in errs)
        messages.error(request, f"도면을 올리지 못했습니다. {errors}")
    return redirect(f"{reverse('orders:po_detail', args=[po.doc_entry])}#drawings")


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def drawing_download(request, pk):
    drawing = Drawing.objects.filter(pk=pk).first()
    if drawing is None or not services.can_view_item_drawings(request.user, drawing.item_code):
        raise Http404
    if not drawing.is_active and not request.user.is_purchaser:
        raise Http404
    services.log_activity(request, "drawing_download", f"{drawing.item_code} Rev.{drawing.revision}", drawing=drawing.pk)
    resp = FileResponse(drawing.file.open("rb"), as_attachment=True, filename=drawing.original_name)
    resp["X-Content-Type-Options"] = "nosniff"
    return resp


@require_POST
@role_required(Role.PURCHASER)
def drawing_deactivate(request, pk):
    drawing = Drawing.objects.filter(pk=pk, is_active=True).first()
    if drawing is None:
        raise Http404
    flagged = services.deactivate_drawing(request, drawing)
    msg = f"{drawing.item_code} 도면 Rev.{drawing.revision}을(를) 사용 중지했습니다."
    if flagged:
        msg += f" 확인된 발주 {flagged}건을 '재확인 필요'로 바꿨습니다."
    messages.success(request, msg)
    return redirect(request.POST.get("next") or "orders:po_list")
