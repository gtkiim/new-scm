from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from accounts.utils import log_activity
from sap.models import BusinessPartner, Item

from . import services
from .forms import DemandFormSet, OrderDemandFormSet, PlanForm
from .models import MrpDemand, MrpLine, MrpPlan


def _save_demands(plan, formset):
    plan.demands.all().delete()
    if plan.is_order:
        return _save_order_demands(plan, formset)
    n = 0
    names = {}
    for form in formset.forms:
        d = form.cleaned_data
        if not d.get("_filled"):
            continue
        n += 1
        code = d["item_code"]
        if code not in names:
            item = Item.objects.filter(item_code=code).first()
            names[code] = (item.item_name, item.unit) if item else ("", "")
        MrpDemand.objects.create(plan=plan, line_no=n, item_code=code, item_name=names[code][0], unit=names[code][1],
                                 quantity=d["quantity"], need_date=d["need_date"])


def _save_order_demands(plan, formset):
    """생산오더번호 MRP: 비운 필요수량·필요일은 오더의 남은 수량과 완료예정일로."""
    n = 0
    for form in formset.forms:
        d = form.cleaned_data
        if not d.get("_filled"):
            continue
        n += 1
        o = d["_order"]
        item = Item.objects.filter(item_code=o.get("ItemCode") or "").first()
        MrpDemand.objects.create(
            plan=plan, line_no=n, order_num=d["order_num"], item_code=o.get("ItemCode") or "",
            item_name=o.get("ProdName") or (item.item_name if item else ""), unit=item.unit if item else "",
            quantity=d.get("quantity") or services.order_remaining(o), need_date=d.get("need_date") or services.order_due(o),
        )


def _formset_class(kind):
    return OrderDemandFormSet if kind == MrpPlan.Kind.ORDER else DemandFormSet


def _initial(plan, extra):
    rows = [{"order_num": d.order_num, "item_code": d.item_code, "quantity": f"{d.quantity.normalize():f}", "need_date": d.need_date}
            for d in plan.demands.all()] if plan else []
    return rows + [{}] * extra


@role_required(Role.PURCHASER, Role.ADMIN)
def item_lookup(request):
    """등록 화면에서 품목코드를 넣으면 품목명을 보여 주는 작은 조회 (JSON)."""
    from django.http import JsonResponse

    q = request.GET.get("q", "").strip()
    if len(q) < 2:
        return JsonResponse({"items": []})
    qs = Item.objects.filter(Q(item_code__istartswith=q) | Q(item_name__icontains=q)).order_by("item_code")[:15]
    return JsonResponse({"items": [{"code": i.item_code, "name": i.item_name, "unit": i.unit} for i in qs]})




@role_required(Role.PURCHASER, Role.ADMIN)
def order_lookup(request):
    """생산오더번호 MRP 등록 화면: 번호를 넣으면 ERP 생산오더의 품목과 남은 수량 (JSON)."""
    from django.http import JsonResponse

    n = request.GET.get("n", "").strip()
    if not n.isdigit():
        return JsonResponse({"problem": "생산오더번호는 숫자입니다"})
    num = int(n)
    try:
        row = services.read_orders([num]).get(num)
    except Exception as exc:
        return JsonResponse({"problem": f"ERP에서 읽지 못했습니다: {type(exc).__name__}"})
    problem = services.order_problem(num, row)
    if row is None:
        return JsonResponse({"problem": problem})
    due = services.order_due(row)
    return JsonResponse({"problem": problem, "item_code": row.get("ItemCode") or "", "item_name": row.get("ProdName") or "",
                         "remaining": f"{services.order_remaining(row).normalize():f}", "due": due.isoformat() if due else ""})


def _get(kind, pk, qs=None):
    return get_object_or_404(qs if qs is not None else MrpPlan.objects, pk=pk, kind=kind)


def _detail(plan):
    return redirect(f"{plan.url_prefix}detail", pk=plan.pk)


def _ctx(kind, **extra):
    from .models import URL_PREFIX

    production = kind in (MrpPlan.Kind.PRODUCTION, MrpPlan.Kind.ORDER)
    return {
        "kind": kind, "production": production, "order_mode": kind == MrpPlan.Kind.ORDER, "P": URL_PREFIX[kind],
        "kind_label": MrpPlan.Kind(kind).label, "method": "생산" if production else "구매",
        "draft_label": "사내 생산오더 초안" if production else "구매오더 초안", **extra,
    }


def _calc(request, plan):
    services.run_plan(plan)
    if plan.calc_error:
        messages.error(request, plan.calc_error)
    log_activity(request, "mrp_calc", plan.number, ok=not plan.calc_error)


@role_required(Role.PURCHASER, Role.ADMIN)
def plan_list(request, kind=MrpPlan.Kind.PURCHASE):
    qs = MrpPlan.objects.filter(kind=kind).select_related("created_by").annotate(
        demand_count=Count("demands", distinct=True),
        order_lines=Count("lines", filter=Q(lines__order_qty__gt=0), distinct=True),
    )
    status = request.GET.get("status", "draft")
    q = request.GET.get("q", "").strip()
    if status in (MrpPlan.Status.DRAFT, MrpPlan.Status.ORDERED):
        qs = qs.filter(status=status)
    if q:
        cond = (Q(number__icontains=q) | Q(title__icontains=q) | Q(demands__item_code__icontains=q)
                | Q(demands__item_name__icontains=q))
        if q.isdigit():
            cond |= Q(demands__order_num=int(q))
        qs = qs.filter(cond).distinct()
    page = Paginator(qs.order_by("-created_at"), 30).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "mrp/plan_list.html", _ctx(kind, page=page, status=status, q=q,
                                                      querystring=params.urlencode()))


@role_required(Role.PURCHASER, Role.ADMIN)
def _from_upload(request, kind, plan=None):
    """엑셀 올리기: 문제가 없으면 상위품목 줄을 채운 등록 화면을 다시 보여 줌 (아직 저장하지 않음)."""
    from .upload import UploadError, parse

    f = request.FILES.get("upload")
    form = PlanForm(initial={"title": request.POST.get("title", ""), "note": request.POST.get("note", "")}, instance=plan)
    ctx = _ctx(kind, form=form, plan=plan,
               title=f"{plan.get_kind_display()} 수정: {plan.number}" if plan else f"{_ctx(kind)['kind_label']} 등록")
    orders = kind == MrpPlan.Kind.ORDER
    if not f:
        ctx["upload_errors"] = ["올릴 엑셀 파일을 골라 주세요."]
        rows = []
    else:
        try:
            rows = parse(f, orders=orders)
        except UploadError as exc:
            ctx["upload_errors"] = exc.errors
            rows = []
        else:
            messages.success(request, f"엑셀에서 {'생산오더' if orders else '상위품목'} {len(rows)}줄을 읽었습니다. "
                                      "확인한 뒤 아래 버튼을 눌러 주세요.")
            log_activity(request, "mrp_upload", plan.number if plan else "", rows=len(rows), name=f.name[:100])
    if not rows:
        # 올리지 못했으면 화면에 있던 줄을 그대로 둠
        try:
            n = int(request.POST.get("d-TOTAL_FORMS", 0))
        except ValueError:
            n = 0
        keys = ["order_num", "quantity", "need_date"] if orders else ["item_code", "quantity", "need_date"]
        rows = [{k: request.POST.get(f"d-{i}-{k}", "") for k in keys} for i in range(min(n, 1000))]
        rows = [r for r in rows if any(r.values())]
        if not rows and plan is not None:
            rows = _initial(plan, 0)
    initial = [{**r, "quantity": f"{r['quantity'].normalize():f}" if isinstance(r["quantity"], Decimal) else r["quantity"]}
               for r in rows] + [{}] * (2 if rows else 5)
    ctx["formset"] = _formset_class(kind)(prefix="d", initial=initial)
    return render(request, "mrp/plan_form.html", ctx)


@role_required(Role.PURCHASER, Role.ADMIN)
def upload_template(request, kind=MrpPlan.Kind.PURCHASE):
    from .upload import template_workbook

    buf = BytesIO()
    orders = kind == MrpPlan.Kind.ORDER
    template_workbook(orders=orders).save(buf)
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="mrp_{"order_" if orders else ""}upload_form.xlsx"'
    return resp


@role_required(Role.PURCHASER, Role.ADMIN)
def plan_create(request, kind=MrpPlan.Kind.PURCHASE):
    if request.method == "POST" and "do_upload" in request.POST:
        return _from_upload(request, kind)
    form = PlanForm(request.POST or None)
    formset = _formset_class(kind)(request.POST or None, prefix="d", initial=[{}] * 5)
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            plan = form.save(commit=False)
            plan.kind = kind
            plan.number = MrpPlan.next_number(kind)
            plan.created_by = request.user
            plan.save()
            _save_demands(plan, formset)
            log_activity(request, "mrp_create", plan.number, parents=plan.demands.count())
        _calc(request, plan)
        if not plan.calc_error:
            messages.success(request, f"{plan.get_kind_display()} {plan.number}을(를) 계산했습니다.")
        return _detail(plan)
    return render(request, "mrp/plan_form.html", _ctx(kind, form=form, formset=formset,
                                                      title=f"{_ctx(kind)['kind_label']} 등록"))


@role_required(Role.PURCHASER, Role.ADMIN)
def plan_edit(request, pk, kind=MrpPlan.Kind.PURCHASE):
    plan = _get(kind, pk)
    if request.method == "POST" and "do_upload" in request.POST and not plan.is_locked:
        return _from_upload(request, kind, plan)
    if plan.is_locked:
        messages.error(request, "발주 완료로 바꾼 MRP는 고칠 수 없습니다. 먼저 '작성 중'으로 되돌려 주세요.")
        return _detail(plan)
    form = PlanForm(request.POST or None, instance=plan)
    formset = _formset_class(kind)(request.POST or None, prefix="d", initial=_initial(plan, 3))
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            form.save()
            _save_demands(plan, formset)
            log_activity(request, "mrp_edit", plan.number, parents=plan.demands.count())
        _calc(request, plan)
        if not plan.calc_error:
            messages.success(request, "상위품목을 고치고 다시 계산했습니다.")
        return _detail(plan)
    return render(request, "mrp/plan_form.html", _ctx(kind, form=form, formset=formset, plan=plan,
                                                      title=f"{plan.get_kind_display()} 수정: {plan.number}"))


@role_required(Role.PURCHASER, Role.ADMIN)
def plan_detail(request, pk, kind=MrpPlan.Kind.PURCHASE):
    plan = _get(kind, pk, MrpPlan.objects.select_related("created_by"))
    groups = services.draft_groups(plan)
    totals = plan.lines.filter(order_qty__gt=0).aggregate(n=Count("pk"))
    return render(request, "mrp/plan_detail.html", _ctx(kind, **{
        "plan": plan, "demands": plan.demands.all(), "groups": groups, "warnings": services.warnings(plan),
        # 생산 MRP는 조달방법이 생산인 품목만 보여 줌
        "lines": (plan.lines.filter(in_scope=True) if plan.is_production else plan.lines).select_related("vendor").order_by("item_code"), "today": timezone.localdate(),
        "order_count": totals["n"], "grand_total": sum((g["total"] for g in groups), Decimal("0")),
        "vendors": BusinessPartner.objects.filter(active=True).values_list("card_code", "card_name"),
        "edited_count": plan.lines.filter(edited=True).count(),
        "other_short": 0 if plan.is_production else plan.lines.filter(in_scope=False, shortage__gt=0).count(),
    }))


@role_required(Role.PURCHASER, Role.ADMIN)
@require_POST
def plan_recalc(request, pk, kind=MrpPlan.Kind.PURCHASE):
    plan = _get(kind, pk)
    if plan.is_locked:
        messages.error(request, "발주 완료로 바꾼 MRP는 다시 계산할 수 없습니다.")
        return _detail(plan)
    _calc(request, plan)
    if not plan.calc_error:
        messages.success(request, "최신 재고·BOM으로 다시 계산했습니다.")
    return _detail(plan)


def _parse_qty(raw):
    try:
        v = Decimal(str(raw).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return v if v >= 0 else None


@role_required(Role.PURCHASER, Role.ADMIN)
@require_POST
def plan_save_draft(request, pk, kind=MrpPlan.Kind.PURCHASE):
    """초안의 발주 수량과 업체 고치기."""
    plan = _get(kind, pk)
    if plan.is_locked:
        messages.error(request, "발주 완료로 바꾼 MRP는 고칠 수 없습니다.")
        return _detail(plan)
    vendors = set(BusinessPartner.objects.values_list("card_code", flat=True))
    changed, errors = [], []
    with transaction.atomic():
        for ln in plan.lines.filter(in_scope=True):
            qkey, vkey = f"qty_{ln.pk}", f"vendor_{ln.pk}"
            if qkey not in request.POST and vkey not in request.POST:
                continue
            new_qty, new_vendor = ln.order_qty, ln.vendor_id
            if qkey in request.POST:
                parsed = _parse_qty(request.POST[qkey])
                if parsed is None:
                    errors.append(f"{ln.item_code}: 수량을 숫자로 입력해 주세요.")
                    continue
                new_qty = parsed
            if vkey in request.POST and not plan.is_production:
                code = request.POST[vkey].strip()
                if code and code not in vendors:
                    errors.append(f"{ln.item_code}: '{code}'은(는) 없는 업체코드입니다.")
                    continue
                new_vendor = code or None
            if new_qty != ln.order_qty or new_vendor != ln.vendor_id:
                changed.append({"item": ln.item_code, "qty": [f"{ln.order_qty.normalize():f}", f"{new_qty.normalize():f}"],
                                "vendor": [ln.vendor_id, new_vendor]})
                ln.order_qty, ln.vendor_id = new_qty, new_vendor
                ln.edited = new_qty != ln.suggested_qty or (new_vendor or "") != ln.default_vendor_code
                ln.save(update_fields=["order_qty", "vendor", "edited"])
        if changed:
            log_activity(request, "mrp_draft_edit", plan.number, changes=changed[:50])
    for e in errors:
        messages.error(request, e)
    if changed:
        messages.success(request, f"{len(changed)}개 품목을 고쳤습니다.")
    elif not errors:
        messages.info(request, "바뀐 내용이 없습니다.")
    return _detail(plan)


@role_required(Role.PURCHASER, Role.ADMIN)
@require_POST
def plan_status(request, pk, kind=MrpPlan.Kind.PURCHASE):
    plan = _get(kind, pk)
    new = MrpPlan.Status.DRAFT if plan.is_locked else MrpPlan.Status.ORDERED
    plan.status = new
    plan.save(update_fields=["status"])
    log_activity(request, "mrp_status", plan.number, status=new)
    messages.success(request, "발주 완료로 바꿨습니다. 이제 고칠 수 없습니다." if new == MrpPlan.Status.ORDERED
                     else "다시 작성 중으로 바꿨습니다.")
    return _detail(plan)


@role_required(Role.PURCHASER, Role.ADMIN)
@require_POST
def plan_delete(request, pk, kind=MrpPlan.Kind.PURCHASE):
    plan = _get(kind, pk)
    if plan.is_locked:
        messages.error(request, "발주 완료로 바꾼 MRP는 지울 수 없습니다.")
        return _detail(plan)
    number = plan.number
    plan.delete()
    log_activity(request, "mrp_delete", number)
    messages.success(request, f"MRP {number}을(를) 지웠습니다.")
    return redirect(f"{plan.url_prefix}list")


def _num(v):
    return float(v) if v is not None else None


@role_required(Role.PURCHASER, Role.ADMIN)
def plan_order_list(request, pk, kind=MrpPlan.Kind.PURCHASE):
    """구매 MRP: 구매할 품목만 업체명·품목코드·수량·납기 네 칸으로 (발주 입력용)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    plan = _get(kind, pk)
    if plan.is_production:
        raise Http404
    wb = Workbook()
    ws = wb.active
    ws.title = "구매 목록"
    ws.append(["업체명", "품목코드", "수량", "납기"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for i, g in enumerate(services.draft_groups(plan)):
        if i:
            ws.append([])  # 업체가 바뀌면 빈 줄 하나
        name = g["vendor"].card_name if g["vendor"] else "업체 미지정"
        for ln in sorted(g["lines"], key=lambda x: (x.need_date or date.max, x.item_code)):
            ws.append([name, ln.item_code, _num(ln.order_qty), ln.need_date])
            ws.cell(ws.max_row, 4).number_format = "yyyy-mm-dd"
    for col, w in zip("ABCD", [26, 16, 12, 12]):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    buf = BytesIO()
    wb.save(buf)
    log_activity(request, "mrp_order_list", plan.number)
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="buy_list_{plan.number}_{timezone.localdate():%Y%m%d}.xlsx"'
    return resp


def _production_list(request, plan):
    """생산 MRP 엑셀: 생산할 품목만 품목코드, 품목명, 단위, 생산수량, 필요일, 제작기간."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "생산 목록"
    ws.append(["품목코드", "품목명", "단위", "생산수량", "필요일", "제작기간(일)"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for ln in plan.lines.filter(in_scope=True, order_qty__gt=0).order_by("need_date", "item_code"):
        ws.append([ln.item_code, ln.item_name, ln.unit, _num(ln.order_qty), ln.need_date, ln.lead_days])
        ws.cell(ws.max_row, 5).number_format = "yyyy-mm-dd"
    for col, w in zip("ABCDEF", [16, 30, 8, 12, 12, 12]):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    buf = BytesIO()
    wb.save(buf)
    log_activity(request, "mrp_export", plan.number)
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="make_list_{plan.number}_{timezone.localdate():%Y%m%d}.xlsx"'
    return resp


@role_required(Role.PURCHASER, Role.ADMIN)
def plan_export(request, pk, kind=MrpPlan.Kind.PURCHASE):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    plan = _get(kind, pk)
    if plan.is_production:
        return _production_list(request, plan)
    today = timezone.localdate()
    wb = Workbook()
    bold = Font(bold=True)
    late_fill = PatternFill("solid", fgColor="FEE4E2")

    def sheet(ws, head, widths):
        ws.append(head)
        for c in ws[1]:
            c.font = bold
        for i, w in enumerate(widths):
            ws.column_dimensions[chr(65 + i)].width = w
        ws.freeze_panes = "A2"

    ws = wb.active
    ws.title = "사내 생산오더 초안" if plan.is_production else "구매오더 초안"
    sheet(ws, ["업체코드", "업체명", "품목코드", "품목명", "단위", "발주 수량", "최근 구매단가", "금액", "필요일",
               "발주 마감일", "제작기간(일)", "마감 지남", "직접 고침"],
          [10, 22, 12, 26, 6, 11, 12, 14, 12, 12, 10, 9, 9])
    for g in services.draft_groups(plan):
        for ln in g["lines"]:
            ws.append([ln.vendor_id or "", g["vendor"].card_name if g["vendor"] else ("사내 생산" if plan.is_production else "업체 미지정"), ln.item_code,
                       ln.item_name, ln.unit, _num(ln.order_qty), _num(ln.price), _num(ln.amount), ln.need_date,
                       ln.order_by, ln.lead_days, "Y" if ln.late else "", "Y" if ln.edited else ""])
            if ln.late:
                ws.cell(ws.max_row, 10).fill = late_fill

    ws = wb.create_sheet("계산 내역")
    sheet(ws, ["품목코드", "품목명", "단위", "소요량", "재고", "미입고 발주", "부족분", "MOQ", "주문 배수", "계산 수량",
               "발주 수량", "기본 공급업체", "발주 업체", "조달방법", "제작기간(일)", "필요일", "발주 마감일", "최근 구매단가", "어느 상위품목에서"],
          [12, 26, 6, 11, 11, 11, 11, 9, 9, 11, 11, 12, 12, 9, 10, 12, 12, 12, 40])
    calc_lines = plan.lines.filter(in_scope=True) if plan.is_production else plan.lines
    for ln in calc_lines.order_by("item_code"):
        src = ", ".join(f"{s['parent']} {s['qty']}" for s in ln.sources)
        ws.append([ln.item_code, ln.item_name, ln.unit, _num(ln.gross_qty), _num(ln.on_hand), _num(ln.on_order),
                   _num(ln.shortage), _num(ln.moq), _num(ln.multiple), _num(ln.suggested_qty), _num(ln.order_qty),
                   ln.default_vendor_code, ln.vendor_id or "", plan.method_label if ln.in_scope else f"{plan.method_label} 아님", ln.lead_days, ln.need_date, ln.order_by, _num(ln.price), src])

    ws = wb.create_sheet("상위품목")
    sheet(ws, ["줄", "상위품목코드", "품목명", "필요수량", "필요일", "재고 차감", "전개 수량", "BOM"],
          [5, 14, 26, 11, 12, 11, 11, 8])
    for d in plan.demands.all():
        ws.append([d.line_no, d.item_code, d.item_name, _num(d.quantity), d.need_date, _num(d.on_hand), _num(d.net_qty),
                   "있음" if d.has_bom else "없음"])

    buf = BytesIO()
    wb.save(buf)
    log_activity(request, "mrp_export", plan.number)
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{plan.kind}_mrp_{plan.number}_{today:%Y%m%d}.xlsx"'
    return resp
