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
    # 목 데이터: V1001~V1012 발주, V1009~V1016 작업지시 → V1009는 둘 다, V1013은 작업지시만
    both = BusinessPartner.objects.get(card_code="V1009")
    po_only = BusinessPartner.objects.get(card_code="V1001")
    wo_only = BusinessPartner.objects.get(card_code="V1013")
    return {
        "admin": make_user("admin", Role.ADMIN),
        "buyer": make_user("buyer", Role.PURCHASER),
        "sup1": make_user("sup1", Role.VENDOR, [both]),
        "sup2": make_user("sup2", Role.VENDOR, [po_only]),
        "prod": make_user("prod", Role.VENDOR, [wo_only]),
    }


@pytest.fixture
def login(client):
    def _login(user):
        client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        return client

    return _login
