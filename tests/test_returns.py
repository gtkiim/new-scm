"""구매담당 반품확인 화면 (SAP B1 구매 반품 ORPD/RPD1, 읽기 전용)."""

from datetime import date

from django.urls import reverse

from sap import mapping
from sap.models import GoodsReturn, GoodsReturnLine, SyncWatermark
from sap.sources.mock import MockSource
from sap.sync import run_sync


def test_sync_copies_return_details(synced):
    ln = GoodsReturnLine.objects.select_related("ret").first()
    assert ln is not None
    assert ln.description and ln.price > 0 and ln.line_total > 0 and ln.unit
    assert ln.base_type == 20 and ln.base_entry and ln.base_line is not None
    assert ln.ret.partner_name and ln.ret.currency == "KRW"


def test_return_line_mapping_without_base():
    _, f = mapping.return_line_fields({"LineNum": 0, "ItemCode": "A", "Quantity": 2, "BaseType": -1, "BaseEntry": None})
    assert f["base_type"] is None and f["base_entry"] is None


def test_menu_and_page_for_buyer(users, login):
    c = login(users["buyer"])
    home = c.get(reverse("deliveries:list")).content.decode()
    assert "반품확인" in home and reverse("deliveries:returns") in home
    # 기본 기간(90일) 밖의 반품도 보이게 넓게 조회
    r = c.get(reverse("deliveries:returns"), {"date_from": "2000-01-01"})
    assert r.status_code == 200
    body = r.content.decode()
    ret = GoodsReturn.objects.filter(canceled=False).first()
    assert str(ret.doc_num) in body
    assert "HOME › 납품관리 › 반품확인" in body


def test_search_by_po_number(users, login):
    c = login(users["buyer"])
    from deliveries.services import attach_return_refs, return_lines

    ln = attach_return_refs(return_lines(date(2000, 1, 1), None)[:1])[0]
    assert ln.po_num and ln.receipt
    r = c.get(reverse("deliveries:returns"), {"date_from": "2000-01-01", "q": str(ln.po_num)})
    assert str(ln.ret.doc_num) in r.content.decode()
    r = c.get(reverse("deliveries:returns"), {"date_from": "2000-01-01", "q": "99999999"})
    assert "이 기간에 반품이 없습니다" in r.content.decode()


def test_canceled_hidden_by_default(users, login):
    ret = GoodsReturn.objects.first()
    GoodsReturn.objects.filter(pk=ret.pk).update(canceled=True)
    c = login(users["buyer"])
    rows = c.get(reverse("deliveries:returns"), {"date_from": "2000-01-01"}).context["rows"]
    assert all(not l.ret.canceled for l in rows)
    rows = c.get(reverse("deliveries:returns"), {"date_from": "2000-01-01", "canceled": "Y"}).context["rows"]
    assert rows and all(l.ret.canceled for l in rows)


def test_vendor_and_admin_cannot_open(users, login):
    for who in ("sup1", "admin"):
        c = login(users[who])
        assert c.get(reverse("deliveries:returns")).status_code == 403
        assert "반품확인" not in c.get("/").content.decode()


def test_resync_after_watermark_reset(synced):
    """마이그레이션이 ORPD 기준일을 지우면 다음 동기화가 반품을 다시 다 읽음."""
    SyncWatermark.objects.filter(entity="ORPD").delete()
    GoodsReturnLine.objects.update(description="")
    run = run_sync(source=MockSource(synced))
    assert run.success, run.error
    assert not GoodsReturnLine.objects.filter(description="").exists()
