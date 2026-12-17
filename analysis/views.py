from datetime import date, timedelta
from io import BytesIO

from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from accounts.models import Role
from accounts.permissions import role_required
from accounts.utils import log_activity
from sap.models import BusinessPartner

from . import services

COMPARE_CHOICES = [("prev", "직전 같은 기간"), ("year", "작년 같은 기간")]
DIRECTION_CHOICES = [("", "전체"), ("up", "인상"), ("down", "인하")]
MAX_DAYS = 366 * 3


def _date(v):
    try:
        return date.fromisoformat((v or "").strip())
    except ValueError:
        return None


def _period(request):
    """GET의 기간. p(빠른 기간)가 있으면 그것, 없으면 date_from~date_to, 둘 다 없으면 최근 3개월."""
    today = timezone.localdate()
    g = request.GET
    preset = g.get("p", "")
    if preset:
        return (*services.preset_period(preset, today), preset)
    d_from, d_to = _date(g.get("date_from")), _date(g.get("date_to"))
    if not d_from and not d_to:
        return (*services.preset_period("last3", today), "last3")
    d_to = d_to or today
    d_from = d_from or d_to.replace(day=1)
    if d_from > d_to:
        d_from, d_to = d_to, d_from
    if (d_to - d_from).days > MAX_DAYS:
        d_from = d_to - timedelta(days=MAX_DAYS)
    return d_from, d_to, ""


def _spend_context(request):
    d_from, d_to, preset = _period(request)
    compare = request.GET.get("compare", "prev")
    if compare not in dict(COMPARE_CHOICES):
        compare = "prev"
    p_from, p_to = services.compare_period(d_from, d_to, compare)
    q = request.GET.get("q", "").strip()[:50]
    sort = request.GET.get("o", "-amount")
    rows, totals = services.spend_by_vendor(d_from, d_to, p_from, p_to, q=q, sort=sort)
    return {
        "date_from": d_from, "date_to": d_to, "prev_from": p_from, "prev_to": p_to, "preset": preset,
        "compare": compare, "compare_choices": COMPARE_CHOICES, "presets": services.PRESETS, "q": q,
        "rows": rows, "totals": totals, "sort": sort,
    }


def _sort_headers(request, cols, sort, default):
    params = request.GET.copy()
    params.pop("o", None)
    base = params.urlencode()
    out = []
    for key, label, cls in cols:
        if not key:
            out.append({"label": label, "cls": cls})
            continue
        cur = sort if sort.lstrip("-") in {k for k, _, _ in cols if k} else default
        nxt = key if cur == "-" + key else "-" + key  # 처음 누르면 큰 값부터
        out.append({
            "label": label, "cls": cls, "url": "?" + (base + "&" if base else "") + "o=" + nxt,
            "dir": "desc" if cur == "-" + key else "asc" if cur == key else "",
        })
    return out


@role_required(Role.PURCHASER, Role.PRODUCTION)
def spend(request):
    ctx = _spend_context(request)
    ctx["headers"] = _sort_headers(request, [
        (None, "No", "c"), ("name", "업체명", ""), (None, "통화", "c"), ("orders", "발주 건수", "num"),
        ("amount", "이번 기간 금액", "num"), (None, "비중", ""), ("prev", "비교 기간 금액", "num"),
        ("diff", "증감액", "num"), ("rate", "증감률", "num"),
    ], ctx["sort"], "-amount")
    ctx["querystring"] = request.GET.urlencode()
    return render(request, "analysis/spend.html", ctx)


def _xlsx(request, title, head, rows, widths, filename, action):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = title
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths):
        ws.column_dimensions[chr(65 + i)].width = w
    buf = BytesIO()
    wb.save(buf)
    log_activity(request, action, title, rows=len(rows))
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{filename}_{timezone.localdate():%Y%m%d}.xlsx"'
    return resp


def _pct(v):
    return round(v, 1) if v is not None else None


@role_required(Role.PURCHASER, Role.PRODUCTION)
def spend_export(request):
    c = _spend_context(request)
    period = f"{c['date_from']:%Y-%m-%d}~{c['date_to']:%Y-%m-%d}"
    prev = f"{c['prev_from']:%Y-%m-%d}~{c['prev_to']:%Y-%m-%d}"
    rows = [[r.code, r.name, r.currency, r.orders, float(r.amount), round(r.share, 1), r.prev_orders,
             float(r.prev_amount), float(r.diff), _pct(r.rate) if r.rate is not None else ("신규" if r.amount else "")]
            for r in c["rows"]]
    head = ["업체코드", "업체명", "통화", f"발주 건수({period})", f"구매금액({period})", "비중(%)",
            f"발주 건수({prev})", f"구매금액({prev})", "증감액", "증감률(%)"]
    return _xlsx(request, "업체별 구매금액", head, rows, [10, 24, 6, 16, 20, 9, 16, 20, 16, 10], "spend", "spend_export")


def _price_context(request):
    d_from, d_to, preset = _period(request)
    partner = request.GET.get("partner", "").strip()[:50]
    q = request.GET.get("q", "").strip()[:50]
    direction = request.GET.get("dir", "")
    if direction not in dict(DIRECTION_CHOICES):
        direction = ""
    changes = services.price_changes(d_from, d_to, partner=partner, q=q, direction=direction)
    return {
        "date_from": d_from, "date_to": d_to, "preset": preset, "presets": services.PRESETS,
        "partner": partner, "q": q, "dir": direction, "direction_choices": DIRECTION_CHOICES,
        "partners": BusinessPartner.objects.filter(purchase_orders__isnull=False).distinct().order_by("card_name"),
        "changes": changes, "summary": services.price_summary(changes),
    }


@role_required(Role.PURCHASER, Role.PRODUCTION)
def prices(request):
    from django.core.paginator import Paginator

    ctx = _price_context(request)
    ctx["page"] = Paginator(ctx["changes"], 100).get_page(request.GET.get("page"))
    start = (ctx["page"].number - 1) * 100
    for i, c in enumerate(ctx["page"], start=start + 1):
        c.no = i
    params = request.GET.copy()
    params.pop("page", None)
    ctx["querystring"] = params.urlencode()
    return render(request, "analysis/prices.html", ctx)


@role_required(Role.PURCHASER, Role.PRODUCTION)
def prices_export(request):
    c = _price_context(request)
    rows = [[x.new_date, x.partner_code, x.partner_name, x.item_code, x.item_name, x.unit, x.currency,
             float(x.old_price), x.old_date, x.old_doc_num, float(x.new_price), x.new_doc_num, float(x.diff),
             round(x.rate, 1), "인상" if x.up else "인하"] for x in c["changes"]]
    head = ["변동일", "업체코드", "업체명", "품목코드", "품목명", "단위", "통화", "변경 전 단가", "변경 전 발주일",
            "변경 전 발주번호", "변경 후 단가", "변경 후 발주번호", "변동액", "인상/인하율(%)", "구분"]
    return _xlsx(request, "단가변동", head, rows, [12, 10, 22, 12, 24, 6, 6, 12, 12, 10, 12, 10, 12, 12, 6],
                 "price_changes", "price_export")
