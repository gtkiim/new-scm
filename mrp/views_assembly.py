"""조립가능 화면 (/mrp/assembly/): 미결 생산오더별 지금 재고로 만들 수 있는 수량과 부족 자재."""

from django.contrib import messages
from django.utils import timezone
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from accounts.utils import log_activity

from . import assembly
from .models import AssemblyPriority

SORTS = [("kind", "품종별"), ("due", "납기순"), ("seq", "재고 배정 순서"), ("doc", "생산오더 번호순")]
SORT_KEYS = {
    "due": lambda r: (r.due is None, r.due, r.doc_num),
    "seq": lambda r: r.seq,
    "doc": lambda r: r.doc_num,
}


def _kind_key(r):
    return (r.group == assembly.NO_KIND, r.group, r.due is None, r.due, r.doc_num)


def _bands(rows, sort, today, kind=""):
    key = _kind_key if sort == "kind" else SORT_KEYS[sort]
    for r in rows:
        r.group = kind or r.kind  # 품종을 골랐으면 그 품종으로, 아니면 대표 품종으로 묶음
        r.other_kinds = [k for k in r.kinds if k != r.group]
        r.signal = r.due_signal(today)
        r.days_left = (r.due - today).days if r.due else None
    bands = []
    for state, label in assembly.STATES:
        items = sorted((r for r in rows if r.state == state), key=key)
        entries, prev = [], None
        for r in items:
            if sort == "kind" and r.group != prev:
                prev = r.group
                mine = [x for x in items if x.group == prev]
                signals = [(s, sum(1 for x in mine if x.signal == s)) for s in ("red", "yellow", "green")]
                entries.append({"group": prev, "count": len(mine), "signals": [(s, n) for s, n in signals if n]})
            r.span = 1 if state == assembly.READY else max(1, len(r.shortages))
            entries.append({"order": r})
        n_rows = sum(e["order"].span if "order" in e else 1 for e in entries) or 1
        bands.append({"state": state, "label": label, "count": len(items), "entries": entries, "rowspan": n_rows + 1})
    return bands


@role_required(Role.PURCHASER, Role.ADMIN)
def assembly_list(request):
    sort = request.GET.get("sort", "kind")
    if sort not in dict(SORTS):
        sort = "kind"
    kind = request.GET.get("kind", "")
    q = request.GET.get("q", "").strip()
    error, rows = None, []
    try:
        rows = assembly.load()
    except Exception as exc:  # ERP 접속 오류 등
        error = f"ERP에서 생산오더를 읽지 못했습니다: {type(exc).__name__}"
    counts = {}
    for r in rows:
        for k in r.kinds or [assembly.NO_KIND]:
            counts[k] = counts.get(k, 0) + 1
    base = request.GET.copy()
    base.pop("kind", None)
    kinds = []
    # 품목 마스터 등록정보 이름을 모두(번호 순) 보이고, 미결 오더가 없는 품종은 0으로
    names = list(getattr(rows, "kind_names", []))
    names += sorted(k for k in counts if k not in names and k != assembly.NO_KIND)
    if assembly.NO_KIND in counts:
        names.append(assembly.NO_KIND)
    for k in names:
        qs = base.copy()
        qs["kind"] = k
        kinds.append({"name": k, "count": counts.get(k, 0), "url": "?" + qs.urlencode()})
    shown = [r for r in rows if not kind or kind in (r.kinds or [assembly.NO_KIND])]
    # 품종별로 볼 때는 품종 없는 오더를 숨김. "모두 보기"(all=1)를 누르면 다 보임
    show_all = request.GET.get("all") == "1"
    hidden_no_kind = 0
    if sort == "kind" and not kind and not show_all:
        hidden_no_kind = sum(1 for r in shown if not r.kinds)
        shown = [r for r in shown if r.kinds]
    toggle = request.GET.copy()
    toggle.pop("all", None)
    if not show_all:
        toggle["all"] = "1"
    if q:
        ql = q.lower()
        shown = [r for r in shown if ql in " ".join(
            [str(r.doc_num), r.item_code, r.item_name, r.vendor_name, r.vendor_code, *r.kinds]
            + [f"{s.item_code} {s.item_name}" for s in r.shortages]).lower()]
    return render(request, "mrp/assembly.html", {
        "bands": _bands(shown, sort, timezone.localdate(), kind), "due_labels": assembly.DUE_LABELS, "sorts": SORTS, "priority_choices": assembly.PRIORITY_CHOICES, "sort": sort, "kinds": kinds, "kind": kind, "all_kinds_url": "?" + base.urlencode(), "total_all": len(rows), "q": q,
        "show_all": show_all, "hidden_no_kind": hidden_no_kind, "toggle_all_url": "?" + toggle.urlencode(),
        "error": error, "total": len(shown), "has_priority": any(r.priority for r in rows),
        "next": request.get_full_path(),
    })


def _back(request):
    nxt = request.POST.get("next", "")
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect("mrp:asm_list")


@require_POST
@role_required(Role.PURCHASER, Role.ADMIN)
def assembly_priority(request):
    doc = request.POST.get("doc_num", "").strip()
    value = request.POST.get("priority", "").strip()
    if not doc.isdigit():
        messages.error(request, "생산오더번호가 올바르지 않습니다.")
        return _back(request)
    doc_num = int(doc)
    if value in ("", "0"):  # 보통
        AssemblyPriority.objects.filter(doc_num=doc_num).delete()
        log_activity(request, "assembly_priority", doc_num, priority=None)
    elif value.isdigit() and int(value) in assembly.PRIORITY_LABELS:
        AssemblyPriority.objects.update_or_create(doc_num=doc_num, defaults={"priority": int(value), "updated_by": request.user})
        log_activity(request, "assembly_priority", doc_num, priority=assembly.PRIORITY_LABELS[int(value)])
    else:
        messages.error(request, "납기 우선순위는 긴급, 우선, 보통 중에서 골라 주세요.")
    return _back(request)


@require_POST
@role_required(Role.PURCHASER, Role.ADMIN)
def assembly_priority_clear(request):
    n, _ = AssemblyPriority.objects.all().delete()
    log_activity(request, "assembly_priority_clear", "", count=n)
    messages.success(request, "긴급·우선을 모두 보통으로 돌렸습니다. 이제 모든 오더가 납기순으로 재고를 받습니다.")
    return _back(request)


@role_required(Role.PURCHASER, Role.ADMIN)
def kind_list(request):
    """품종 리스트 (/mrp/assembly/kinds/): 품종(품목 등록정보)별로 등록된 품목."""
    q = request.GET.get("q", "").strip()
    selected = request.GET.get("kind", "")
    error, kinds = None, []
    try:
        kinds = assembly.load_kinds()
    except Exception as exc:  # ERP 접속 오류 등
        error = f"ERP에서 품목 마스터를 읽지 못했습니다: {type(exc).__name__}"
    for k in kinds:
        k["count"] = len(k["items"])
    current = next((k for k in kinds if str(k["num"]) == selected), None)
    if current is None:
        current = next((k for k in kinds if k["count"]), kinds[0] if kinds else None)
    items = list(current["items"]) if current else []
    if q:
        ql = q.lower()
        items = [i for i in items if ql in f"{i.item_code} {i.item_name}".lower()]
    for i in items:
        i.other_kinds = [n for n in i.kinds if not current or n != current["name"]]
    return render(request, "mrp/kinds.html", {
        "kinds": kinds, "current": current, "items": items, "q": q, "error": error,
    })
