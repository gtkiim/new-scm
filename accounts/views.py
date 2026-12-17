import base64
from datetime import timedelta
from io import BytesIO

from axes.models import AccessAttempt
from axes.utils import reset as axes_reset
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, IntegerField, Q, When
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import AdminSetPasswordForm, LoginForm, SetOwnPasswordForm, UserForm, temp_password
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
    # 시스템관리자 → 구매관리자 → 생산관리자 → 외주업체, 같은 역할 안에서는 아이디 순
    role_order = Case(When(role=Role.ADMIN, then=0), When(role=Role.PURCHASER, then=1), When(role=Role.PRODUCTION, then=2), default=3,
                      output_field=IntegerField())
    qs = User.objects.prefetch_related("partners").order_by(role_order, "username")
    q = request.GET.get("q", "").strip()
    role = request.GET.get("role", "")
    status = request.GET.get("status", "")
    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(display_name__icontains=q) | Q(partners__card_name__icontains=q)).distinct()
    if role:
        qs = qs.filter(role=role)
    if status in ("active", "inactive"):
        qs = qs.filter(is_active=(status == "active"))
    return render(request, "accounts/user_list.html", {
        "users": qs, "locked": locked_usernames(), "q": q, "role": role, "roles": Role.choices, "status": status,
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


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
UPLOAD_SALT = "accounts.user_upload"


@role_required(Role.ADMIN)
def user_upload_template(request):
    from .upload import template_workbook

    buf = BytesIO()
    template_workbook().save(buf)
    resp = HttpResponse(buf.getvalue(), content_type=XLSX)
    resp["Content-Disposition"] = 'attachment; filename="vendor_accounts_form.xlsx"'
    return resp


def _preview_rows(rows):
    from sap.models import BusinessPartner

    names = dict(BusinessPartner.objects.filter(
        card_code__in={c for r in rows for c in r["partner_codes"]}).values_list("card_code", "card_name"))
    return [{**r, "partners": ", ".join(f"{names.get(c, '')} ({c})" for c in r["partner_codes"])} for r in rows]


@role_required(Role.ADMIN)
def user_upload(request):
    """외주업체 계정 엑셀 올리기: 올리기 → 미리 보기 → 계정 만들기 → 임시 비밀번호 한 번 표시."""
    from sap.models import BusinessPartner

    from .upload import UploadError, parse, result_workbook

    ctx = {}
    if request.method == "POST" and "do_upload" in request.POST:
        f = request.FILES.get("upload")
        if not f:
            ctx["upload_errors"] = ["올릴 엑셀 파일을 골라 주세요."]
        else:
            try:
                rows = parse(f)
            except UploadError as exc:
                ctx["upload_errors"] = exc.errors
            else:
                ctx["rows"] = _preview_rows(rows)
                ctx["payload"] = signing.dumps(rows, salt=UPLOAD_SALT, compress=True)
                ctx["filename"] = f.name
    elif request.method == "POST" and "do_create" in request.POST:
        try:
            rows = signing.loads(request.POST.get("payload", ""), salt=UPLOAD_SALT, max_age=3600)
        except signing.BadSignature:
            messages.error(request, "미리 보기가 오래됐거나 잘못됐습니다. 엑셀을 다시 올려 주세요.")
            return redirect("accounts:user_upload")
        taken = {u.lower() for u in User.objects.values_list("username", flat=True)}
        dup = [r["username"] for r in rows if r["username"].lower() in taken]
        partners = {p.card_code: p for p in BusinessPartner.objects.filter(
            active=True, card_code__in={c for r in rows for c in r["partner_codes"]})}
        missing = sorted({c for r in rows for c in r["partner_codes"]} - set(partners))
        if dup or missing:
            ctx["upload_errors"] = (
                [f"그 사이 이미 만들어진 아이디: {', '.join(dup)}"] if dup else []) + (
                [f"그 사이 ERP에서 없어졌거나 사용 중지된 거래처: {', '.join(missing)}"] if missing else [])
        else:
            created = []
            with transaction.atomic():
                for r in rows:
                    user = User(username=r["username"], display_name=r["display_name"], email=r["email"],
                                phone=r["phone"], role=Role.VENDOR, is_active=True, must_change_password=True)
                    pw = temp_password()
                    user.set_password(pw)
                    user.save()
                    user.partners.set([partners[c] for c in r["partner_codes"]])
                    log_activity(request, "user_create", user.username, role=user.role,
                                 partners=r["partner_codes"], via="excel")
                    created.append({**r, "password": pw})
            created = _preview_rows(created)
            buf = BytesIO()
            result_workbook(created).save(buf)
            return render(request, "accounts/user_upload_done.html", {
                "created": created,
                "xlsx": base64.b64encode(buf.getvalue()).decode(),
                "xlsx_name": f"vendor_accounts_{timezone.localdate():%Y%m%d}.xlsx",
            })
    return render(request, "accounts/user_upload.html", ctx)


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
    return _render_edit(request, target, form)


def _render_edit(request, target, form=None, pw_form=None):
    recent = LoginEvent.objects.filter(Q(user=target) | Q(username=target.username))[:20]
    return render(request, "accounts/user_form.html", {
        "form": form or UserForm(instance=target), "title": f"계정 수정: {target.username}", "target": target,
        "recent": recent, "is_locked": target.username in locked_usernames(),
        "is_self": target == request.user,
        "pw_form": pw_form or AdminSetPasswordForm(target),
    })


@require_POST
@role_required(Role.ADMIN)
def user_set_active(request, pk):
    """사용 중지 / 다시 사용. 중지하면 로그인이 막히고, 이미 열린 화면도 다음 클릭에서 로그아웃된다."""
    target = get_object_or_404(User, pk=pk)
    active = request.POST.get("active") == "1"
    if target == request.user:
        messages.error(request, "자기 계정은 사용 중지할 수 없습니다.")
    elif target.is_active != active:
        target.is_active = active
        target.save(update_fields=["is_active"])
        if active:
            axes_reset(username=target.username)
        log_activity(request, "user_activate" if active else "user_deactivate", target.username)
        messages.success(request, f"{target.username} 계정을 " + ("다시 쓸 수 있게 했습니다." if active else "사용 중지했습니다. 이제 로그인할 수 없습니다."))
    return redirect("accounts:user_edit", pk=pk)


@require_POST
@role_required(Role.ADMIN)
def user_set_password(request, pk):
    """관리자가 새 비밀번호를 직접 정한다. 자기 비밀번호는 '비밀번호 변경' 화면에서 바꾼다."""
    target = get_object_or_404(User, pk=pk)
    if target == request.user:
        messages.error(request, "자기 비밀번호는 위쪽 메뉴의 비밀번호 변경에서 바꿔 주세요.")
        return redirect("accounts:user_edit", pk=pk)
    pw_form = AdminSetPasswordForm(target, request.POST)
    if not pw_form.is_valid():
        return _render_edit(request, target, pw_form=pw_form)
    pw_form.save()
    axes_reset(username=target.username)
    log_activity(request, "user_password_set", target.username, must_change=target.must_change_password)
    messages.success(request, f"{target.username} 계정의 비밀번호를 바꿨습니다."
                     + (" 다음 로그인 때 사용자가 새로 바꾸게 됩니다." if target.must_change_password else ""))
    return redirect("accounts:user_edit", pk=pk)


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
