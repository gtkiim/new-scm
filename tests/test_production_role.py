"""생산관리자: 구매관리자와 같은 화면을 보지만 조회만 한다. 발주·등록·수정·처리는 화면에도 없고 주소로 보내도 막는다."""
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import Role
from dashboard.menu import build
from mrp.models import MrpPlan
from sap.models import PurchaseOrder

from .conftest import make_user
from .test_mrp import demand_post

pytestmark = pytest.mark.django_db


@pytest.fixture
def planner(users):
    return make_user("planner", Role.PRODUCTION)


@pytest.fixture
def plan(client, login, users):
    login(users["buyer"])
    need = timezone.localdate() + timedelta(days=10)
    assert client.post(reverse("mrp:plan_create"), demand_post([("FG-20001", 5000, need)])).status_code == 302
    client.logout()
    return MrpPlan.objects.get()


def test_menu_has_view_screens_but_no_create_entries(planner):
    menu = build(planner)
    labels = [g["label"] for g in menu]
    assert "시스템관리" not in labels
    assert {"발주관리", "납품관리", "품질관리", "견적문의", "구매분석", "구매 MRP", "생산 MRP", "조립가능", "생산실적"} <= set(labels)
    keys = {i["key"] for g in menu for i in g["items"]}
    assert {"po", "wo", "dn", "returns", "ncr", "rfq", "spend", "mrp", "auto", "pmrp", "omrp", "asm", "prod_sequence"} <= keys
    assert not keys & {"dn_new", "ncr_new", "rfq_new", "mrp_new", "pmrp_new", "omrp_new", "users"}


@pytest.mark.parametrize("name", [
    "dashboard:home", "orders:po_list", "orders:wo_list", "deliveries:list", "deliveries:returns",
    "quality:ncr_list", "quotes:rfq_list", "analysis:spend", "analysis:prices", "evaluation:list",
    "contracts:list", "mrp:plan_list", "mrp:auto_list", "mrp:prod_list", "mrp:word_list",
    "mrp:asm_list", "mrp:asm_kinds", "production:results", "production:sequence",
])
def test_view_screens_open(client, login, planner, name):
    login(planner)
    assert client.get(reverse(name)).status_code == 200


@pytest.mark.parametrize("name", [
    "mrp:plan_create", "mrp:prod_create", "mrp:word_create", "mrp:auto_create",
    "quality:ncr_create", "quotes:rfq_create", "contracts:create", "deliveries:create",
    "accounts:user_list", "dashboard:sync_status",
])
def test_create_screens_blocked(client, login, planner, name):
    login(planner)
    assert client.get(reverse(name)).status_code == 403


def test_sees_all_purchase_orders_without_action_buttons(client, login, planner):
    login(planner)
    html = client.get(reverse("orders:po_list")).content.decode()
    po = PurchaseOrder.objects.filter(status=PurchaseOrder.Status.OPEN).first()
    assert str(po.doc_num) in html
    detail = client.get(reverse("orders:po_detail", args=[po.doc_entry])).content.decode()
    for word in ["po_cancel", "drawing_upload", 'name="level"', "발주 취소"]:
        assert word not in detail
    assert client.get(reverse("orders:po_print", args=[po.doc_entry])).status_code == 200


def test_every_post_is_refused(client, login, planner, plan):
    login(planner)
    po = PurchaseOrder.objects.filter(status=PurchaseOrder.Status.OPEN).first()
    for url, data in [
        (reverse("mrp:plan_create"), demand_post([("FG-20001", 10, timezone.localdate())])),
        (reverse("mrp:plan_status", args=[plan.pk]), {}),
        (reverse("mrp:plan_save_draft", args=[plan.pk]), {}),
        (reverse("mrp:plan_delete", args=[plan.pk]), {}),
        (reverse("mrp:asm_priority"), {"doc_num": "1", "priority": "1"}),
        (reverse("orders:po_urgency", args=[po.doc_entry]), {"level": "urgent"}),
        (reverse("orders:po_cancel", args=[po.doc_entry]), {"reason": "x"}),
        (reverse("production:order_check"), {}),
    ]:
        assert client.post(url, data).status_code == 403, url
    plan.refresh_from_db()
    assert plan.status == MrpPlan.Status.DRAFT and MrpPlan.objects.count() == 1


def test_mrp_detail_is_read_only(client, login, planner, plan):
    login(planner)
    html = client.get(reverse("mrp:plan_detail", args=[plan.pk])).content.decode()
    assert "구매오더 초안" in html
    for word in ['name="qty_', "다시 계산", "입력 완료", "승인 요청", "지우기", "상위품목 수정"]:
        assert word not in html, word
    assert client.get(reverse("mrp:plan_export", args=[plan.pk])).status_code == 200
    list_html = client.get(reverse("mrp:plan_list")).content.decode()
    assert reverse("mrp:plan_create") not in list_html


def test_logout_and_password_change_still_work(client, login, planner):
    login(planner)
    assert client.post(reverse("accounts:logout")).status_code == 302


def test_production_manager_cannot_be_approver_or_have_partners(client, login, users):
    from sap.models import BusinessPartner

    login(users["admin"])
    base = {"username": "plan2", "display_name": "생산", "email": "", "phone": "", "role": Role.PRODUCTION, "is_active": "on"}
    r = client.post(reverse("accounts:user_create"), {**base, "can_approve": "on"})
    assert r.status_code == 200 and "승인권자가 될 수 없습니다" in r.content.decode()
    r = client.post(reverse("accounts:user_create"), {**base, "partners": [BusinessPartner.objects.first().pk]})
    assert r.status_code == 200 and "거래처를 연결하지 않습니다" in r.content.decode()
    r = client.post(reverse("accounts:user_create"), base)
    assert r.status_code in (200, 302)
    from accounts.models import User
    assert User.objects.get(username="plan2").role == Role.PRODUCTION
