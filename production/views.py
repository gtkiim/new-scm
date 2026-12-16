"""생산 메뉴: 생산실적(기간·품종별 품목 생산수량), 생산순서(준비 중)."""

from datetime import date, timedelta

from django.shortcuts import render
from django.utils import timezone

from accounts.models import Role
from accounts.permissions import role_required
from analysis.services import preset_period

from . import services

PRESETS = [("today", "오늘"), ("this_week", "이번 주"), ("this_month", "이번 달"), ("last_month", "지난 달"),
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


@role_required(Role.PURCHASER, Role.ADMIN)
def results(request):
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
    return render(request, "production/results.html", {
        "rep": rep, "rows": rows, "top": top, "entries": group_rows, "date_from": d_from, "date_to": d_to, "preset": preset,
        "presets": PRESETS, "split": split, "splits": services.SPLITS, "sort": sort, "sorts": services.SORTS,
        "kinds": kinds, "chosen": [{"name": k, "remove": without(k)} for k in chosen], "q": q,
        "keep_qs": keep.urlencode(), "days": (d_to - d_from).days + 1,
        "colspan": 7 + len(rep.columns),
    })


def is_assembly(order) -> bool:
    """조립 오더인지: 완제품 품목 마스터 등록정보의 조립 칸(설정 SAP_ASSEMBLY_PROPERTY, 기본 64)이 체크된 품목."""
    return order.is_assembly


@role_required(Role.PURCHASER, Role.ADMIN)
def sequence(request):
    """미결 생산오더(조립 제외)를 조립가능과 같은 재고 배정 순서(긴급 → 우선 → 보통, 같은 단계는 납기순)로."""
    from mrp import assembly

    q = request.GET.get("q", "").strip()[:50]
    error, rows = "", []
    try:
        rows = [r for r in assembly.load() if not is_assembly(r)]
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
    counts = {s: sum(1 for r in rows if r.state == s) for s, _ in assembly.STATES}
    return render(request, "production/sequence.html", {
        "rows": rows, "total": total, "q": q, "error": error, "states": [(s, label, counts[s]) for s, label in assembly.STATES],
        "due_labels": assembly.DUE_LABELS,
    })
