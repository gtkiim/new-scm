from datetime import timedelta

import pytest
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from accounts.models import LoginEvent, Role, User

from .conftest import PW, make_user

pytestmark = pytest.mark.django_db


def post_login(client, username, password):
    return client.post(reverse("accounts:login"), {"username": username, "password": password}, REMOTE_ADDR="10.0.0.5")


def test_login_success_records_history(client):
    make_user("kim", Role.PURCHASER)
    resp = post_login(client, "kim", PW)
    assert resp.status_code == 302
    ev = LoginEvent.objects.get(username="kim", kind="success")
    assert ev.ip == "10.0.0.5"


def test_failed_login_recorded_without_revealing_user(client):
    resp = post_login(client, "nobody", "wrong")
    assert resp.status_code == 200
    assert "아이디 또는 비밀번호가 맞지 않습니다" in resp.content.decode()
    assert LoginEvent.objects.filter(username="nobody", kind="failed").exists()


def test_lockout_after_five_failures(client):
    make_user("lee", Role.VENDOR)
    for _ in range(5):
        post_login(client, "lee", "wrong-password")
    # 맞는 비밀번호여도 잠김
    resp = post_login(client, "lee", PW)
    assert resp.status_code == 429
    assert "잠겼습니다" in resp.content.decode()
    assert LoginEvent.objects.filter(username="lee", kind="locked").exists()


def test_admin_unlock(client, login):
    admin = make_user("root", Role.ADMIN)
    make_user("park", Role.VENDOR)
    for _ in range(5):
        post_login(client, "park", "nope")
    login(admin)
    client.post(reverse("accounts:user_unlock", args=[User.objects.get(username="park").pk]))
    client.logout()
    assert post_login(client, "park", PW).status_code == 302


@pytest.mark.parametrize("pw", ["short1!", "abcdefghijk", "abcdefgh123", "1234567890!", "abc!defghijk"])
def test_password_rules_reject(pw):
    with pytest.raises(ValidationError):
        validate_password(pw, User(username="choi"))


def test_password_rules_accept():
    validate_password("Blue-Kettle42", User(username="choi"))


def test_password_rejects_similar_to_username():
    with pytest.raises(ValidationError):
        validate_password("hanbit2026!", User(username="hanbit2026"))


def test_first_login_forces_password_change_and_history(client):
    u = make_user("jung", Role.VENDOR)
    u.must_change_password = True
    u.save()
    post_login(client, "jung", PW)
    resp = client.get(reverse("dashboard:home"))
    assert resp.status_code == 302 and resp.url == reverse("accounts:password_change")

    # 같은 비밀번호 재사용 불가
    resp = client.post(reverse("accounts:password_change"),
                       {"old_password": PW, "new_password1": PW, "new_password2": PW})
    assert resp.status_code == 200
    resp = client.post(reverse("accounts:password_change"),
                       {"old_password": PW, "new_password1": "Green#Field77", "new_password2": "Green#Field77"})
    assert resp.status_code == 302
    u.refresh_from_db()
    assert not u.must_change_password
    assert u.password_history.count() == 1
    assert client.get(reverse("dashboard:home")).status_code == 200


def test_expired_password_forces_change(client, settings):
    settings.PASSWORD_MAX_AGE_DAYS = 90
    u = make_user("old", Role.PURCHASER)
    User.objects.filter(pk=u.pk).update(password_changed_at=timezone.now() - timedelta(days=91))
    post_login(client, "old", PW)
    resp = client.get(reverse("dashboard:home"))
    assert resp.url == reverse("accounts:password_change")


def test_session_idle_timeout_setting(settings):
    assert settings.SESSION_COOKIE_AGE == 30 * 60
    assert settings.SESSION_SAVE_EVERY_REQUEST


def test_non_admin_cannot_manage_users(client, login):
    login(make_user("s", Role.VENDOR))
    assert client.get(reverse("accounts:user_list")).status_code == 403
    assert client.get(reverse("accounts:login_history")).status_code == 403


def test_admin_creates_supplier_with_temp_password(client, login, users):
    login(users["admin"])
    partner = users["sup1"].partners.first()
    resp = client.post(reverse("accounts:user_create"), {
        "username": "new@vendor.co.kr", "display_name": "신규", "email": "new@vendor.co.kr", "phone": "",
        "role": Role.VENDOR, "partners": [partner.pk], "is_active": "on",
    })
    assert resp.status_code == 200
    pw = resp.context["password"]
    u = User.objects.get(username="new@vendor.co.kr")
    assert u.check_password(pw) and u.must_change_password
    validate_password(pw)  # 임시 비밀번호도 규칙을 만족


def test_supplier_account_needs_partner_and_no_bizno(client, login, users):
    login(users["admin"])
    resp = client.post(reverse("accounts:user_create"), {
        "username": "1234567890", "role": Role.VENDOR, "is_active": "on",
    })
    form = resp.context["form"]
    assert "partners" in form.errors and "username" in form.errors


def test_last_login_notice_shows_failures(client):
    make_user("han", Role.PURCHASER)
    post_login(client, "han", PW)
    client.logout()
    post_login(client, "han", "bad")
    post_login(client, "han", "bad")
    post_login(client, "han", PW)
    resp = client.get(reverse("dashboard:home"))
    assert "비밀번호가 2번 틀렸습니다" in resp.content.decode()


def test_client_ip_sources(rf):
    from accounts.ip import client_ip

    r = rf.get("/", REMOTE_ADDR="172.18.0.5", HTTP_X_FORWARDED_FOR="192.168.0.77")
    assert client_ip(r) == "192.168.0.77"
    r = rf.get("/", REMOTE_ADDR="172.18.0.6", HTTP_CF_CONNECTING_IP="203.0.113.9", HTTP_X_FORWARDED_FOR="203.0.113.9")
    assert client_ip(r) == "203.0.113.9"
    assert client_ip(rf.get("/", REMOTE_ADDR="10.0.0.1")) == "10.0.0.1"
