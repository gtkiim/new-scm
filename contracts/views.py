from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from accounts.utils import log_activity
from quotes.models import Rfq
from sap.models import BusinessPartner, PurchaseOrder, PurchaseOrderLine

from . import services
from .forms import ContractForm, EndForm, HeaderForm, LineFormSet
from .models import PriceContract


def _last_po_price(qs):
    last = (PurchaseOrderLine.objects.filter(po__partner_id=OuterRef("partner_id"), item_code=OuterRef("item_code"),
                                             price__gt=0)
            .exclude(po__status=PurchaseOrder.Status.CANCELED).order_by("-po__doc_date", "-po__doc_num"))
    return qs.annotate(last_price=Subquery(last.values("price")[:1]), last_date=Subquery(last.values("po__doc_date")[:1]))


# 외주업체는 단가 계약을 보지 않음
@role_required(Role.PURCHASER, Role.ADMIN, Role.PRODUCTION)
def contract_list(request):
    user = request.user
    today = timezone.localdate()
    f = request.GET.get("f", "active")
    q = request.GET.get("q", "").strip()
    partner = request.GET.get("partner", "")
    qs = services.search(services.scoped(user), q)
    if partner and not user.is_vendor:
        qs = qs.filter(partner_id=partner)
    if f == "active":
        qs = services.valid_on(qs, today)
    elif f == "expiring":
        qs = services.valid_on(qs, today).filter(valid_to__lte=today + timedelta(days=30))
    elif f == "future":
        qs = qs.filter(valid_from__gt=today)
    elif f == "expired":
        qs = qs.filter(valid_to__lt=today)
    qs = _last_po_price(qs)
    page = Paginator(qs.order_by("partner__card_name", "item_code", "-valid_from"), 50).get_page(request.GET.get("page"))
    for c in page:
        c.st = c.state(today)
        c.diff = (c.last_price - c.price) if c.last_price is not None else None
    params = request.GET.copy()
    params.pop("page", None)
    base = services.scoped(user)
    return render(request, "contracts/list.html", {
        "page": page, "f": f, "q": q, "partner": partner, "today": today, "querystring": params.urlencode(),
        "partners": [] if user.is_vendor else BusinessPartner.objects.filter(price_contracts__isnull=False).distinct().order_by("card_name"),
        "counts": {
            "active": services.valid_on(base, today).count(),
            "expiring": services.valid_on(base, today).filter(valid_to__lte=today + timedelta(days=30)).count(),
        },
    })


def _from_rfq(rfq_pk):
    """견적 비교에서 고른 업체의 품목별 단가로 등록 화면 채우기."""
    rfq = Rfq.objects.filter(pk=rfq_pk).first()
    if rfq is None:
        return None, {}, []
    rv = rfq.vendors.filter(selected=True).select_related("partner").first()
    if rv is None:
        return rfq, {}, []
    prices = {p.line_no: p.price for p in rv.line_prices.all()}
    lines = [{"item_code": ln.item_code, "item_name": ln.item_name, "unit": ln.unit, "price": prices.get(ln.line_no)}
             for ln in rfq.lines.all() if ln.item_code]
    today = timezone.localdate()
    head = {"partner": rv.partner_id, "valid_from": today, "valid_to": rv.valid_until if rv.valid_until and rv.valid_until > today else today.replace(year=today.year + 1) - timedelta(days=1),
            "note": f"견적문의 {rfq.number}"}
    return rfq, head, lines


@role_required(Role.PURCHASER)
def contract_create(request):
    rfq, head, lines = _from_rfq(request.GET.get("rfq") or request.POST.get("rfq"))
    form = HeaderForm(request.POST or None, initial=head)
    formset = LineFormSet(request.POST or None, prefix="l", initial=(lines + [{}] * 3) if lines else [{}] * 5)
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        d = form.cleaned_data
        rows = [f.cleaned_data for f in formset.forms if f.cleaned_data.get("_filled")]
        # 같은 업체·품목에 시작일이 같거나 뒤인 계약이 겹치면 막음 (앞선 계약은 자동으로 끝냄)
        clash = []
        for r in rows:
            later = services.overlapping(d["partner"].pk, r["item_code"], d["valid_from"], d["valid_to"]).filter(
                valid_from__gte=d["valid_from"])
            if later.exists():
                clash.append(r["item_code"])
        if clash:
            form.add_error(None, "이 기간에 이미 시작하는 계약이 있습니다: " + ", ".join(clash) + ". 그 계약을 고치거나 기간을 바꿔 주세요.")
        else:
            closed = 0
            with transaction.atomic():
                for r in rows:
                    closed += services.close_previous(request.user, d["partner"].pk, r["item_code"], d["valid_from"])
                    PriceContract.objects.create(
                        partner=d["partner"], item_code=r["item_code"], item_name=r["item_name"], unit=r.get("unit") or "",
                        price=r["price"], valid_from=d["valid_from"], valid_to=d["valid_to"], note=d.get("note") or "",
                        rfq=rfq, created_by=request.user)
                log_activity(request, "contract_create", d["partner"].pk, items=[r["item_code"] for r in rows],
                             rfq=rfq.number if rfq else "")
            msg = f"{d['partner'].card_name} 단가 계약 {len(rows)}건을 등록했습니다."
            if closed:
                msg += f" 같은 품목의 앞선 계약 {closed}건은 {d['valid_from'] - timedelta(days=1):%Y-%m-%d}로 끝냈습니다."
            messages.success(request, msg)
            return redirect(f"{redirect('contracts:list').url}?partner={d['partner'].pk}")
    return render(request, "contracts/form.html", {"form": form, "formset": formset, "rfq": rfq})


@role_required(Role.PURCHASER)
def contract_edit(request, pk):
    c = get_object_or_404(PriceContract.objects.select_related("partner"), pk=pk)
    form = ContractForm(request.POST or None, instance=c)
    end_form = EndForm(initial={"end_date": timezone.localdate()})
    if request.method == "POST" and form.is_valid():
        clash = services.overlapping(c.partner_id, c.item_code, form.cleaned_data["valid_from"],
                                     form.cleaned_data["valid_to"], exclude_pk=c.pk)
        if clash.exists():
            form.add_error(None, "같은 업체·품목의 다른 계약과 기간이 겹칩니다.")
        else:
            before = {"price": str(PriceContract.objects.get(pk=c.pk).price)}
            form.save()
            log_activity(request, "contract_edit", f"{c.partner_id} {c.item_code}", before=before, price=str(c.price),
                         valid=[str(c.valid_from), str(c.valid_to)])
            messages.success(request, "단가 계약을 고쳤습니다.")
            return redirect("contracts:list")
    history = services.scoped(request.user).filter(partner_id=c.partner_id, item_code=c.item_code).order_by("-valid_from")
    return render(request, "contracts/edit.html", {"c": c, "form": form, "end_form": end_form, "history": history})


@require_POST
@role_required(Role.PURCHASER)
def contract_end(request, pk):
    c = get_object_or_404(PriceContract, pk=pk)
    form = EndForm(request.POST)
    if not form.is_valid():
        messages.error(request, "마지막 적용일과 종료 사유를 넣어 주세요.")
        return redirect("contracts:edit", pk=pk)
    end = form.cleaned_data["end_date"]
    if end < c.valid_from - timedelta(days=1):
        end = c.valid_from - timedelta(days=1)
    c.valid_to = min(c.valid_to, end)
    c.ended_by, c.ended_at, c.end_reason = request.user, timezone.now(), form.cleaned_data["reason"]
    c.save()
    log_activity(request, "contract_end", f"{c.partner_id} {c.item_code}", end=str(c.valid_to), reason=c.end_reason)
    messages.success(request, f"{c.item_code} 계약을 {c.valid_to:%Y-%m-%d}까지로 끝냈습니다.")
    return redirect("contracts:list")


@role_required(Role.PURCHASER, Role.ADMIN, Role.PRODUCTION)
def contract_check(request):
    """계약 단가와 다른 단가로 넣은 발주 줄."""
    today = timezone.localdate()
    try:
        date_from = timezone.datetime.fromisoformat(request.GET["from"]).date()
        date_to = timezone.datetime.fromisoformat(request.GET["to"]).date()
    except (KeyError, ValueError):
        date_from, date_to = today - timedelta(days=90), today
    partner = request.GET.get("partner", "")
    rows = services.mismatches(date_from, date_to, partner)
    over = sum(((ln.price - c.price) * ln.quantity for ln, c, _, _ in rows if ln.price > c.price), Decimal("0"))
    return render(request, "contracts/check.html", {
        "rows": rows, "date_from": date_from, "date_to": date_to, "partner": partner, "over": over,
        "partners": BusinessPartner.objects.filter(price_contracts__isnull=False).distinct().order_by("card_name"),
    })
