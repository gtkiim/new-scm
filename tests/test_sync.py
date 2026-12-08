import pytest

from orders.models import PoConfirmation
from sap import mock_data
from sap.mapping import sap_timestamp
from sap.models import BusinessPartner, PurchaseOrder, SyncRun
from sap.sources.mock import MockSource
from sap.sync import consecutive_failures, run_sync

pytestmark = pytest.mark.django_db


def test_initial_sync_copies_only_suppliers_and_recent_orders(synced):
    assert not BusinessPartner.objects.filter(card_code="C0001").exists()  # 고객은 제외
    assert BusinessPartner.objects.filter(kind="producer").count() == 4
    data = mock_data.load(synced)
    assert 0 < PurchaseOrder.objects.count() <= len(data["OPOR"])
    po = PurchaseOrder.objects.filter(status="open").first()
    assert po.lines.count() > 0


def test_incremental_sync_and_reconfirm(synced, users, rf):
    po = PurchaseOrder.objects.filter(status="open", partner__in=users["sup1"].partners.all()).first()
    PoConfirmation.objects.create(po=po, confirmed_by=users["sup1"], snapshot=po.snapshot())

    # SAP에서 그 발주의 수량이 바뀜
    data = mock_data.load(synced)
    line = next(ln for ln in data["POR1"] if ln["DocEntry"] == po.doc_entry)
    line["Quantity"] += 10
    hdr = next(h for h in data["OPOR"] if h["DocEntry"] == po.doc_entry)
    from django.utils import timezone
    hdr["UpdateDate"] = timezone.localdate().isoformat()
    mock_data.save(data, synced)

    run = run_sync(source=MockSource(synced))
    assert run.success, run.error
    assert run.counts["발주"] < PurchaseOrder.objects.count()  # 바뀐 것만 읽음
    c = PoConfirmation.objects.get(po=po, is_current=True)
    assert c.status == PoConfirmation.Status.NEEDS_RECONFIRM


def test_unchanged_confirmed_po_stays_confirmed(synced, users):
    po = PurchaseOrder.objects.filter(status="open").first()
    PoConfirmation.objects.create(po=po, confirmed_by=users["sup1"], snapshot=po.snapshot())
    run_sync(source=MockSource(synced), full=True)
    assert PoConfirmation.objects.get(po=po).status == "confirmed"


def test_simulate_changes_adds_new_order(synced):
    before = PurchaseOrder.objects.count()
    data = mock_data.load(synced)
    mock_data.simulate_changes(data, seed=1)
    mock_data.save(data, synced)
    assert run_sync(source=MockSource(synced)).success
    assert PurchaseOrder.objects.count() == before + 1


def test_failure_is_recorded_not_raised(db, tmp_path, settings):
    settings.SAP_MOCK_DATA_PATH = tmp_path / "missing.json"
    settings.SAP_SOURCE = "mock"
    for _ in range(3):
        run = run_sync()
        assert not run.success and "FileNotFoundError" in run.error
    assert consecutive_failures() == 3
    assert SyncRun.objects.count() == 3


def test_sap_timestamp():
    ts = sap_timestamp("2026-12-07", 93015)
    assert (ts.hour, ts.minute, ts.second) == (9, 30, 15)
