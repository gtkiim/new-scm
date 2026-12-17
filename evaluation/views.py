from django.http import Http404
from django.shortcuts import render
from django.utils import timezone

from accounts.models import Role
from accounts.permissions import role_required
from analysis import services as analysis
from analysis.views import _period, _sort_headers, _xlsx
from sap.models import BusinessPartner, GoodsReceipt

from . import services


def _ctx(request):
    d_from, d_to, preset = _period(request)
    sort = request.GET.get("o", "-score")
    rows = services.sort_rows(services.evaluate(d_from, d_to, timezone.localdate()), sort)
    scored = [r for r in rows if r.score is not None]
    grades = {g: sum(1 for r in scored if r.grade == g) for _, g in services.GRADES}
    lines = sum(r.due_lines for r in rows)
    on_time = sum(r.on_time_lines for r in rows)
    recv = sum((r.received_qty for r in rows), services.ZERO)
    retd = sum((r.returned_qty for r in rows), services.ZERO)
    return {
        "date_from": d_from, "date_to": d_to, "preset": preset, "presets": analysis.PRESETS, "rows": rows, "sort": sort,
        "grades": grades, "total_on_time": on_time / lines * 100 if lines else None,
        "total_defect": float(retd / recv * 100) if recv else None, "weights": services.WEIGHTS,
        "defect_zero": services.DEFECT_ZERO_AT, "price_zero": services.PRICE_ZERO_AT,
        "receipts_from": GoodsReceipt.objects.order_by("doc_date").values_list("doc_date", flat=True).first(),
    }


@role_required(Role.PURCHASER, Role.ADMIN, Role.PRODUCTION)
def vendor_list(request):
    ctx = _ctx(request)
    ctx["headers"] = _sort_headers(request, [
        (None, "No", "c"), ("name", "업체명", ""), ("score", "점수", "num"), (None, "등급", "c"),
        ("ontime", "납기 준수율", "num"), ("defect", "불량률", "num"), ("price", "단가 인상률", "num"),
        ("confirm", "발주 확인까지", "num"),
    ], ctx["sort"], "-score")
    ctx["querystring"] = request.GET.urlencode()
    return render(request, "evaluation/list.html", ctx)


def _pct(v):
    return round(v, 1) if v is not None else None


@role_required(Role.PURCHASER, Role.ADMIN, Role.PRODUCTION)
def vendor_export(request):
    c = _ctx(request)
    period = f"{c['date_from']:%Y-%m-%d}~{c['date_to']:%Y-%m-%d}"
    rows = [[r.code, r.name, _pct(r.score), r.grade, r.due_lines, r.on_time_lines, _pct(r.on_time_rate),
             float(r.received_qty), float(r.returned_qty), _pct(r.defect_rate), r.defect_ppm,
             len(r.price_changes), r.price_ups, _pct(r.price_rate), _pct(r.confirm_days)] for r in c["rows"]]
    head = ["업체코드", "업체명", "점수", "등급", "납기 판정 줄", "납기 지킨 줄", "납기 준수율(%)", "입고 수량", "반품 수량",
            "불량률(%)", "불량 PPM", "단가 변동 건수", "인상 건수", "평균 단가 변동률(%)", "발주 확인까지(일)"]
    return _xlsx(request, f"업체 평가 {period}"[:31], head, rows, [10, 24, 8, 6, 12, 12, 13, 12, 10, 10, 10, 13, 10, 16, 15],
                 "vendor_eval", "evaluation_export")


@role_required(Role.PURCHASER, Role.ADMIN, Role.PRODUCTION)
def vendor_detail(request, code):
    partner = BusinessPartner.objects.filter(card_code=code).first()
    if partner is None:
        raise Http404
    d_from, d_to, preset = _period(request)
    today = timezone.localdate()
    rows = services.evaluate(d_from, d_to, today, partner=code)
    v = rows[0] if rows else services.VendorScore(code=code, name=partner.card_name)
    late = sorted([ln for ln in v.lines if not ln.on_time], key=lambda ln: -ln.days_late)
    return render(request, "evaluation/detail.html", {
        "v": v, "partner": partner, "late": late, "returns": services.returns_detail(code, d_from, d_to),
        "changes": v.price_changes, "date_from": d_from, "date_to": d_to, "preset": preset, "presets": analysis.PRESETS,
        "parts": v.parts(), "weights": services.WEIGHTS, "extra": f"date_from={d_from:%Y-%m-%d}&date_to={d_to:%Y-%m-%d}",
    })
