from datetime import timedelta
from io import BytesIO

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from sap.models import PurchaseOrder, PurchaseOrderLine, WorkOrder

from . import services
from .forms import CancelForm, DrawingForm, PoFilterForm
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
        if d.get("status"):
            qs = qs.filter(status=d["status"])
        if d.get("confirm"):
            qs = services.confirm_state_filter(qs, d["confirm"])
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
        elif quick == "stale":
            qs = services.confirm_state_filter(qs, "todo").filter(
                doc_date__lte=today - timedelta(days=settings.UNCONFIRMED_ALERT_DAYS)
            )
    return form, services.with_confirm_state(qs).order_by("-doc_date", "-doc_num")


@role_required(Role.PURCHASER, Role.VENDOR)
def po_list(request):
    form, qs = filtered_orders(request)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    ctx = {"form": form, "page": page, "querystring": params.urlencode(), "total": page.paginator.count}
    if request.headers.get("HX-Request") and request.headers.get("HX-Target") == "po-results":
        return render(request, "orders/_po_table.html", ctx)
    return render(request, "orders/po_list.html", ctx)


STATUS_LABEL = dict(services.PoConfirmation.Status.choices)


@role_required(Role.PURCHASER, Role.VENDOR)
def po_export(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    _, qs = filtered_orders(request)
    wb = Workbook()
    ws = wb.active
    ws.title = "발주"
    head = ["발주번호", "거래처코드", "거래처", "발주일", "납기일", "SAP 상태", "확인 여부", "줄", "품목코드", "품목명",
            "수량", "미납 잔량", "단가", "금액", "줄 납기일"]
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
            ])
    for col, width in zip("ABCDEFGHIJKLMNO", [10, 10, 22, 12, 12, 9, 12, 5, 12, 22, 10, 10, 10, 14, 12]):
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


@role_required(Role.PURCHASER, Role.VENDOR)
def po_detail(request, doc_entry):
    po = _get_po(request, doc_entry)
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
        "can_cancel": services.can_cancel(request.user, po),
        "cancel_form": CancelForm(),
    })


@require_POST
@role_required(Role.VENDOR)
def po_confirm(request, doc_entry):
    po = _get_po(request, doc_entry)
    if not services.can_confirm(request.user, po):
        raise PermissionDenied
    services.confirm(request, po)
    messages.success(request, f"발주 {po.doc_num}을(를) 확인했습니다.")
    return redirect("orders:po_detail", doc_entry=po.doc_entry)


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


@role_required(Role.PURCHASER, Role.VENDOR)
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


@role_required(Role.PURCHASER, Role.VENDOR)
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
