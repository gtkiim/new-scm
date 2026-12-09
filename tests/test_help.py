import pytest
from django.urls import reverse

from accounts.models import Role, User


def _user(role, name):
    u = User.objects.create_user(username=name, password="x" * 12, role=role)
    u.must_change_password = False
    u.save()
    return u


@pytest.mark.django_db
def test_vendor_manual_is_public_and_others_need_login(client):
    r = client.get(reverse("help_page", args=["vendor"]))
    assert r.status_code == 200 and "납품서 만들기" in r.content.decode()
    assert client.get(reverse("help_page", args=["buyer"])).status_code == 302
    assert client.get(reverse("help_page", args=["admin"])).status_code == 302


@pytest.mark.django_db
@pytest.mark.parametrize("role,ok,blocked", [
    (Role.VENDOR, ["vendor"], ["buyer", "admin"]),
    (Role.PURCHASER, ["buyer", "vendor"], ["admin"]),
    (Role.ADMIN, ["vendor", "buyer", "admin"], []),
])
def test_manual_by_role(client, role, ok, blocked):
    client.force_login(_user(role, f"u_{role}"))
    for g in ok:
        assert client.get(reverse("help_page", args=[g])).status_code == 200
    for g in blocked:
        assert client.get(reverse("help_page", args=[g])).status_code == 404
    assert client.get(reverse("help")).url == reverse("help_page", args=[ok[0]])


@pytest.mark.django_db
def test_manual_images_exist():
    import re
    from pathlib import Path
    from django.conf import settings
    for name in ["vendor", "buyer", "admin"]:
        src = (Path(settings.BASE_DIR) / "templates/help" / f"{name}.html").read_text()
        for img in re.findall(r"static '(help/img/[^']+)'", src):
            assert (Path(settings.BASE_DIR) / "static" / img).exists(), img
