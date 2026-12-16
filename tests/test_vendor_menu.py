"""외주업체는 발주관리·납품관리·품질관리·견적문의만 보고 연다. 단가 계약과 나머지 메뉴는 막는다."""
import pytest
from django.urls import reverse

from dashboard.menu import build

pytestmark = pytest.mark.django_db

VENDOR_MENUS = ["발주관리", "납품관리", "품질관리", "견적문의"]


def test_vendor_menu_groups(users):
    menu = build(users["sup1"])
    assert [g["label"] for g in menu] == VENDOR_MENUS
    keys = {i["key"] for g in menu for i in g["items"]}
    assert "contracts" not in keys and "rfq" in keys


def test_buyer_menu_has_no_contracts(users):
    """견적문의 아래 단가 계약 탭은 뺐다."""
    keys = {i["key"] for g in build(users["buyer"]) for i in g["items"]}
    assert {"spend", "mrp", "asm"} <= keys
    assert not keys & {"contracts", "contract_check"}


@pytest.mark.parametrize("name", [
    "contracts:list", "contracts:check", "contracts:create",
    "analysis:spend", "analysis:prices", "evaluation:list",
    "mrp:plan_list", "mrp:prod_list", "mrp:word_list", "mrp:asm_list", "mrp:auto_list",
    "accounts:user_list", "dashboard:sync_status",
])
def test_vendor_blocked_by_address(client, login, users, name):
    login(users["sup1"])
    assert client.get(reverse(name)).status_code == 403


@pytest.mark.parametrize("name", [
    "dashboard:home", "orders:po_list", "orders:wo_list", "deliveries:list", "deliveries:create",
    "dashboard:ncr_list", "quotes:rfq_list", "m:home", "accounts:password_change",
])
def test_vendor_allowed_pages(client, login, users, name):
    login(users["sup1"])
    assert client.get(reverse(name)).status_code == 200


def test_vendor_home_has_no_contract_link(client, login, users):
    login(users["sup1"])
    html = client.get(reverse("dashboard:home")).content.decode()
    assert reverse("contracts:list") not in html
