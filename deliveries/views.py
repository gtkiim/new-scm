from datetime import date, timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, DecimalField, ExpressionWrapper, F, IntegerField, OuterRef, Q, Subquery, Sum
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from accounts.utils import log_activity
from sap.models import BusinessPartner

from . import services
from .forms import CancelForm, HeaderForm, ReceiveForm
from .models import Delivery, DeliveryLine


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
    item = request.GET.get("item", "").strip()
    errors = []
    entered = {}
    open_dialog = False

    if request.method == "POST":
        form = HeaderForm(request.POST)
        picks = []
        all_lines = {str(r.pk): r for r in services.deliverable_lines(partner.pk)}
        checked = set(request.POST.getlist("ids"))
        for line_id in checked:
            raw = request.POST.get(f"qty_{line_id}", "")
            pkg_raw = request.POST.get(f"pkg_{line_id}", "").strip()
            entered[line_id] = (raw, pkg_raw)
            line = all_lines.get(line_id)
            label = f"{line.po.doc_num} {line.item_code}" if line else line_id
            try:
                qty = services.parse_qty(raw)
            except ValidationError as e:
                errors.append(f"{label}: {e.messages[0]}")
                continue
            if qty is None:
                errors.append(f"{label}: 예정수량을 적어 주세요.")
                continue
            pkg = None
            if pkg_raw:
                if not pkg_raw.isdigit() or int(pkg_raw) <= 0:
                    errors.append(f"{label}: 포장수량은 1 이상의 정수로 적어 주세요.")
                    continue
                pkg = int(pkg_raw)
            if line_id.isdigit():
                picks.append((int(line_id), qty, "", pkg))
        if not checked:
            errors.append("납품할 품목을 골라 주세요.")
        if not form.is_valid():
            open_dialog = True
        if form.is_valid() and not errors:
            try:
                d = services.create_delivery(request, partner, form.cleaned_data, picks)
            except ValidationError as e:
                errors.extend(e.messages)
            else:
                messages.success(request, f"납품서 {d.number}을(를) 만들었습니다. 출력해서 물건과 함께 보내 주세요.")
                return redirect("deliveries:detail", d.pk)
        rows = list(all_lines.values())
    else:
        form = HeaderForm()
        rows = services.deliverable_lines(partner.pk, q, item)

    for r in rows:
        r.received = r.quantity - r.open_qty
        r.entered_qty, r.entered_pkg = entered.get(str(r.pk), ("", ""))
        r.checked = str(r.pk) in entered
    return render(request, "deliveries/create.html", {
        "form": form, "rows": rows, "partners": partners, "partner": partner, "q": q, "item": item,
        "errors": errors, "today": timezone.localdate(), "open_dialog": open_dialog,
    })


DONE_CHOICES = [("", "전체"), ("N", "N (입고 전)"), ("Y", "Y (입고 완료)"), ("C", "취소")]


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def delivery_list(request):
    """납품서 조회/출력: 납품서 품목 한 줄씩."""
    user = request.user
    g = request.GET
    done = g.get("done", "")
    if not done and g.get("status") == "submitted":  # 대시보드 카드 링크
        done = "N"
    q, item = g.get("q", "").strip(), g.get("item", "").strip()
    partner = g.get("partner", "") if user.sees_all_partners else ""
    scoped = services.scoped_deliveries(user).values("pk")
    order = DeliveryLine.objects.filter(
        po_doc_entry=OuterRef("po_doc_entry"), po_line_num=OuterRef("po_line_num"),
        delivery__created_at__lte=OuterRef("delivery__created_at"),
    ).exclude(delivery__status=Delivery.Status.CANCELED).values("po_doc_entry").annotate(n=Count("pk")).values("n")
    qs = (
        DeliveryLine.objects.filter(delivery__in=scoped)
        .select_related("delivery", "delivery__partner", "po_line", "po_line__po")
        .annotate(seq=Subquery(order, output_field=IntegerField()))
    )
    if done == "N":
        qs = qs.filter(delivery__status=Delivery.Status.SUBMITTED)
    elif done == "Y":
        qs = qs.filter(delivery__status=Delivery.Status.RECEIVED)
    elif done == "C":
        qs = qs.filter(delivery__status=Delivery.Status.CANCELED)
    if partner:
        qs = qs.filter(delivery__partner_id=partner)
    if q:
        cond = Q(delivery__number__icontains=q)
        if q.isdigit():
            cond |= Q(po_doc_num=int(q))
        qs = qs.filter(cond)
    if item:
        qs = qs.filter(Q(item_code__icontains=item) | Q(description__icontains=item))
    for key, lookup in (("date_from", "delivery__arrival_date__gte"), ("date_to", "delivery__arrival_date__lte")):
        val = g.get(key)
        if val:
            try:
                qs = qs.filter(**{lookup: date.fromisoformat(val)})
            except ValueError:
                pass
    qs = qs.order_by("-delivery__created_at", "delivery__number", "line_no")
    totals = qs.aggregate(
        qty=Sum("quantity"), pkg=Sum("package_qty"),
        amt=Sum(ExpressionWrapper(F("quantity") * F("price"), output_field=DecimalField(max_digits=19, decimal_places=4))),
    )
    page = Paginator(qs, 50).get_page(g.get("page"))
    start = (page.number - 1) * 50
    for i, ln in enumerate(page, start=start + 1):
        ln.no = i
        ln.due = ln.po_line.ship_date if ln.po_line else None
    params = {k: v for k, v in g.items() if k != "page" and v}
    return render(request, "deliveries/list.html", {
        "page": page, "done": done, "done_choices": DONE_CHOICES, "q": q, "item": item, "partner": partner,
        "totals": totals, "querystring": urlencode(params), "today": timezone.localdate(),
        "partners": BusinessPartner.objects.filter(deliveries__isnull=False).distinct().order_by("card_name")
        if user.sees_all_partners else [],
        "own_partners": BusinessPartner.objects.filter(pk__in=user.partner_codes) if user.is_vendor else [],
    })


def _picked_deliveries(request):
    ids = [int(x) for x in request.POST.getlist("ids") + request.GET.getlist("ids") if str(x).isdigit()][:100]
    line_d = DeliveryLine.objects.filter(pk__in=ids).values_list("delivery_id", flat=True)
    return list(services.scoped_deliveries(request.user).filter(pk__in=line_d).order_by("number"))


def _back(request):
    nxt = request.POST.get("next", "")
    return nxt if nxt.startswith("/") else reverse("deliveries:list")


# 한 납품서를 같은 내용으로 두 장 출력: 공급자(업체) 보관용, 공급받는자(우리 회사) 보관용
PRINT_COPIES = ("공급자 보관용", "공급받는자 보관용")


def _render_print(request, ds):
    docs = []
    for d in ds:
        Delivery.objects.filter(pk=d.pk).update(print_count=F("print_count") + 1)
        log_activity(request, "delivery.print", d.number)
        lines = list(d.lines.all())
        for l in lines:  # B1 구매입고: 발주번호로 "복사 원본 → 구매오더", 품목코드로 품목 확인
            l.po_bc = services.barcode_svg(str(l.po_doc_num), module_height=7)
            l.item_bc = services.barcode_svg(l.item_code, module_height=7)
        docs.append({"d": d, "lines": lines,
                     "total_qty": sum(l.quantity for l in lines), "total_pkg": sum(l.package_qty or 0 for l in lines),
                     "total_amt": sum(l.amount for l in lines), "blank_rows": range(max(0, 8 - len(lines)))})
    return render(request, "deliveries/print.html", {
        "docs": docs, "copies": PRINT_COPIES, "company": settings.MAIL_COMPANY_NAME,
        "printed_at": timezone.localtime()})


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def delivery_print_many(request):
    """조회 화면에서 고른 줄들의 납품서를 한 번에 출력 (한 장에 납품서 하나)."""
    ds = _picked_deliveries(request)
    if not ds:
        raise Http404
    return _render_print(request, ds)


@require_POST
@role_required(Role.PURCHASER, Role.VENDOR)
def delivery_bulk(request):
    op = request.POST.get("op")
    reason = request.POST.get("reason", "").strip()[:300]
    ds = _picked_deliveries(request)
    if not ds:
        messages.error(request, "줄을 하나 이상 골라 주세요.")
        return redirect(_back(request))
    if op == "cancel" and not reason:
        messages.error(request, "취소 사유를 적어 주세요.")
        return redirect(_back(request))
    done, skipped = [], []
    for d in ds:
        if op == "cancel" and services.can_cancel(request.user, d):
            services.cancel(request, d, reason)
            done.append(d.number)
        elif op == "receive" and services.can_receive(request.user, d):
            services.receive(request, d, "")
            done.append(d.number)
        else:
            skipped.append(d.number)
    word = {"cancel": "취소", "receive": "입고 확인"}.get(op, "처리")
    if done:
        messages.success(request, f"납품서 {len(done)}건을 {word}했습니다: {', '.join(done[:10])}")
    if skipped:
        messages.warning(request, f"{len(skipped)}건은 {word}할 수 없는 상태라 건너뛰었습니다: {', '.join(skipped[:10])}")
    return redirect(_back(request))


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def delivery_detail(request, pk):
    d = _get(request, pk)
    lines = list(d.lines.all())
    return render(request, "deliveries/detail.html", {
        "d": d, "lines": lines, "receipts": list(services.receipts_for(d)),
        "partial": d.status == Delivery.Status.SUBMITTED and any(l.received_qty for l in lines),
        "canceled_pos": services.canceled_po_nums(d) if d.status == Delivery.Status.SUBMITTED else [],
        "can_receive": services.can_receive(request.user, d), "can_cancel": services.can_cancel(request.user, d),
        "receive_form": ReceiveForm(), "cancel_form": CancelForm(),
    })


@role_required(Role.PURCHASER, Role.VENDOR, Role.PRODUCTION)
def delivery_print(request, pk):
    d = _get(request, pk)
    return _render_print(request, [d])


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


RETURN_CANCELED_CHOICES = [("", "취소 문서 빼고"), ("all", "모두"), ("Y", "취소 문서만")]


def _parse_date(value, default):
    try:
        return date.fromisoformat(value) if value else default
    except ValueError:
        return default


@role_required(Role.PURCHASER, Role.PRODUCTION)
def return_list(request):
    """반품확인: SAP B1에서 구매 반품(ORPD) 처리된 문서 목록 (반품번호, 반품일, 업체명). 읽기만 함."""
    from sap.models import GoodsReturn

    g = request.GET
    today = timezone.localdate()
    date_from = _parse_date(g.get("date_from"), today - timedelta(days=90))
    date_to = _parse_date(g.get("date_to"), today)
    partner, canceled = g.get("partner", ""), g.get("canceled", "")
    q, item = g.get("q", "").strip(), g.get("item", "").strip()
    lines = services.return_lines(date_from, date_to, partner, q, item, canceled)
    qs = GoodsReturn.objects.filter(pk__in=lines.values("ret_id")).order_by("-doc_date", "-doc_entry")
    page = Paginator(qs, 50).get_page(g.get("page"))
    start = (page.number - 1) * 50
    docs = list(page.object_list)
    names = dict(BusinessPartner.objects.filter(card_code__in={d.partner_code for d in docs})
                 .values_list("card_code", "card_name"))
    for i, d in enumerate(docs, start=start + 1):
        d.no = i
        d.name = d.partner_name or names.get(d.partner_code, d.partner_code)
    codes = GoodsReturn.objects.values_list("partner_code", flat=True).distinct()
    params = {k: v for k, v in g.items() if k != "page" and v}
    return render(request, "deliveries/returns.html", {
        "page": page, "docs": docs, "querystring": urlencode(params), "back": request.get_full_path(),
        "date_from": date_from, "date_to": date_to, "partner": partner, "q": q, "item": item,
        "canceled": canceled, "canceled_choices": RETURN_CANCELED_CHOICES,
        "partners": BusinessPartner.objects.filter(card_code__in=codes).order_by("card_name"),
    })


@role_required(Role.PURCHASER, Role.PRODUCTION)
def return_detail(request, doc_entry):
    """반품 한 건의 세부 내역 (품목 줄, 원본 입고·발주, 비고)."""
    from quality.services import ncrs_for_return
    from sap.models import GoodsReturn

    ret = GoodsReturn.objects.filter(pk=doc_entry).first()
    if ret is None:
        raise Http404
    rows = services.attach_return_refs(ret.lines.select_related("ret").order_by("line_num"))
    for i, ln in enumerate(rows, start=1):
        ln.no = i
    back = request.GET.get("back", "")
    return render(request, "deliveries/return_detail.html", {
        "ret": ret, "rows": rows, "partner_name": rows[0].partner_name if rows else (
            ret.partner_name or BusinessPartner.objects.filter(pk=ret.partner_code).values_list("card_name", flat=True).first()
            or ret.partner_code),
        "total_qty": sum(r.quantity for r in rows), "total_amt": sum(r.line_total for r in rows),
        "back": back if back.startswith("/") else reverse("deliveries:returns"),
        "ncrs": ncrs_for_return(ret.doc_entry),
    })
