from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.db.models import Count, F, Q
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import LoginEvent, Role, User
from accounts.permissions import role_required
from accounts.utils import log_activity
from accounts.views import locked_usernames
from orders import services
from orders.views import mark_urgency
from sap.models import PurchaseOrder, SyncRun, WorkOrder
from sap.sync import consecutive_failures, last_success, run_sync


def _last_login_info(user):
    """'지난 로그인' 안내: 직전 성공 로그인과 그 이후 실패 횟수."""
    successes = list(LoginEvent.objects.filter(user=user, kind=LoginEvent.Kind.SUCCESS).order_by("-at")[:2])
    if len(successes) < 2:
        return None
    current, previous = successes
    failed = LoginEvent.objects.filter(
        username=user.username, kind=LoginEvent.Kind.FAILED, at__gt=previous.at, at__lt=current.at
    ).count()
    return {"at": previous.at, "ip": previous.ip, "failed": failed}


def _po_cards(qs, today, purchaser=False):
    start, end = services.week_range(today)
    open_qs = qs.filter(status=PurchaseOrder.Status.OPEN)
    cards = [
        {"label": "긴급·우선 미결 발주", "value": services.urgency_filter(open_qs, "hot").count(), "f": "urgent", "tone": "bad"},
        {"label": "수락 대기 발주", "value": services.confirm_state_filter(qs, "todo").count(), "f": "todo", "tone": "warn"},
        {"label": "이번 주 납기", "value": open_qs.filter(doc_due_date__range=(start, end)).count(), "f": "due_week"},
        {"label": "납기 지난 미납", "value": open_qs.filter(doc_due_date__lt=today, lines__open_qty__gt=0).distinct().count(),
         "f": "overdue", "tone": "bad"},
    ]
    if purchaser:
        cards.append({
            "label": f"{settings.UNCONFIRMED_ALERT_DAYS}일 넘게 수락 안 된 발주",
            "value": services.confirm_state_filter(qs, "todo").filter(
                doc_date__lte=today - timedelta(days=settings.UNCONFIRMED_ALERT_DAYS)).count(),
            "f": "stale", "tone": "bad",
        })
        cards.append({
            "label": "외주업체가 거부한 발주",
            "value": services.confirm_state_filter(open_qs, "rejected").count(),
            "f": "", "q": "confirm=rejected", "tone": "bad",
        })
    else:
        cards.append({"label": "최근 7일 새 발주", "value": qs.filter(doc_date__gte=today - timedelta(days=7)).count(), "f": "new7"})
    return cards


@login_required
def home(request):
    from mobile.views import wants_mobile
    if wants_mobile(request) and request.user.role in (Role.VENDOR, Role.PURCHASER):
        return redirect("m:home")
    user = request.user
    today = timezone.localdate()
    ctx = {"last_login": _last_login_info(user), "today": today}

    if user.role in (Role.VENDOR, Role.PURCHASER, Role.PRODUCTION):
        qs = services.scoped_orders(user)
        ctx["po_cards"] = _po_cards(qs, today, purchaser=user.sees_all_partners)
        if user.sees_all_partners:
            todo = services.confirm_state_filter(qs, "todo")
            ctx["by_partner"] = (
                todo.values("partner_id", "partner__card_name").annotate(n=Count("doc_entry")).order_by("-n")[:15]
            )
        else:
            recent = services.with_urgency(services.with_confirm_state(services.confirm_state_filter(qs, "todo")))
            ctx["recent"] = [mark_urgency(po) for po in recent.order_by(F("urgency_level").asc(nulls_last=True), "doc_due_date")[:8]]

    if user.role in (Role.VENDOR, Role.PURCHASER, Role.PRODUCTION):
        wo = WorkOrder.objects.all()
        if user.is_vendor:
            wo = wo.filter(partner_id__in=user.partner_codes)
        # 외주업체 중 작업지시를 받은 적이 없는 곳은 작업지시 카드를 숨김
        ctx["show_wo"] = user.sees_all_partners or wo.exists()
        active = wo.filter(status__in=[WorkOrder.Status.PLANNED, WorkOrder.Status.RELEASED])
        start, end = services.week_range(today)
        ctx["wo_cards"] = [
            {"label": "진행 중 작업지시", "value": active.count(), "f": "active"},
            {"label": "이번 주 납기", "value": active.filter(due_date__range=(start, end)).count(), "f": "due_week"},
            {"label": "납기 지난 작업지시", "value": active.filter(due_date__lt=today).count(), "f": "overdue", "tone": "bad"},
        ]

    if user.role in (Role.VENDOR, Role.PURCHASER, Role.PRODUCTION):
        from deliveries.models import Delivery
        from deliveries.services import scoped_deliveries

        pending = scoped_deliveries(user).filter(status=Delivery.Status.SUBMITTED)
        if user.sees_all_partners or scoped_deliveries(user).exists():
            yday = (today - timedelta(days=1)).isoformat()
            ctx["dn_cards"] = [
                {"label": "오늘 입고 예정 납품서", "value": pending.filter(arrival_date=today).count(),
                 "url": f"?status=submitted&date_from={today.isoformat()}&date_to={today.isoformat()}", "tone": "warn"},
                {"label": "입고 예정일 지난 납품서", "value": pending.filter(arrival_date__lt=today).count(),
                 "url": f"?status=submitted&date_to={yday}", "tone": "bad"},
                {"label": "납품 예정 전체", "value": pending.count(), "url": "?status=submitted"},
            ]

    if user.role in (Role.VENDOR, Role.PURCHASER, Role.PRODUCTION):
        from quotes import services as qs_
        from quotes.models import Rfq, RfqVendor

        if user.sees_all_partners:
            open_rfqs = Rfq.objects.filter(status=Rfq.Status.OPEN)
            ctx["rfq_cards"] = [
                {"label": "회신 기다리는 견적문의", "value": open_rfqs.filter(qs_.waiting_vendor_exists()).count(),
                 "url": "?status=open&f=waiting"},
                {"label": "회신 기한 지난 견적문의", "value": qs_.overdue_filter(Rfq.objects.all()).count(),
                 "url": "?status=open&f=overdue", "tone": "bad"},
            ]
        else:
            mine = RfqVendor.objects.filter(partner_id__in=user.partner_codes)
            if mine.exists():
                waiting = mine.filter(rfq__status=Rfq.Status.OPEN, status=RfqVendor.Status.WAITING)
                ctx["rfq_cards"] = [
                    {"label": "회신할 견적문의", "value": waiting.count(), "url": "?status=open&f=waiting", "tone": "warn"},
                    {"label": "독촉 받은 견적문의", "value": waiting.filter(reminder_count__gt=0).count(),
                     "url": "?status=open&f=reminded", "tone": "bad"},
                    {"label": "회신 기한 지남", "value": waiting.filter(rfq__reply_due__lt=today).count(),
                     "url": "?status=open&f=overdue", "tone": "bad"},
                ]

    if user.role in (Role.VENDOR, Role.PURCHASER, Role.PRODUCTION):
        from quality import services as qsvc

        ncrs = qsvc.scoped_ncrs(user)
        if user.sees_all_partners or ncrs.exists():
            n = qsvc.counts(user)
            if user.sees_all_partners:
                ctx["ncr_cards"] = [
                    {"label": "회신 받은 NCR (확인 필요)", "value": n["replied"], "url": "?tab=replied", "tone": "warn"},
                    {"label": "반품 처리 중 NCR", "value": n["returning"], "url": "?tab=returning", "tone": "warn"},
                    {"label": "회신 기한 지난 NCR", "value": n["overdue"], "url": "?tab=overdue", "tone": "bad"},
                ]
            else:
                ctx["ncr_cards"] = [
                    {"label": "회신할 NCR", "value": n["waiting"], "url": "?tab=waiting", "tone": "warn"},
                    {"label": "회신 기한 지난 NCR", "value": n["overdue"], "url": "?tab=overdue", "tone": "bad"},
                    {"label": "반품 처리 중 NCR", "value": n["returning"], "url": "?tab=returning"},
                ]

    if user.is_scm_admin:
        start_of_day = timezone.make_aware(timezone.datetime.combine(today, timezone.datetime.min.time()))
        last = last_success()
        fails = consecutive_failures()
        ctx["admin_cards"] = [
            {"label": "오늘 로그인", "value": LoginEvent.objects.filter(kind="success", at__gte=start_of_day).count(),
             "url": "accounts:login_history"},
            {"label": "오늘 로그인 실패", "value": LoginEvent.objects.filter(kind="failed", at__gte=start_of_day).count(),
             "url": "accounts:login_history", "tone": "warn"},
            {"label": "잠긴 계정", "value": len(locked_usernames()), "url": "accounts:user_list", "tone": "bad"},
            {"label": "비밀번호 변경 대기 계정", "value": User.objects.filter(is_active=True, must_change_password=True).count(),
             "url": "accounts:user_list"},
        ]
        ctx["sync"] = {"last": last, "fails": fails, "alert": fails >= settings.SAP_SYNC_ALERT_FAILURES}
    return render(request, "dashboard/home.html", ctx)


@role_required(Role.ADMIN)
def sync_status(request):
    runs = SyncRun.objects.all()[:50]
    return render(request, "dashboard/sync_status.html", {
        "runs": runs, "fails": consecutive_failures(), "source": settings.SAP_SOURCE,
        "interval": settings.SAP_SYNC_INTERVAL_SECONDS // 60,
    })


@require_POST
@role_required(Role.ADMIN)
def sync_now(request):
    run = run_sync(full=bool(request.POST.get("full")))
    log_activity(request, "sync_now", "데이터 동기화", success=run.success)
    if run.success:
        messages.success(request, "동기화를 마쳤습니다.")
    else:
        messages.error(request, f"동기화 실패: {run.error}")
    return redirect("dashboard:sync_status")


def healthz(request):
    try:
        with connection.cursor() as c:
            c.execute("SELECT 1")
        return JsonResponse({"ok": True})
    except Exception:
        return JsonResponse({"ok": False}, status=503)
