import pytest
from django.core import mail

from notify.models import Outbox
from notify.services import send_pending, vendor_emails
from sap import mock_data
from sap.models import PurchaseOrder
from sap.sources.mock import MockSource
from sap.sync import run_sync


def _new_po_for(path, card_code):
    data = mock_data.load(path)
    mock_data.simulate_changes(data, seed=3)
    new = data["OPOR"][-1]
    new["CardCode"] = card_code
    mock_data.save(data, path)
    return new["DocEntry"]


@pytest.mark.django_db
def test_new_po_emails_linked_vendor_users(users, synced, settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.SITE_URL = "https://scm.example"
    sup2 = users["sup2"]  # V1001
    sup2.email = "Kim@Vendor.example"
    sup2.save()
    # 같은 거래처의 다른 계정(사용 중지)과 이메일 없는 계정은 제외
    from tests.conftest import make_user
    from accounts.models import Role
    off = make_user("off", Role.VENDOR, [sup2.partners.first()])
    off.email, off.is_active = "off@vendor.example", False
    off.save()
    assert vendor_emails("V1001") == ["kim@vendor.example"]

    assert Outbox.objects.count() == 0  # 처음 복사 때는 안 보냄
    entry = _new_po_for(synced, "V1001")
    run = run_sync(source=MockSource(synced))
    assert run.success, run.error
    assert run.counts["새 발주 메일"] == 1
    po = PurchaseOrder.objects.get(pk=entry)
    sent, failed = send_pending()
    assert (sent, failed) == (1, 0)
    m = mail.outbox[0]
    assert m.to == ["kim@vendor.example"] and str(po.doc_num) in m.subject
    assert f"https://scm.example/orders/po/{entry}/" in m.body

    # 다시 동기화해도 또 보내지 않음
    run_sync(source=MockSource(synced))
    assert send_pending() == (0, 0) and len(mail.outbox) == 1


@pytest.mark.django_db
def test_no_email_when_vendor_has_no_address(users, synced, settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    _new_po_for(synced, "V1002")
    run = run_sync(source=MockSource(synced))
    assert run.counts["새 발주 메일"] == 0 and not mail.outbox


@pytest.mark.django_db
def test_failed_send_is_retried_then_given_up(users, synced, settings, monkeypatch):
    settings.MAIL_MAX_ATTEMPTS = 2
    Outbox.objects.create(kind="po_new", ref="1", to="a@b.example", subject="s", body="b")

    def boom(*a, **k):
        raise OSError("smtp down")

    monkeypatch.setattr("notify.services.get_connection", boom)
    assert send_pending() == (0, 1)
    assert send_pending() == (0, 1)
    assert send_pending() == (0, 0)  # 최대 횟수에 닿으면 그만
    o = Outbox.objects.get()
    assert o.attempts == 2 and "smtp down" in o.last_error and o.sent_at is None


def test_keepalive_once_a_day(settings, monkeypatch):
    from datetime import timedelta

    from django.utils import timezone

    import notify.services as ns

    calls = []

    class Conn:
        def open(self):
            calls.append(1)

        def close(self):
            pass

    monkeypatch.setattr(ns, "get_connection", lambda: Conn())
    monkeypatch.setattr(ns, "_last_keepalive", None)
    settings.EMAIL_HOST = ""
    assert ns.keepalive() is False
    settings.EMAIL_HOST = "smtp.example"
    now = timezone.now()
    assert ns.keepalive(now) is True
    assert ns.keepalive(now + timedelta(hours=3)) is False
    assert ns.keepalive(now + timedelta(hours=25)) is True
    assert len(calls) == 2


@pytest.mark.django_db
def test_send_test_mail_command(settings):
    from django.core.management import call_command

    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    call_command("send_test_mail", "me@example.com")
    assert mail.outbox[0].to == ["me@example.com"]
