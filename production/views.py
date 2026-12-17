"""생산실적 메뉴: 생산실적(기간·품종별 품목 생산수량), 가공생산순서."""

from datetime import date, timedelta

from django.shortcuts import render
from django.utils import timezone

from accounts.models import Role
from accounts.permissions import role_required
from analysis.services import preset_period

from . import services

PRESETS = [("today", "오늘"), ("yesterday", "어제"), ("this_week", "이번 주"), ("this_month", "이번 달"), ("last_month", "지난 달"),
           ("last3", "최근 3개월"), ("this_year", "올해")]
MAX_DAYS = 366 * 2


def _date(v):
    try:
        return date.fromisoformat((v or "").strip())
    except ValueError:
        return None


def period(g, today):
    """GET의 기간. p(빠른 기간)가 있으면 그것, 없으면 date_from~date_to, 둘 다 없으면 이번 달."""
    p = g.get("p", "")
    if p == "today":
        return today, today, p
    if p == "yesterday":
        y = today - timedelta(days=1)
        return y, y, p
    if p == "this_week":
        return today - timedelta(days=today.weekday()), today, p
    if p in dict(PRESETS):
        return (*preset_period(p, today), p)
    d_from, d_to = _date(g.get("date_from")), _date(g.get("date_to"))
    if not d_from and not d_to:
        return today.replace(day=1), today, "this_month"
    d_to = d_to or today
    d_from = d_from or d_to.replace(day=1)
    if d_from > d_to:
        d_from, d_to = d_to, d_from
    if (d_to - d_from).days > MAX_DAYS:
        d_from = d_to - timedelta(days=MAX_DAYS)
    return d_from, d_to, ""


def _results(request):
    """생산실적 화면과 엑셀이 같이 쓰는 계산."""
    g = request.GET
    d_from, d_to, preset = period(g, timezone.localdate())
    split = g.get("split", "")
    if split not in dict(services.SPLITS):
        split = ""
    sort = g.get("sort", "-qty")
    if sort not in dict(services.SORTS):
        sort = "-qty"
    chosen = [k for k in dict.fromkeys(v.strip() for v in g.getlist("kind")) if k]
    q = g.get("q", "").strip()[:50]
    rep = services.load(d_from, d_to, chosen, sort, split)
    rows = rep.rows
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in f"{r.item_code} {r.item_name}".lower()]
        rep.total = sum((r.qty for r in rows), services.ZERO)
        rep.col_totals = [sum((r.cells[i] for r in rows), services.ZERO) for i in range(len(rep.columns))]
        for r in rows:
            r.share = float(r.qty / rep.total * 100) if rep.total else 0.0
    # 품종 목록: 품목 마스터에서 이름 붙인 것 + 실적에만 있는 것, 품종 없음은 맨 끝
    names = list(rep.kind_names)
    names += sorted(k for k in rep.kind_counts if k not in names and k != services.NO_KIND)
    if services.NO_KIND in rep.kind_counts:
        names.append(services.NO_KIND)
    kinds = [{"name": k, "count": rep.kind_counts.get(k, 0), "on": k in chosen} for k in names]

    def without(k):
        qs = g.copy()
        qs.setlist("kind", [x for x in chosen if x != k])
        qs.pop("p", None)
        qs["date_from"], qs["date_to"] = d_from.isoformat(), d_to.isoformat()
        return "?" + qs.urlencode()

    keep = g.copy()
    for k in ("p", "date_from", "date_to"):
        keep.pop(k, None)
    for i, r in enumerate(rows, start=1):
        r.no = i
    top = max(rows, key=lambda r: r.qty) if rows else None
    group_rows = []
    if sort == "kind":
        gi = {name: (n, qty) for name, n, qty in rep.groups}
        prev = None
        for r in rows:
            if r.group != prev:
                prev = r.group
                mine = [x for x in rows if x.group == prev]
                group_rows.append({"group": prev, "count": len(mine), "qty": sum((x.qty for x in mine), services.ZERO)})
            group_rows.append({"row": r})
    else:
        group_rows = [{"row": r} for r in rows]
    return {
        "rep": rep, "rows": rows, "top": top, "entries": group_rows, "date_from": d_from, "date_to": d_to, "preset": preset,
        "presets": PRESETS, "split": split, "splits": services.SPLITS, "sort": sort, "sorts": services.SORTS,
        "kinds": kinds, "chosen": [{"name": k, "remove": without(k)} for k in chosen], "q": q,
        "keep_qs": keep.urlencode(), "days": (d_to - d_from).days + 1,
        "colspan": 7 + len(rep.columns), "export_qs": g.urlencode(),
    }


@role_required(Role.PURCHASER, Role.ADMIN, Role.PRODUCTION)
def results(request):
    return render(request, "production/results.html", _results(request))


@role_required(Role.PURCHASER, Role.ADMIN, Role.PRODUCTION)
def results_export(request):
    """지금 화면(기간·품종·나눠 보기·정렬·품목 검색)과 같은 표를 엑셀로."""
    from io import BytesIO

    from django.http import HttpResponse
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    from accounts.utils import log_activity

    ctx = _results(request)
    rep, rows = ctx["rep"], ctx["rows"]
    bold, head_fill = Font(bold=True), PatternFill("solid", fgColor="F4F6F9")
    group_fill = PatternFill("solid", fgColor="EEF3FB")
    wb = Workbook()
    ws = wb.active
    ws.title = "생산실적"
    kinds = ", ".join(c["name"] for c in ctx["chosen"]) or "전체"
    ws.append([f"생산실적 {ctx['date_from']:%Y-%m-%d} ~ {ctx['date_to']:%Y-%m-%d}", f"품종: {kinds}",
               f"출처: {rep.source_label}" if rep.source_label else ""])
    ws["A1"].font = bold
    head = ["No", "품종", "다른 품종", "품목코드", "품목명", *[label for _, label in rep.columns], "생산수량", "단위", "비율(%)"]
    ws.append(head)
    for c in ws[2]:
        c.font, c.fill = bold, head_fill
    width = len(head)
    for e in ctx["entries"]:
        if "group" in e:
            ws.append([None, e["group"], None, None, f"{e['count']}개 품목", *([None] * len(rep.columns)), float(e["qty"])])
            for c in ws[ws.max_row][:width]:
                c.font, c.fill = bold, group_fill
            continue
        r = e["row"]
        ws.append([r.no, r.group, ", ".join(k for k in r.kinds if k != r.group), r.item_code, r.item_name,
                   *[float(v) for v in r.cells], float(r.qty), r.unit, round(r.share, 1)])
    if rows:
        ws.append(["합계", None, None, None, None, *[float(v) for v in rep.col_totals], float(rep.total), None, 100])
        for c in ws[ws.max_row][:width]:
            c.font = bold
    for n, w in enumerate([6, 16, 16, 14, 36, *([10] * len(rep.columns)), 12, 7, 9], start=1):
        ws.column_dimensions[ws.cell(row=2, column=n).column_letter].width = w
    ws.freeze_panes = "F3"
    buf = BytesIO()
    wb.save(buf)
    log_activity(request, "production_results_export", f"{ctx['date_from']}~{ctx['date_to']}", rows=len(rows), kinds=kinds)
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = (f'attachment; filename="production_{ctx["date_from"]:%Y%m%d}_{ctx["date_to"]:%Y%m%d}.xlsx"')
    return resp


def is_assembly(order) -> bool:
    """조립 오더인지: 완제품 품목 마스터 등록정보의 조립 칸(설정 SAP_ASSEMBLY_PROPERTY, 기본 64)이 체크된 품목."""
    return order.is_assembly


def _sequence(request):
    """미결 생산오더(조립 제외)를 조립가능과 같은 재고 배정 순서(긴급 → 우선 → 보통, 같은 단계는 납기순)로."""
    from mrp import assembly

    q = request.GET.get("q", "").strip()[:50]
    chosen = [k for k in dict.fromkeys(v.strip() for v in request.GET.getlist("kind")) if k]
    error, rows, kind_names = "", [], []
    try:
        loaded = assembly.load()
        kind_names = list(getattr(loaded, "kind_names", []))
        rows = [r for r in loaded if not is_assembly(r)]
    except Exception as exc:  # ERP 접속 오류 등
        error = f"ERP에서 생산오더를 읽지 못했습니다: {type(exc).__name__}"
    rows.sort(key=lambda r: r.seq)
    today = timezone.localdate()
    for i, r in enumerate(rows, start=1):
        r.no = i
        r.signal = r.due_signal(today)
        r.days_left = (r.due - today).days if r.due else None
    total = len(rows)
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in " ".join([str(r.doc_num), r.item_code, r.item_name, r.vendor_name, *r.kinds]).lower()]
    # 품종: 생산실적과 같은 여러 개 고르기. 고른 품종 중 하나라도 켜진 오더
    kcounts = {}
    for r in rows:
        for k in r.kinds or [assembly.NO_KIND]:
            kcounts[k] = kcounts.get(k, 0) + 1
    names = kind_names + sorted(k for k in kcounts if k not in kind_names and k != assembly.NO_KIND)
    if assembly.NO_KIND in kcounts:
        names.append(assembly.NO_KIND)
    kinds = [{"name": k, "count": kcounts.get(k, 0), "on": k in chosen} for k in names]
    if chosen:
        rows = [r for r in rows if any(k in chosen for k in (r.kinds or [assembly.NO_KIND]))]

    def without(k):
        qs = request.GET.copy()
        qs.setlist("kind", [x for x in chosen if x != k])
        return "?" + qs.urlencode()
    counts = {s: sum(1 for r in rows if r.state == s) for s, _ in assembly.STATES}
    state = request.GET.get("state", "")
    if state not in counts:
        state = ""
    shown = len(rows)
    if state:
        rows = [r for r in rows if r.state == state]

    def link(s):
        qs = request.GET.copy()
        qs.pop("state", None)
        if s and s != state:  # 고른 상태를 다시 누르면 풂
            qs["state"] = s
        return "?" + qs.urlencode() if qs else "?"
    return {
        "rows": rows, "total": total, "shown": shown, "q": q, "kinds": kinds,
        "chosen": [{"name": k, "remove": without(k)} for k in chosen], "error": error, "state": state, "all_link": link(""),
        "states": [{"key": s, "label": label, "count": counts[s], "on": s == state, "link": link(s)} for s, label in assembly.STATES],
        "due_labels": assembly.DUE_LABELS, "export_qs": request.GET.urlencode(),
    }


@role_required(Role.PURCHASER, Role.ADMIN, Role.PRODUCTION)
def sequence(request):
    return render(request, "production/sequence.html", _sequence(request))


STATE_LABELS = {"ready": "바로 가능", "partial": "일부 가능"}


@role_required(Role.PURCHASER, Role.ADMIN, Role.PRODUCTION)
def sequence_export(request):
    """가공생산순서 엑셀: 순서 시트 + 오더별 부족 자재 시트 (찾기 반영)."""
    from io import BytesIO

    from django.contrib import messages
    from django.http import HttpResponse
    from django.shortcuts import redirect
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    from accounts.utils import log_activity

    ctx = _sequence(request)
    if ctx["error"]:
        messages.error(request, ctx["error"])
        return redirect("production:sequence")
    rows = ctx["rows"]
    bold, head_fill = Font(bold=True), PatternFill("solid", fgColor="F4F6F9")
    fills = {1: PatternFill("solid", fgColor="FDECEC"), 2: PatternFill("solid", fgColor="FFF6E0")}

    def sheet(ws, head, widths):
        ws.append(head)
        for c in ws[1]:
            c.font, c.fill = bold, head_fill
        for n, w in enumerate(widths, start=1):
            ws.column_dimensions[ws.cell(row=1, column=n).column_letter].width = w
        ws.freeze_panes = "A2"

    def num(v):
        return float(v) if v is not None else None

    wb = Workbook()
    ws = wb.active
    ws.title = "가공생산순서"
    sheet(ws, ["순서", "우선순위", "생산오더", "품목코드", "품목명", "품종", "업체", "납기", "남은 날", "남은 수량",
               "지금 재고로 생산 가능", "자재", "부족 자재 수"], [7, 9, 11, 14, 36, 18, 20, 11, 9, 11, 12, 10, 10])
    today = timezone.localdate()
    for r in rows:
        ws.append([r.no, r.priority_label, r.doc_num, r.item_code, r.item_name, ", ".join(r.kinds), r.vendor_name, r.due,
                   r.days_left, num(r.remaining), num(r.max_qty), STATE_LABELS.get(r.state, "불가능"), len(r.shortages)])
        ws.cell(row=ws.max_row, column=8).number_format = "yyyy-mm-dd"
        if r.priority in fills:
            for c in ws[ws.max_row]:
                c.fill = fills[r.priority]
    ws2 = wb.create_sheet("부족 자재")
    sheet(ws2, ["순서", "생산오더", "품목코드", "자재코드", "자재명", "조달", "단위", "개당 소요", "필요", "배정 가능", "부족",
                "재고", "약정", "발주"], [7, 11, 14, 14, 36, 7, 7, 10, 10, 10, 10, 10, 10, 10])
    for r in rows:
        for m in r.shortages:
            ws2.append([r.no, r.doc_num, r.item_code, m.item_code, m.item_name, "생산" if m.make else "구매", m.unit,
                        num(m.per_unit), num(m.need), num(m.available), num(m.short), num(m.on_hand), num(m.committed),
                        num(m.on_order)])
    buf = BytesIO()
    wb.save(buf)
    log_activity(request, "production_sequence_export", ctx["q"], rows=len(rows))
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="production_sequence_{today:%Y%m%d}.xlsx"'
    return resp


@role_required(Role.PURCHASER, Role.ADMIN, Role.PRODUCTION)
def order_check(request):
    """ERP 릴리즈 생산오더와 MES 작업지시 비교 결과. '지금 다시 확인'은 바로 다시 읽음."""
    from django.conf import settings
    from django.shortcuts import redirect

    from . import ordercheck

    if request.method == "POST":
        if ordercheck.enabled():
            ordercheck.run()
        return redirect("production:order_check")
    chk = ordercheck.latest() if ordercheck.enabled() else None
    sections = []
    if chk and not chk.error:
        sections = [
            ("ERP는 릴리즈인데 MES에 작업지시가 없음", "MES로 넘어가지 않았거나 MES에서 지운 오더", chk.missing_in_mes),
            ("ERP는 릴리즈인데 MES는 완료", f"MES 작업지시 상태가 완료({settings.MES_WO_DONE_STATUS})인데 ERP 오더는 아직 릴리즈", chk.done_in_mes),
            ("MES는 진행 중인데 ERP는 릴리즈가 아님", "ERP에서 종료·취소했거나 계획으로 되돌린 오더", chk.extra_in_mes),
            ("수량이 다름 (참고)", "ERP 계획수량과 MES 지시수량이 다른 오더. 불일치 표시에는 넣지 않음", chk.qty_diff),
        ]
    return render(request, "production/order_check.html", {
        "chk": chk, "enabled": ordercheck.enabled(), "sections": sections, "done_status": settings.MES_WO_DONE_STATUS,
    })
