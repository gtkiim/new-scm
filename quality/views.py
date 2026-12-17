from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from accounts.utils import log_activity
from notify import alerts
from orders.files import download
from sap.models import BusinessPartner

from . import services
from .forms import NcrForm, NoteForm, ProcessForm, ReasonForm, ReplyForm
from .models import Ncr, NcrFile

TABS = [("open", "진행 중"), ("waiting", "회신 대기"), ("overdue", "회신 기한 지남"), ("replied", "회신 받음"),
        ("returning", "반품 처리 중"), ("closed", "종결"), ("canceled", "취소"), ("all", "전체")]


def _get(request, pk):
    ncr = services.scoped_ncrs(request.user).filter(pk=pk).first()
    if ncr is None:
        raise Http404
    return ncr


def _save_files(ncr, files, user, kind):
    for f in files:
        NcrFile.objects.create(ncr=ncr, kind=kind, file=f, original_name=f.name[:255], size=f.size, uploaded_by=user)


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def ncr_list(request):
    user = request.user
    tab = request.GET.get("tab", "open")
    if tab not in dict(TABS) or (user.is_vendor and tab == "canceled"):
        tab = "open"
    q = request.GET.get("q", "").strip()
    partner = request.GET.get("partner", "")
    qs = services.filter_tab(services.scoped_ncrs(user), tab)
    if q:
        cond = Q(number__icontains=q) | Q(item_code__icontains=q) | Q(item_name__icontains=q) | Q(lot_no__icontains=q)
        if q.isdigit():
            cond |= Q(po_doc_num=int(q)) | Q(sap_return_num=int(q))
        qs = qs.filter(cond)
    if partner and user.sees_all_partners:
        qs = qs.filter(partner_id=partner)
    page = Paginator(qs.order_by("-created_at"), 30).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    partners = (BusinessPartner.objects.filter(ncrs__isnull=False).distinct().order_by("card_name")
                if user.sees_all_partners else [])
    tabs = [(k, label) for k, label in TABS if not (user.is_vendor and k == "canceled")]
    return render(request, "quality/ncr_list.html", {
        "page": page, "tab": tab, "tabs": tabs, "q": q, "partner": partner, "partners": partners,
        "counts": services.counts(user), "today": timezone.localdate(), "querystring": params.urlencode(),
    })


def _initial_from_delivery(request):
    """납품서 줄에서 'NCR 발행'을 누르면 업체·발주·품목·LOT을 채워 둠."""
    from deliveries.models import DeliveryLine

    line_id = request.GET.get("dline", "")
    if not line_id.isdigit():
        return {}, None
    line = DeliveryLine.objects.select_related("delivery").filter(pk=int(line_id)).first()
    if line is None:
        return {}, None
    return {
        "partner": line.delivery.partner_id, "po_num": line.po_doc_num, "item_code": line.item_code,
        "item_name": line.description, "unit": line.unit, "lot_no": line.lot_no, "defect_qty": line.quantity,
    }, line.delivery


@role_required(Role.PURCHASER)
def ncr_create(request):
    initial, delivery = _initial_from_delivery(request)
    if request.method == "POST" and request.POST.get("delivery", "").isdigit():
        from deliveries.models import Delivery

        delivery = Delivery.objects.filter(pk=int(request.POST["delivery"])).first()
    form = NcrForm(request.POST or None, request.FILES or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            ncr = form.save(commit=False)
            ncr.number = Ncr.next_number()
            ncr.created_by = request.user
            if delivery and delivery.partner_id == ncr.partner_id:
                ncr.delivery = delivery
            ncr.save()
            _save_files(ncr, form.cleaned_data["files"], request.user, NcrFile.Kind.DEFECT)
            log_activity(request, "ncr_create", ncr.number, partner=ncr.partner_id, disposition=ncr.disposition)
            alerts.ncr_issued(ncr)
        messages.success(request, f"NCR {ncr.number}을(를) 발행했습니다. {ncr.partner.card_name}에 메일로 알립니다.")
        return redirect("quality:ncr_detail", pk=ncr.pk)
    return render(request, "quality/ncr_form.html", {"form": form, "title": "NCR 발행", "delivery": delivery})


@role_required(Role.PURCHASER)
def ncr_edit(request, pk):
    ncr = _get(request, pk)
    services.ensure_open(ncr)
    form = NcrForm(request.POST or None, instance=ncr)
    if request.method == "POST" and form.is_valid():
        form.save()
        log_activity(request, "ncr_edit", ncr.number, changed=form.changed_data)
        messages.success(request, "NCR을 고쳤습니다.")
        return redirect("quality:ncr_detail", pk=ncr.pk)
    return render(request, "quality/ncr_form.html", {"form": form, "title": f"NCR 수정: {ncr.number}", "ncr": ncr,
                                                     "delivery": ncr.delivery})


def _detail_ctx(request, ncr, reply_form=None, process_form=None):
    user = request.user
    files = list(ncr.files.select_related("uploaded_by"))
    ctx = {
        "ncr": ncr, "today": timezone.localdate(),
        "defect_files": [f for f in files if f.kind == NcrFile.Kind.DEFECT],
        "reply_files": [f for f in files if f.kind == NcrFile.Kind.REPLY],
        "steps": ncr.steps(),
    }
    if user.is_purchaser and not ncr.is_locked:
        ctx["process_form"] = process_form or ProcessForm(instance=ncr, returns=services.return_candidates(ncr))
    if user.is_vendor and not ncr.is_locked:
        ctx["reply_form"] = reply_form or ReplyForm(instance=ncr)
    return ctx


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def ncr_detail(request, pk):
    ncr = _get(request, pk)
    if request.user.is_vendor and ncr.first_viewed_at is None:
        ncr.first_viewed_at = timezone.now()
        ncr.save(update_fields=["first_viewed_at"])
    return render(request, "quality/ncr_detail.html", _detail_ctx(request, ncr))


@require_POST
@role_required(Role.VENDOR)
def ncr_reply(request, pk):
    ncr = _get(request, pk)
    services.ensure_open(ncr)
    form = ReplyForm(request.POST, request.FILES, instance=ncr)
    if not form.is_valid():
        return render(request, "quality/ncr_detail.html", _detail_ctx(request, ncr, reply_form=form))
    with transaction.atomic():
        ncr = form.save(commit=False)
        ncr.status = Ncr.Status.REPLIED
        ncr.replied_by, ncr.replied_at = request.user, timezone.now()
        ncr.save()
        _save_files(ncr, form.cleaned_data["files"], request.user, NcrFile.Kind.REPLY)
        log_activity(request, "ncr_reply", ncr.number)
        alerts.ncr_replied(ncr)
    messages.success(request, "회신을 보냈습니다. 구매팀이 종결하기 전까지는 고칠 수 있습니다.")
    return redirect("quality:ncr_detail", pk=ncr.pk)


@require_POST
@role_required(Role.PURCHASER)
def ncr_process(request, pk):
    ncr = _get(request, pk)
    services.ensure_open(ncr)
    was_returned = ncr.returned_at
    old_disp = ncr.disposition
    form = ProcessForm(request.POST, instance=ncr, returns=services.return_candidates(ncr))
    if not form.is_valid():
        return render(request, "quality/ncr_detail.html", _detail_ctx(request, ncr, process_form=form))
    ncr = form.save(commit=False)
    if ncr.disposition != Ncr.Disposition.REPLACE:
        ncr.replace_due = None
    ncr.processed_by, ncr.processed_at = request.user, timezone.now()
    ncr.save()
    log_activity(request, "ncr_process", ncr.number, changed=form.changed_data, disposition=ncr.disposition,
                 sap_return=ncr.sap_return_num)
    if ncr.is_return and ncr.returned_at and not was_returned:
        alerts.ncr_returned(ncr)
    elif old_disp != ncr.disposition:
        alerts.ncr_disposition_changed(ncr)
    messages.success(request, "처리 내용을 저장했습니다." + (" 반품 처리를 모두 마쳤습니다. 종결할 수 있습니다." if ncr.is_return and ncr.return_done else ""))
    return redirect("quality:ncr_detail", pk=ncr.pk)


@require_POST
@role_required(Role.PURCHASER)
def ncr_remind(request, pk):
    ncr = _get(request, pk)
    services.ensure_open(ncr)
    if ncr.status != Ncr.Status.ISSUED:
        messages.info(request, "이미 회신을 받았습니다.")
    else:
        ncr.reminder_count += 1
        ncr.last_reminded_at = timezone.now()
        ncr.save(update_fields=["reminder_count", "last_reminded_at"])
        log_activity(request, "ncr_remind", ncr.number)
        alerts.ncr_reminded(ncr)
        messages.success(request, f"{ncr.partner.card_name}에 회신을 독촉했습니다.")
    return redirect("quality:ncr_detail", pk=ncr.pk)


@require_POST
@role_required(Role.PURCHASER)
def ncr_rework(request, pk):
    """회신이 부족하면 보완 요청 → 다시 회신 대기."""
    ncr = _get(request, pk)
    services.ensure_open(ncr)
    form = ReasonForm(request.POST)
    if ncr.status != Ncr.Status.REPLIED or not form.is_valid():
        messages.error(request, "보완할 내용을 적어 주세요.")
        return redirect("quality:ncr_detail", pk=ncr.pk)
    ncr.status = Ncr.Status.ISSUED
    ncr.rework_note = form.cleaned_data["note"]
    ncr.rework_count += 1
    ncr.save(update_fields=["status", "rework_note", "rework_count", "updated_at"])
    log_activity(request, "ncr_rework", ncr.number, note=ncr.rework_note)
    alerts.ncr_rework(ncr)
    messages.success(request, "보완을 요청했습니다. 업체가 회신을 고쳐 다시 보냅니다.")
    return redirect("quality:ncr_detail", pk=ncr.pk)


@require_POST
@role_required(Role.PURCHASER)
def ncr_close(request, pk):
    ncr = _get(request, pk)
    services.ensure_open(ncr)
    form = NoteForm(request.POST)
    form.is_valid()
    ncr.status = Ncr.Status.CLOSED
    ncr.closed_by, ncr.closed_at = request.user, timezone.now()
    ncr.close_note = form.cleaned_data.get("note", "")
    ncr.save()
    log_activity(request, "ncr_close", ncr.number, note=ncr.close_note)
    alerts.ncr_closed(ncr)
    messages.success(request, f"NCR {ncr.number}을(를) 종결했습니다. 이제 고칠 수 없습니다.")
    return redirect("quality:ncr_detail", pk=ncr.pk)


@require_POST
@role_required(Role.PURCHASER)
def ncr_cancel(request, pk):
    ncr = _get(request, pk)
    services.ensure_open(ncr)
    form = ReasonForm(request.POST)
    if not form.is_valid():
        messages.error(request, "취소 사유를 적어 주세요.")
        return redirect("quality:ncr_detail", pk=ncr.pk)
    ncr.status = Ncr.Status.CANCELED
    ncr.canceled_by, ncr.canceled_at = request.user, timezone.now()
    ncr.cancel_reason = form.cleaned_data["note"]
    ncr.save()
    log_activity(request, "ncr_cancel", ncr.number, reason=ncr.cancel_reason)
    messages.success(request, f"NCR {ncr.number}을(를) 취소했습니다.")
    return redirect("quality:ncr_detail", pk=ncr.pk)


@require_POST
@role_required(Role.PURCHASER)
def ncr_add_files(request, pk):
    ncr = _get(request, pk)
    services.ensure_open(ncr)
    from orders.files import MultipleFileField

    try:
        files = MultipleFileField(required=True).clean(request.FILES.getlist("files"))
    except Exception as e:  # ValidationError
        messages.error(request, " ".join(getattr(e, "messages", [str(e)])))
    else:
        _save_files(ncr, files, request.user, NcrFile.Kind.DEFECT)
        log_activity(request, "ncr_add_files", ncr.number, files=[f.name for f in files])
        messages.success(request, f"자료 {len(files)}개를 추가했습니다.")
    return redirect("quality:ncr_detail", pk=ncr.pk)


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def ncr_file(request, pk, inline=False):
    f = get_object_or_404(NcrFile, pk=pk)
    _get(request, f.ncr_id)  # 권한 확인
    if inline and f.is_image:
        from django.http import FileResponse

        resp = FileResponse(f.file.open("rb"))
        resp["X-Content-Type-Options"] = "nosniff"
        return resp
    log_activity(request, "ncr_file_download", f.ncr.number, file=f.original_name)
    return download(f.file, f.original_name)
