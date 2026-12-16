"""휴대폰·휴대용 단말기 화면 (/m/).

PC 화면과 같은 서비스 함수를 쓰고, 화면만 작게 나눈다. SAP에는 아무것도 쓰지 않는다.
- 외주업체: 발주 확인·수락·거부, 납품서 조회, 시정조치(NCR) 확인·회신
- 구매담당: 발주·납품서 조회, 납품서 번호로 찾아 내용 확인 → 입고 확인, NCR 진행 확인 (반품 처리 기록은 PC 화면)
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import F
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Role
from accounts.permissions import role_required
from deliveries import services as dsvc
from deliveries.models import Delivery
from orders import services as osvc
from orders.views import mark_urgency, row_state
from sap.models import PurchaseOrder

PC_COOKIE = "scm_pc"
MOBILE_UA = ("iphone", "android", "mobile", "ipod", "windows ce", "symbian", "blackberry")


def wants_mobile(request):
    """휴대폰·단말기 브라우저인데 'PC 화면으로'를 고르지 않았으면 True."""
    if request.COOKIES.get(PC_COOKIE) == "1":
        return False
    ua = request.META.get("HTTP_USER_AGENT", "").lower()
    return any(k in ua for k in MOBILE_UA) and "ipad" not in ua


def use_pc(request):
    """PC 화면으로 전환(쿠키). ?m=1 이면 다시 모바일로."""
    if request.GET.get("m") == "1":
        resp = redirect("m:home")
        resp.delete_cookie(PC_COOKIE)
    else:
        resp = redirect("dashboard:home")
        resp.set_cookie(PC_COOKIE, "1", max_age=60 * 60 * 24 * 365, samesite="Lax")
    return resp


def _po(request, doc_entry):
    po = osvc.with_confirm_state(osvc.scoped_orders(request.user)).filter(doc_entry=doc_entry).first()
    if po is None:
        raise Http404
    return po


def _dn(request, number):
    d = dsvc.scoped_deliveries(request.user).filter(number=number.strip().upper()).first()
    if d is None:
        raise Http404
    return d


@role_required(Role.PURCHASER, Role.VENDOR)
def home(request):
    user = request.user
    pos = osvc.scoped_orders(user)
    dns = dsvc.scoped_deliveries(user)
    today = timezone.localdate()
    hot = osvc.urgency_filter(pos.filter(status=PurchaseOrder.Status.OPEN), "hot").count()
    cards = [
        ("수락 대기 발주", osvc.confirm_state_filter(pos, "new").count(), "m:po_list", "f=new", "warn"),
        ("변경되어 재수락 필요", osvc.confirm_state_filter(pos, "needs_reconfirm").filter(status=PurchaseOrder.Status.OPEN).count(), "m:po_list", "f=changed", "bad"),
        ("오늘 입고 예정 납품서", dns.filter(status=Delivery.Status.SUBMITTED, arrival_date=today).count(), "m:dn_list", "f=today", "warn"),
        ("입고 대기 납품서", dns.filter(status=Delivery.Status.SUBMITTED).count(), "m:dn_list", "f=open", ""),
    ]
    from quality import services as qsvc

    n = qsvc.counts(user)
    if user.is_vendor and (n["waiting"] or qsvc.scoped_ncrs(user).exists()):
        cards.append(("회신할 시정조치(NCR)", n["waiting"], "m:ncr_list", "f=waiting", "bad"))
    elif user.is_purchaser:
        cards.append(("회신 받은 NCR", n["replied"], "m:ncr_list", "f=replied", "warn"))
    if hot:  # 긴급·우선 발주가 있을 때만 맨 앞에
        cards.insert(0, ("긴급·우선 미결 발주", hot, "m:po_list", "f=urgent", "bad"))
    return render(request, "mobile/home.html", {"cards": cards, "tab": "home"})


PO_FILTERS = [("urgent", "긴급·우선"), ("new", "수락 대기"), ("changed", "변경"), ("confirmed", "확정"), ("canceled", "취소"), ("all", "전체")]


@role_required(Role.PURCHASER, Role.VENDOR)
def po_list(request):
    f = request.GET.get("f") or "new"
    q = (request.GET.get("q") or "").strip()
    qs = osvc.with_urgency(osvc.with_confirm_state(osvc.scoped_orders(request.user)))
    if f == "urgent":
        qs = osvc.urgency_filter(qs, "hot").filter(status=PurchaseOrder.Status.OPEN)
    elif f == "new":
        qs = osvc.confirm_state_filter(qs, "new")
    elif f == "changed":
        qs = osvc.confirm_state_filter(qs, "needs_reconfirm").filter(status=PurchaseOrder.Status.OPEN)
    elif f == "confirmed":
        qs = osvc.confirm_state_filter(qs, "confirmed").filter(status=PurchaseOrder.Status.OPEN)
    elif f == "canceled":
        qs = qs.filter(status=PurchaseOrder.Status.CANCELED)
    if q:
        qs = qs.filter(doc_num=int(q)) if q.isdigit() else qs.filter(partner__card_name__icontains=q)
    # 긴급 → 우선 → 보통, 같은 긴급도 안에서는 최근 발주부터
    rows = list(qs.order_by(F("urgency_level").asc(nulls_last=True), "-doc_date", "-doc_num")[:50])
    for po in rows:
        po.state_label, po.state_tone = row_state(po)
        mark_urgency(po)
    return render(request, "mobile/po_list.html", {
        "rows": rows, "f": f, "q": q, "filters": PO_FILTERS, "tab": "po"})


@role_required(Role.PURCHASER, Role.VENDOR)
def po_detail(request, doc_entry):
    po = _po(request, doc_entry)
    po.state_label, po.state_tone = row_state(po)
    po.urgency_level = osvc.urgency_of(po)
    mark_urgency(po)
    return render(request, "mobile/po_detail.html", {
        "po": po, "lines": po.lines.all(), "tab": "po",
        "can_confirm": osvc.can_confirm(request.user, po),
        "can_reject": osvc.can_reject(request.user, po),
    })


@require_POST
@role_required(Role.VENDOR)
def po_accept(request, doc_entry):
    po = _po(request, doc_entry)
    if not osvc.can_confirm(request.user, po):
        raise PermissionDenied
    osvc.confirm(request, po)
    messages.success(request, f"발주 {po.doc_num}을(를) 수락했습니다.")
    return redirect("m:po_detail", doc_entry)


@require_POST
@role_required(Role.VENDOR)
def po_reject(request, doc_entry):
    po = _po(request, doc_entry)
    reason = (request.POST.get("reason") or "").strip()
    if not reason:
        messages.error(request, "거부 사유를 적어 주세요.")
        return redirect("m:po_detail", doc_entry)
    if not osvc.can_reject(request.user, po):
        raise PermissionDenied
    osvc.reject(request, po, reason)
    messages.success(request, f"발주 {po.doc_num}을(를) 거부했습니다.")
    return redirect("m:po_detail", doc_entry)


DN_FILTERS = [("open", "입고 대기"), ("today", "오늘 입고 예정"), ("received", "입고 완료"), ("all", "전체")]


@role_required(Role.PURCHASER, Role.VENDOR)
def dn_list(request):
    f = request.GET.get("f") or "open"
    q = (request.GET.get("q") or "").strip()
    qs = dsvc.scoped_deliveries(request.user)
    if f in ("open", "today"):
        qs = qs.filter(status=Delivery.Status.SUBMITTED)
        if f == "today":
            qs = qs.filter(arrival_date=timezone.localdate())
    elif f == "received":
        qs = qs.filter(status=Delivery.Status.RECEIVED)
    if q:
        qs = qs.filter(number__icontains=q) | qs.filter(partner__card_name__icontains=q)
    rows = list(qs.prefetch_related("lines").order_by("-created_at")[:50])
    return render(request, "mobile/dn_list.html", {
        "rows": rows, "f": f, "q": q, "filters": DN_FILTERS, "tab": "dn"})


@role_required(Role.PURCHASER, Role.VENDOR)
def dn_detail(request, number):
    d = _dn(request, number)
    lines = list(d.lines.all())
    return render(request, "mobile/dn_detail.html", {
        "d": d, "lines": lines, "tab": "dn",
        "total_qty": sum(l.quantity for l in lines),
        "total_pkg": sum(l.package_qty or 0 for l in lines),
        "can_receive": dsvc.can_receive(request.user, d),
        "canceled_pos": dsvc.canceled_po_nums(d) if d.status == Delivery.Status.SUBMITTED else [],
    })


@require_POST
@role_required(Role.PURCHASER)
def dn_receive(request, number):
    d = _dn(request, number)
    if not dsvc.can_receive(request.user, d):
        messages.error(request, "입고 확인을 할 수 없는 납품서입니다.")
    else:
        dsvc.receive(request, d, (request.POST.get("note") or "").strip())
        messages.success(request, f"{d.number} 입고 확인을 했습니다.")
    return redirect("m:dn_detail", d.number)


NCR_FILTERS = [("open", "진행 중"), ("waiting", "회신 대기"), ("replied", "회신 받음"), ("returning", "반품 처리 중"),
               ("closed", "종결"), ("all", "전체")]


def _ncr(request, pk):
    from quality.services import scoped_ncrs

    ncr = scoped_ncrs(request.user).filter(pk=pk).first()
    if ncr is None:
        raise Http404
    return ncr


@role_required(Role.PURCHASER, Role.VENDOR)
def ncr_list(request):
    from quality.services import filter_tab, scoped_ncrs

    f = request.GET.get("f") or "open"
    if f not in dict(NCR_FILTERS):
        f = "open"
    q = (request.GET.get("q") or "").strip()
    qs = filter_tab(scoped_ncrs(request.user), f)
    if q:
        qs = qs.filter(number__icontains=q) | qs.filter(item_name__icontains=q) | qs.filter(partner__card_name__icontains=q)
    rows = list(qs.order_by("-created_at")[:50])
    return render(request, "mobile/ncr_list.html", {
        "rows": rows, "f": f, "q": q, "filters": NCR_FILTERS, "tab": "ncr", "today": timezone.localdate()})


@role_required(Role.PURCHASER, Role.VENDOR)
def ncr_detail(request, pk):
    from quality.forms import ReplyForm
    from quality.views import _save_files
    from quality.models import Ncr, NcrFile
    from notify import alerts
    from accounts.utils import log_activity

    ncr = _ncr(request, pk)
    user = request.user
    form = None
    if user.is_vendor:
        if ncr.first_viewed_at is None:
            ncr.first_viewed_at = timezone.now()
            ncr.save(update_fields=["first_viewed_at"])
        if not ncr.is_locked:
            form = ReplyForm(request.POST or None, request.FILES or None, instance=ncr)
            if request.method == "POST" and form.is_valid():
                ncr = form.save(commit=False)
                ncr.status = Ncr.Status.REPLIED
                ncr.replied_by, ncr.replied_at = user, timezone.now()
                ncr.save()
                _save_files(ncr, form.cleaned_data["files"], user, NcrFile.Kind.REPLY)
                log_activity(request, "ncr_reply", ncr.number, via="mobile")
                alerts.ncr_replied(ncr)
                messages.success(request, "회신을 보냈습니다.")
                return redirect("m:ncr_detail", ncr.pk)
    elif request.method == "POST":
        raise PermissionDenied
    files = list(ncr.files.all())
    return render(request, "mobile/ncr_detail.html", {
        "ncr": ncr, "form": form, "tab": "ncr", "steps": ncr.steps(), "today": timezone.localdate(),
        "defect_files": [f for f in files if f.kind == "defect"], "reply_files": [f for f in files if f.kind == "reply"],
    })
