"""시스템관리자: 사용자 사용 중지 / 다시 사용, 비밀번호 직접 바꾸기."""

import pytest
from django.urls import reverse

from accounts.models import ActivityLog, Role, User

from .conftest import PW, make_user

pytestmark = pytest.mark.django_db

NEW_PW = "Brand!new2027x"


def post_login(client, username, password):
    return client.post(reverse("accounts:login"), {"username": username, "password": password}, REMOTE_ADDR="10.0.0.9")


def test_deactivate_blocks_login_and_kicks_open_session(client, login):
    from django.test import Client

    admin = make_user("root", Role.ADMIN)
    vendor = make_user("vend", Role.VENDOR)
    other = Client()
    assert post_login(other, "vend", PW).status_code == 302
    assert other.get(reverse("dashboard:home")).status_code == 200

    login(admin)
    resp = client.post(reverse("accounts:user_set_active", args=[vendor.pk]), {"active": "0"})
    assert resp.status_code == 302
    vendor.refresh_from_db()
    assert not vendor.is_active
    assert ActivityLog.objects.filter(action="user_deactivate", target="vend").exists()

    # 이미 열린 화면은 다음 요청에서 로그인 화면으로
    resp = other.get(reverse("dashboard:home"))
    assert resp.status_code == 302 and reverse("accounts:login") in resp["Location"]
    # 새 로그인도 막힘
    other = Client()
    resp = post_login(other, "vend", PW)
    assert resp.status_code == 200 and "_auth_user_id" not in other.session

    client.post(reverse("accounts:user_set_active", args=[vendor.pk]), {"active": "1"})
    vendor.refresh_from_db()
    assert vendor.is_active
    assert post_login(Client(), "vend", PW).status_code == 302


def test_admin_cannot_deactivate_self(client, login):
    admin = make_user("root", Role.ADMIN)
    login(admin)
    client.post(reverse("accounts:user_set_active", args=[admin.pk]), {"active": "0"})
    admin.refresh_from_db()
    assert admin.is_active


def test_only_admin_can_deactivate(client, login):
    buyer = make_user("buy", Role.PURCHASER)
    vendor = make_user("vend", Role.VENDOR)
    login(buyer)
    resp = client.post(reverse("accounts:user_set_active", args=[vendor.pk]), {"active": "0"})
    assert resp.status_code in (302, 403)
    vendor.refresh_from_db()
    assert vendor.is_active


@pytest.mark.parametrize("must_change", [True, False])
def test_admin_sets_password(client, login, must_change):
    admin = make_user("root", Role.ADMIN)
    vendor = make_user("vend", Role.VENDOR)
    login(admin)
    data = {"new_password1": NEW_PW, "new_password2": NEW_PW}
    if must_change:
        data["must_change"] = "on"
    resp = client.post(reverse("accounts:user_set_password", args=[vendor.pk]), data)
    assert resp.status_code == 302
    vendor.refresh_from_db()
    assert vendor.check_password(NEW_PW)
    assert vendor.must_change_password is must_change
    assert ActivityLog.objects.filter(action="user_password_set", target="vend").exists()


def test_admin_set_password_rules_apply(client, login):
    admin = make_user("root", Role.ADMIN)
    vendor = make_user("vend", Role.VENDOR)
    login(admin)
    resp = client.post(reverse("accounts:user_set_password", args=[vendor.pk]),
                       {"new_password1": "short1!", "new_password2": "short1!"})
    assert resp.status_code == 200
    assert "비밀번호 바꾸기" in resp.content.decode()
    vendor.refresh_from_db()
    assert vendor.check_password(PW)

    resp = client.post(reverse("accounts:user_set_password", args=[vendor.pk]),
                       {"new_password1": NEW_PW, "new_password2": NEW_PW + "x"})
    assert "두 비밀번호가 같지 않습니다" in resp.content.decode()
    vendor.refresh_from_db()
    assert vendor.check_password(PW)


def test_admin_cannot_set_own_password_here(client, login):
    admin = make_user("root", Role.ADMIN)
    login(admin)
    client.post(reverse("accounts:user_set_password", args=[admin.pk]),
                {"new_password1": NEW_PW, "new_password2": NEW_PW})
    admin.refresh_from_db()
    assert admin.check_password(PW)


def test_edit_page_shows_controls_and_list_filters(client, login):
    admin = make_user("root", Role.ADMIN)
    vendor = make_user("vend", Role.VENDOR)
    off = make_user("gone", Role.VENDOR)
    off.is_active = False
    off.save()
    login(admin)
    html = client.get(reverse("accounts:user_edit", args=[vendor.pk])).content.decode()
    assert "사용 중지" in html and "비밀번호 바꾸기" in html
    html = client.get(reverse("accounts:user_edit", args=[off.pk])).content.decode()
    assert "다시 사용하게 하기" in html
    html = client.get(reverse("accounts:user_edit", args=[admin.pk])).content.decode()
    assert "user_set_password" not in html and 'id="set-password"' not in html

    html = client.get(reverse("accounts:user_list") + "?status=inactive").content.decode()
    assert "gone" in html and ">vend<" not in html


def test_user_list_sorted_admin_buyer_vendor(client, login):
    make_user("a-vendor", Role.VENDOR)
    make_user("b-buyer", Role.PURCHASER)
    admin = make_user("z-admin", Role.ADMIN)
    login(admin)
    html = client.get(reverse("accounts:user_list")).content.decode()
    assert html.index(">z-admin<") < html.index(">b-buyer<") < html.index(">a-vendor<")
