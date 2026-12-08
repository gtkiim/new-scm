from datetime import date

import pytest

from accounts.models import Role, User
from sap import mock_data
from sap.models import BusinessPartner
from sap.sources.mock import MockSource
from sap.sync import run_sync

PW = "Test!pass2026"


@pytest.fixture
def mock_path(tmp_path, settings):
    path = tmp_path / "mock_sap.json"
    mock_data.save(mock_data.generate(seed=7), path)
    settings.SAP_MOCK_DATA_PATH = path
    settings.SAP_SOURCE = "mock"
    return path


@pytest.fixture
def synced(db, mock_path):
    run = run_sync(source=MockSource(mock_path))
    assert run.success, run.error
    return mock_path


def make_user(username, role, partners=()):
    u = User.objects.create(username=username, role=role, display_name=username, must_change_password=False)
    u.set_password(PW)
    u.save()
    if partners:
        u.partners.set(partners)
    return u


@pytest.fixture
def users(synced):
    s1, s2 = BusinessPartner.objects.filter(kind="supplier").order_by("card_code")[:2]
    p1 = BusinessPartner.objects.filter(kind="producer").order_by("card_code").first()
    return {
        "admin": make_user("admin", Role.ADMIN),
        "buyer": make_user("buyer", Role.PURCHASER),
        "sup1": make_user("sup1", Role.SUPPLIER, [s1]),
        "sup2": make_user("sup2", Role.SUPPLIER, [s2]),
        "prod": make_user("prod", Role.PRODUCER, [p1]),
    }


@pytest.fixture
def login(client):
    def _login(user):
        client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        return client

    return _login
