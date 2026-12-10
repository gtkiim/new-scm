"""B1에 오늘 새로 등록한 업체로 발주가 나왔는데 거래처 동기화에서 빠진 경우."""
import copy

import pytest
from django.utils import timezone

from sap import mock_data
from sap.models import BusinessPartner, PurchaseOrder
from sap.sources.mock import MockSource
from sap.sync import run_sync

pytestmark = pytest.mark.django_db


def _new_partner_po(data, card_type="S", update_date=None):
    today = timezone.localdate().isoformat()
    base = next(r for r in data["OCRD"] if r.get("CardType") == "S")
    bp = dict(base, CardCode="V00386", CardName="신규정밀", CardType=card_type, UpdateDate=update_date, UpdateTS=None)
    data["OCRD"].append(bp)
    hdr = copy.deepcopy(data["OPOR"][-1])
    entry = max(h["DocEntry"] for h in data["OPOR"]) + 1
    hdr.update(DocEntry=entry, DocNum=21609, CardCode="V00386", CardName="신규정밀", DocDate=today,
               UpdateDate=today, DocStatus="O", CANCELED="N")
    data["OPOR"].append(hdr)
    ln = copy.deepcopy(next(x for x in data["POR1"] if x["DocEntry"] == data["OPOR"][-2]["DocEntry"]))
    ln.update(DocEntry=entry, LineNum=0, LineStatus="O")
    data["POR1"].append(ln)
    return entry


@pytest.mark.parametrize("card_type,update_date", [("S", None), ("C", "today")])
def test_new_partner_gets_name_even_if_partner_sync_missed_it(synced, card_type, update_date):
    data = mock_data.load(synced)
    if update_date == "today":
        update_date = timezone.localdate().isoformat()
    entry = _new_partner_po(data, card_type, update_date)
    mock_data.save(data, synced)

    run = run_sync(source=MockSource(synced))
    assert run.success, run.error
    assert PurchaseOrder.objects.get(doc_entry=entry).partner.card_name == "신규정밀"


def test_existing_placeholder_is_repaired(synced):
    BusinessPartner.objects.create(card_code="V00386", card_name="V00386")
    data = mock_data.load(synced)
    _new_partner_po(data)
    mock_data.save(data, synced)
    run = run_sync(source=MockSource(synced))
    assert run.success, run.error
    assert BusinessPartner.objects.get(pk="V00386").card_name == "신규정밀"
