from datetime import timedelta

from axes.models import AccessAttempt
from axes.utils import reset as axes_reset
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import LoginForm, SetOwnPasswordForm, UserForm, temp_password
from .models import ActivityLog, LoginEvent, Role, User
from .permissions import role_required
from .utils import log_activity


class LoginView(auth_views.LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True


@login_required
def password_change(request):
    form = SetOwnPasswordForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        log_activity(request, "password_change", user.username)
        messages.success(request, "비밀번호를 바꿨습니다.")
        return redirect("dashboard:home")
    reason = None
    if request.user.must_change_password:
        reason = "처음 로그인했거나 관리자가 비밀번호를 초기화했습니다. 새 비밀번호를 정해 주세요."
    elif request.user.password_expired():
        reason = f"비밀번호를 쓴 지 {settings.PASSWORD_MAX_AGE_DAYS}일이 지났습니다. 새 비밀번호로 바꿔 주세요."
    return render(request, "accounts/password_change.html", {"form": form, "reason": reason})


def locked_usernames():
    since = timezone.now() - settings.AXES_COOLOFF_TIME
    return set(
        AccessAttempt.objects.filter(failures_since_start__gte=settings.AXES_FAILURE_LIMIT, attempt_time__gte=since)
        .values_list("username", flat=True)
    )


# ── 시스템관리자: 사용자 관리 ─────────────────────────────────


@role_required(Role.ADMIN)
def user_list(request):
    qs = User.objects.prefetch_related("partners").order_by("role", "username")
    q = request.GET.get("q", "").strip()
    role = request.GET.get("role", "")
    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(display_name__icontains=q) | Q(partners__card_name__icontains=q)).distinct()
    if role:
        qs = qs.filter(role=role)
    return render(request, "accounts/user_list.html", {
        "users": qs, "locked": locked_usernames(), "q": q, "role": role, "roles": Role.choices,
    })


@role_required(Role.ADMIN)
def user_create(request):
    form = UserForm(request.POST or None, initial={"is_active": True})
    if request.method == "POST" and form.is_valid():
        user = form.save(commit=False)
        pw = temp_password()
        user.set_password(pw)
        user.must_change_password = True
        user.save()
        form.save_m2m()
        log_activity(request, "user_create", user.username, role=user.role, partners=user.partner_codes)
        return render(request, "accounts/temp_password.html", {"target": user, "password": pw, "created": True})
    return render(request, "accounts/user_form.html", {"form": form, "title": "계정 만들기"})


@role_required(Role.ADMIN)
def user_edit(request, pk):
    target = get_object_or_404(User, pk=pk)
    before = {"role": target.role, "partners": target.partner_codes, "is_active": target.is_active}
    form = UserForm(request.POST or None, instance=target)
    if request.method == "POST" and form.is_valid():
        if target == request.user and (not form.cleaned_data["is_active"] or form.cleaned_data["role"] != Role.ADMIN):
            form.add_error(None, "자기 계정의 관리자 권한이나 사용 여부는 바꿀 수 없습니다.")
        else:
            user = form.save()
            user.refresh_from_db()
            after = {"role": user.role, "partners": list(user.partners.values_list("card_code", flat=True)), "is_active": user.is_active}
            log_activity(request, "user_update", user.username, before=before, after=after)
            messages.success(request, "계정을 저장했습니다.")
            return redirect("accounts:user_list")
    recent = LoginEvent.objects.filter(Q(user=target) | Q(username=target.username))[:20]
    return render(request, "accounts/user_form.html", {
        "form": form, "title": f"계정 수정: {target.username}", "target": target, "recent": recent,
        "is_locked": target.username in locked_usernames(),
    })


@require_POST
@role_required(Role.ADMIN)
def user_unlock(request, pk):
    target = get_object_or_404(User, pk=pk)
    axes_reset(username=target.username)
    log_activity(request, "user_unlock", target.username)
    messages.success(request, f"{target.username} 계정 잠금을 풀었습니다.")
    return redirect(request.POST.get("next") or "accounts:user_list")


@require_POST
@role_required(Role.ADMIN)
def user_reset_password(request, pk):
    target = get_object_or_404(User, pk=pk)
    pw = temp_password()
    target.set_password(pw)
    target.must_change_password = True
    target.save()
    axes_reset(username=target.username)
    log_activity(request, "user_password_reset", target.username)
    return render(request, "accounts/temp_password.html", {"target": target, "password": pw, "created": False})


@role_required(Role.ADMIN)
def login_history(request):
    tab = request.GET.get("tab", "login")
    q = request.GET.get("q", "").strip()
    kind = request.GET.get("kind", "")
    days = int(request.GET.get("days", "30") or 30)
    since = timezone.now() - timedelta(days=days)
    if tab == "activity":
        qs = ActivityLog.objects.select_related("user").filter(at__gte=since)
        if q:
            qs = qs.filter(Q(user__username__icontains=q) | Q(target__icontains=q) | Q(action__icontains=q))
    else:
        qs = LoginEvent.objects.filter(at__gte=since)
        if q:
            qs = qs.filter(Q(username__icontains=q) | Q(ip__startswith=q))
        if kind:
            qs = qs.filter(kind=kind)
    page = Paginator(qs, 100).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "accounts/login_history.html", {
        "page": page, "tab": tab, "q": q, "kind": kind, "days": days, "kinds": LoginEvent.Kind.choices,
        "querystring": params.urlencode(),
    })
