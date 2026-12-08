from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, F, Q, Sum
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from accounts.utils import log_activity
from sap.models import BusinessPartner

from . import services
from .forms import CancelForm, HeaderForm, ListFilterForm, ReceiveForm
from .models import Delivery


def _get(request, pk):
    d = services.scoped_deliveries(request.user).filter(pk=pk).first()
    if d is None:
        raise Http404
    return d


@role_required(Role.VENDOR)
def delivery_create(request):
    user = request.user
    partners = list(BusinessPartner.objects.filter(pk__in=user.partner_codes).order_by("card_name"))
    if not partners:
        raise Http404
    code = request.POST.get("partner") or request.GET.get("partner") or partners[0].pk
    partner = next((p for p in partners if p.pk == code), partners[0])
    q = request.GET.get("q", "").strip()
    rows = services.deliverable_lines(partner.pk, q)
    errors = []
    entered = {}

    if request.method == "POST":
        form = HeaderForm(request.POST)
        picks = []
        all_lines = {str(r.pk): r for r in services.deliverable_lines(partner.pk)}
        for key, raw in request.POST.items():
            if not key.startswith("qty_"):
                continue
            line_id = key[4:]
            lot = request.POST.get(f"lot_{line_id}", "").strip()[:50]
            entered[line_id] = (raw, lot)
            try:
                qty = services.parse_qty(raw)
            except ValidationError as e:
                line = all_lines.get(line_id)
                errors.append(f"{line.item_code if line else line_id}: {e.messages[0]}")
                continue
            if qty is not None and line_id.isdigit():
                picks.append((int(line_id), qty, lot))
        if form.is_valid() and not errors:
            try:
                d = services.create_delivery(request, partner, form.cleaned_data, picks)
            except ValidationError as e:
                errors.extend(e.messages)
            else:
                messages.success(request, f"납품서 {d.number}을(를) 만들었습니다. 출력해서 물건과 함께 보내 주세요.")
                return redirect("deliveries:detail", d.pk)
        # 입력값을 되살릴 수 있게, 검색으로 가려진 줄도 함께 보여 줌
        rows = list(all_lines.values())
    else:
        form = HeaderForm()

    for r in rows:
        r.entered_qty, r.entered_lot = entered.get(str(r.pk), ("", ""))
    return render(request, "deliveries/create.html", {
        "form": form, "rows": rows, "partners": partners, "partner": partner, "q": q, "errors": errors,
        "today": timezone.localdate(),
    })


@role_required(Role.PURCHASER, Role.VENDOR)
def delivery_list(request):
    user = request.user
    status = ListFilterForm.status_value(request.GET.get("status"))
    f = ListFilterForm(request.GET or None)
    qs = services.scoped_deliveries(user).annotate(
        line_count=Count("lines"), total_qty=Sum("lines__quantity"), received_total=Sum("lines__received_qty")
    )
    if status != "all":
        qs = qs.filter(status=status)
    partner = request.GET.get("partner", "") if user.is_purchaser else ""
    if partner:
        qs = qs.filter(partner_id=partner)
    if f.is_valid():
        d = f.cleaned_data
        if d["q"]:
            q = d["q"].strip()
            cond = Q(number__icontains=q) | Q(lines__item_code__icontains=q) | Q(lines__description__icontains=q)
            if q.isdigit():
                cond |= Q(lines__po_doc_num=int(q))
            qs = qs.filter(pk__in=Delivery.objects.filter(cond).values("pk"))
        if d["date_from"]:
            qs = qs.filter(arrival_date__gte=d["date_from"])
        if d["date_to"]:
            qs = qs.filter(arrival_date__lte=d["date_to"])
    qs = qs.order_by(F("arrival_date").asc() if status == "submitted" else F("created_at").desc(), "-pk")
    page = Paginator(qs, 30).get_page(request.GET.get("page"))
    params = {k: v for k, v in request.GET.items() if k != "page" and v}
    today = timezone.localdate()
    return render(request, "deliveries/list.html", {
        "page": page, "status": status, "filter": f, "tabs": ListFilterForm.STATUS_TABS,
        "partner": partner, "today": today, "querystring": urlencode(params),
        "partners": BusinessPartner.objects.filter(deliveries__isnull=False).distinct().order_by("card_name")
        if user.is_purchaser else [],
    })


@role_required(Role.PURCHASER, Role.VENDOR)
def delivery_detail(request, pk):
    d = _get(request, pk)
    lines = list(d.lines.all())
    return render(request, "deliveries/detail.html", {
        "d": d, "lines": lines, "receipts": list(services.receipts_for(d)),
        "partial": d.status == Delivery.Status.SUBMITTED and any(l.received_qty for l in lines), "barcode": services.barcode_svg(d.number),
        "can_receive": services.can_receive(request.user, d), "can_cancel": services.can_cancel(request.user, d),
        "receive_form": ReceiveForm(), "cancel_form": CancelForm(),
    })


@role_required(Role.PURCHASER, Role.VENDOR)
def delivery_print(request, pk):
    d = _get(request, pk)
    Delivery.objects.filter(pk=d.pk).update(print_count=F("print_count") + 1)
    log_activity(request, "delivery.print", d.number)
    lines = list(d.lines.all())
    return render(request, "deliveries/print.html", {
        "d": d, "lines": lines, "barcode": services.barcode_svg(d.number),
        "total_qty": sum(l.quantity for l in lines), "printed_at": timezone.localtime(),
        "blank_rows": range(max(0, 10 - len(lines))),
    })


@require_POST
@role_required(Role.PURCHASER)
def delivery_receive(request, pk):
    d = _get(request, pk)
    form = ReceiveForm(request.POST)
    if form.is_valid() and services.can_receive(request.user, d):
        services.receive(request, d, form.cleaned_data["note"])
        messages.success(request, f"{d.number} 입고 확인을 했습니다.")
    else:
        messages.error(request, "입고 확인을 할 수 없는 납품서입니다.")
    return redirect("deliveries:detail", d.pk)


@require_POST
@role_required(Role.PURCHASER, Role.VENDOR)
def delivery_cancel(request, pk):
    d = _get(request, pk)
    form = CancelForm(request.POST)
    if not form.is_valid():
        messages.error(request, "취소 사유를 적어 주세요.")
    elif not services.can_cancel(request.user, d):
        messages.error(request, "취소할 수 없는 납품서입니다.")
    else:
        services.cancel(request, d, form.cleaned_data["reason"])
        messages.success(request, f"{d.number}을(를) 취소했습니다. 발주 잔량이 다시 납품 가능으로 돌아갑니다.")
    return redirect("deliveries:detail", d.pk)
