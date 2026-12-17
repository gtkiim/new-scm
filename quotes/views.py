from django.contrib import messages
from django.core.exceptions import PermissionDenied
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
from orders.files import download

from . import services
from .forms import AddFilesForm, CompleteForm, LineFormSet, ReplyForm, RfqForm, SelectForm
from .models import Rfq, RfqFile, RfqLine, RfqReplyFile, RfqReplyPrice, RfqVendor


def _get_rfq(request, pk):
    rfq = services.scoped_rfqs(request.user).filter(pk=pk).first()
    if rfq is None:
        raise Http404
    return rfq


def _save_files(model, files, user, **fk):
    for f in files:
        model.objects.create(file=f, original_name=f.name[:255], size=f.size, uploaded_by=user, **fk)


def _save_lines(rfq, formset):
    rfq.lines.all().delete()
    n = 0
    for form in formset.forms:
        d = form.cleaned_data
        if not d.get("_filled"):
            continue
        n += 1
        RfqLine.objects.create(
            rfq=rfq, line_no=n, item_code=(d.get("item_code") or "").strip(), item_name=d["item_name"],
            spec=d.get("spec") or "", quantity=d["quantity"], unit=d.get("unit") or "",
        )


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def rfq_list(request):
    user = request.user
    qs = services.with_counts(services.scoped_rfqs(user))
    status = request.GET.get("status", "open")
    f = request.GET.get("f", "")
    q = request.GET.get("q", "").strip()
    codes = user.partner_codes if user.is_vendor else None
    if status in (Rfq.Status.OPEN, Rfq.Status.COMPLETED):
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(title__icontains=q) | Q(lines__item_name__icontains=q)).distinct()
    if f == "overdue":
        qs = services.overdue_filter(qs, codes)
    elif f == "waiting":
        qs = qs.filter(status=Rfq.Status.OPEN).filter(services.waiting_vendor_exists(codes))
    elif f == "reminded" and user.is_vendor:
        qs = qs.filter(status=Rfq.Status.OPEN, vendors__partner_id__in=codes, vendors__status="waiting",
                       vendors__reminder_count__gt=0).distinct()
    page = Paginator(qs.order_by("-created_at"), 30).get_page(request.GET.get("page"))
    if user.is_vendor:
        mine = {}
        for v in RfqVendor.objects.filter(rfq__in=[r.pk for r in page], partner_id__in=codes):
            mine.setdefault(v.rfq_id, v)
        for r in page:
            r.mine = mine.get(r.pk)
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "quotes/rfq_list.html", {
        "page": page, "status": status, "f": f, "q": q, "today": timezone.localdate(),
        "querystring": params.urlencode(),
    })


@role_required(Role.PURCHASER)
def rfq_create(request):
    form = RfqForm(request.POST or None, request.FILES or None)
    formset = LineFormSet(request.POST or None, prefix="lines", initial=[{}] * 5)
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            rfq = form.save(commit=False)
            rfq.number = Rfq.next_number()
            rfq.created_by = request.user
            rfq.save()
            _save_lines(rfq, formset)
            for p in form.cleaned_data["vendors"]:
                RfqVendor.objects.create(rfq=rfq, partner=p)
            _save_files(RfqFile, form.cleaned_data["files"], request.user, rfq=rfq)
            log_activity(request, "rfq_create", rfq.number, vendors=[p.pk for p in form.cleaned_data["vendors"]],
                         files=len(form.cleaned_data["files"]))
        messages.success(request, f"견적문의 {rfq.number}을(를) 등록했습니다.")
        return redirect("quotes:rfq_detail", pk=rfq.pk)
    return render(request, "quotes/rfq_form.html", {"form": form, "formset": formset, "title": "견적문의 등록"})


@role_required(Role.PURCHASER)
def rfq_edit(request, pk):
    rfq = _get_rfq(request, pk)
    services.ensure_open(rfq)
    locked = set(rfq.vendors.exclude(status=RfqVendor.Status.WAITING).values_list("partner_id", flat=True))
    initial_lines = [
        {"item_code": ln.item_code, "item_name": ln.item_name, "spec": ln.spec, "quantity": ln.quantity, "unit": ln.unit}
        for ln in rfq.lines.all()
    ] + [{}] * 2
    form = RfqForm(request.POST or None, instance=rfq, editing=True, locked_vendors=locked,
                   initial={"vendors": list(rfq.vendors.values_list("partner_id", flat=True))})
    formset = LineFormSet(request.POST or None, prefix="lines", initial=initial_lines)
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            form.save()
            _save_lines(rfq, formset)
            wanted = {p.pk for p in form.cleaned_data["vendors"]}
            current = set(rfq.vendors.values_list("partner_id", flat=True))
            for code in wanted - current:
                RfqVendor.objects.create(rfq=rfq, partner_id=code)
            rfq.vendors.filter(partner_id__in=current - wanted, status=RfqVendor.Status.WAITING).delete()
            log_activity(request, "rfq_edit", rfq.number, added=sorted(wanted - current), removed=sorted(current - wanted))
        messages.success(request, "견적문의를 고쳤습니다.")
        return redirect("quotes:rfq_detail", pk=rfq.pk)
    return render(request, "quotes/rfq_form.html", {
        "form": form, "formset": formset, "title": f"견적문의 수정: {rfq.number}", "rfq": rfq,
    })


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def rfq_detail(request, pk):
    rfq = _get_rfq(request, pk)
    user = request.user
    ctx = {"rfq": rfq, "lines": rfq.lines.all(), "files": rfq.files.all(), "today": timezone.localdate()}
    if user.sees_all_partners:
        ctx["vendors"] = rfq.vendors.select_related("partner", "replied_by", "selected_by").prefetch_related("files", "line_prices")
        ctx["compare"] = services.compare(rfq)
    if user.is_purchaser:
        ctx["select_form"] = SelectForm()
        if not rfq.is_locked:
            ctx["add_files_form"] = AddFilesForm()
            ctx["complete_form"] = CompleteForm()
    elif user.is_vendor:
        rows = services.my_vendor_rows(user, rfq)
        for v in rows:
            if v.first_viewed_at is None:
                v.first_viewed_at = timezone.now()
                v.save(update_fields=["first_viewed_at"])
            if not rfq.is_locked:
                v.form = ReplyForm(instance=v, prefix=f"v{v.pk}", lines=ctx["lines"], initial={
                    "decision": v.status if v.status != RfqVendor.Status.WAITING else RfqVendor.Status.REPLIED})
        ctx["my_rows"] = rows
    return render(request, "quotes/rfq_detail.html", ctx)


@require_POST
@role_required(Role.PURCHASER)
def rfq_add_files(request, pk):
    rfq = _get_rfq(request, pk)
    services.ensure_open(rfq)
    form = AddFilesForm(request.POST, request.FILES)
    if form.is_valid():
        _save_files(RfqFile, form.cleaned_data["files"], request.user, rfq=rfq)
        log_activity(request, "rfq_add_files", rfq.number, files=[f.name for f in form.cleaned_data["files"]])
        messages.success(request, f"도면 {len(form.cleaned_data['files'])}장을 추가했습니다.")
    else:
        messages.error(request, " ".join(str(e) for errs in form.errors.values() for e in errs))
    return redirect("quotes:rfq_detail", pk=rfq.pk)


@require_POST
@role_required(Role.PURCHASER)
def rfq_file_delete(request, pk):
    f = get_object_or_404(RfqFile, pk=pk)
    rfq = f.rfq
    services.ensure_open(rfq)
    if rfq.files.count() <= 1:
        messages.error(request, "도면은 한 장 이상 있어야 합니다. 새 도면을 먼저 추가해 주세요.")
    else:
        log_activity(request, "rfq_file_delete", rfq.number, file=f.original_name)
        f.delete()
        messages.success(request, "도면을 뺐습니다.")
    return redirect("quotes:rfq_detail", pk=rfq.pk)


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def rfq_file_download(request, pk):
    f = get_object_or_404(RfqFile, pk=pk)
    _get_rfq(request, f.rfq_id)  # 권한 확인
    log_activity(request, "rfq_file_download", f.rfq.number, file=f.original_name)
    return download(f.file, f.original_name)


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def reply_file_download(request, pk):
    f = get_object_or_404(RfqReplyFile.objects.select_related("vendor__rfq"), pk=pk)
    if request.user.is_vendor and f.vendor.partner_id not in request.user.partner_codes:
        raise Http404  # 다른 업체 견적서는 볼 수 없음
    log_activity(request, "rfq_reply_file_download", f.vendor.rfq.number, file=f.original_name)
    return download(f.file, f.original_name)


@require_POST
@role_required(Role.PURCHASER)
def rfq_remind(request, pk):
    rfq = _get_rfq(request, pk)
    services.ensure_open(rfq)
    targets = rfq.vendors.filter(status=RfqVendor.Status.WAITING)
    if request.POST.get("vendor"):
        targets = targets.filter(pk=request.POST["vendor"])
    names = []
    now = timezone.now()
    for v in targets.select_related("partner"):
        v.reminder_count += 1
        v.last_reminded_at = now
        v.save(update_fields=["reminder_count", "last_reminded_at"])
        names.append(v.partner.card_name)
    if names:
        log_activity(request, "rfq_remind", rfq.number, vendors=names)
        messages.success(request, f"{', '.join(names)}에 회신을 독촉했습니다. 외주업체 화면에 독촉 표시가 나갑니다.")
    else:
        messages.info(request, "회신을 기다리는 업체가 없습니다.")
    return redirect("quotes:rfq_detail", pk=rfq.pk)


@require_POST
@role_required(Role.VENDOR)
def rfq_reply(request, pk, vendor_pk):
    rfq = _get_rfq(request, pk)
    services.ensure_open(rfq)
    v = get_object_or_404(RfqVendor, pk=vendor_pk, rfq=rfq, partner_id__in=request.user.partner_codes)
    form = ReplyForm(request.POST, request.FILES, instance=v, prefix=f"v{v.pk}", lines=rfq.lines.all())
    if form.is_valid():
        with transaction.atomic():
            v = form.save(commit=False)
            v.status = form.cleaned_data["decision"]
            if v.status == RfqVendor.Status.DECLINED:
                v.amount = None
            v.replied_by = request.user
            v.replied_at = timezone.now()
            v.save()
            v.line_prices.all().delete()
            if v.status == RfqVendor.Status.REPLIED:
                RfqReplyPrice.objects.bulk_create(
                    [RfqReplyPrice(vendor=v, line_no=no, price=price) for no, price in form.line_prices().items()])
            _save_files(RfqReplyFile, form.cleaned_data["files"], request.user, vendor=v)
            log_activity(request, "rfq_reply", rfq.number, status=v.status, amount=str(v.amount or ""))
            from notify.alerts import rfq_replied

            rfq_replied(rfq, v)
        messages.success(request, "견적을 회신했습니다. 구매팀이 완료 처리하기 전까지는 고칠 수 있습니다.")
        return redirect("quotes:rfq_detail", pk=rfq.pk)
    v.form = form
    return render(request, "quotes/rfq_detail.html", {
        "rfq": rfq, "lines": rfq.lines.all(), "files": rfq.files.all(), "my_rows": [v], "today": timezone.localdate(),
    })


@require_POST
@role_required(Role.PURCHASER)
def rfq_complete(request, pk):
    rfq = _get_rfq(request, pk)
    services.ensure_open(rfq)
    form = CompleteForm(request.POST)
    form.is_valid()
    rfq.status = Rfq.Status.COMPLETED
    rfq.completed_by = request.user
    rfq.completed_at = timezone.now()
    rfq.completed_note = form.cleaned_data.get("note", "")
    rfq.save()
    log_activity(request, "rfq_complete", rfq.number, note=rfq.completed_note)
    messages.success(request, f"견적문의 {rfq.number}을(를) 완료했습니다. 이제 고칠 수 없습니다.")
    return redirect("quotes:rfq_detail", pk=rfq.pk)


@require_POST
@role_required(Role.PURCHASER)
def rfq_select(request, pk, vendor_pk):
    """견적 비교 후 업체 선정 (한 곳). 다시 누르면 선정 취소. 완료된 견적문의도 선정은 기록할 수 있음."""
    rfq = _get_rfq(request, pk)
    v = get_object_or_404(RfqVendor.objects.select_related("partner"), pk=vendor_pk, rfq=rfq)
    if v.status != RfqVendor.Status.REPLIED:
        messages.error(request, "견적을 회신한 업체만 고를 수 있습니다.")
        return redirect("quotes:rfq_detail", pk=rfq.pk)
    form = SelectForm(request.POST)
    form.is_valid()
    with transaction.atomic():
        if v.selected:
            v.selected, v.selected_by, v.selected_at, v.select_reason = False, None, None, ""
            v.save()
            log_activity(request, "rfq_unselect", rfq.number, vendor=v.partner_id)
            messages.success(request, f"{v.partner.card_name} 선정을 취소했습니다.")
        else:
            rfq.vendors.exclude(pk=v.pk).filter(selected=True).update(selected=False, selected_by=None, selected_at=None,
                                                                     select_reason="")
            v.selected, v.selected_by, v.selected_at = True, request.user, timezone.now()
            v.select_reason = form.cleaned_data.get("reason", "")
            v.save()
            log_activity(request, "rfq_select", rfq.number, vendor=v.partner_id, reason=v.select_reason)
            messages.success(request, f"{v.partner.card_name}을(를) 골랐습니다. 아래 '단가 계약 만들기'로 이 견적 단가를 계약으로 남길 수 있습니다.")
    return redirect(f"{redirect('quotes:rfq_detail', pk=rfq.pk).url}#compare")
