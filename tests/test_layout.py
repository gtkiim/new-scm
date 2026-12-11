"""화면 틀: 위쪽 메뉴, 현재 위치 표시."""
import pytest
from django.urls import reverse

from dashboard import menu

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("who", ["admin", "buyer", "sup1"])
def test_top_menu_has_no_duplicate_groups(users, who):
    labels = [g["label"] for g in menu.build(users[who])]
    assert len(labels) == len(set(labels)), labels


def test_topbar_links_also_in_drawer_for_narrow_windows(client, login, users):
    login(users["buyer"])
    html = client.get(reverse("accounts:password_change")).content.decode()
    # 좁은 창에서 위쪽 막대의 링크를 숨겨도 왼쪽 전체 메뉴에서 열 수 있어야 함
    drawer = html.split('id="drawer"', 1)[1].split("</div>\n  <main", 1)[0]
    assert reverse("accounts:password_change") in drawer
    assert "모바일 화면" in drawer
