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
    # 목록에는 반품번호, 반품일, 업체명만
    assert "<th>업체명</th>" in body and "<th class=\"num\">반품수량</th>" not in body and "<th>자재명</th>" not in body
    detail = reverse("deliveries:return_detail", args=[ret.pk])
    assert detail in body


def test_detail_shows_lines(users, login):
    c = login(users["buyer"])
    ret = GoodsReturn.objects.filter(canceled=False).first()
    ln = ret.lines.first()
    r = c.get(reverse("deliveries:return_detail", args=[ret.pk]), {"back": "/deliveries/returns/?partner=X"})
    assert r.status_code == 200
    body = r.content.decode()
    assert ln.item_code in body and ln.description in body and "반품수량" in body
    assert "/deliveries/returns/?partner=X" in body
    assert "HOME › 납품관리 › 반품확인" in body
    assert c.get(reverse("deliveries:return_detail", args=[999999])).status_code == 404
    assert c.get(reverse("deliveries:return_detail", args=[ret.pk]), {"back": "https://evil.example"}).context["back"] == reverse("deliveries:returns")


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
    docs = c.get(reverse("deliveries:returns"), {"date_from": "2000-01-01"}).context["docs"]
    assert all(not d.canceled for d in docs)
    docs = c.get(reverse("deliveries:returns"), {"date_from": "2000-01-01", "canceled": "Y"}).context["docs"]
    assert docs and all(d.canceled for d in docs)


def test_vendor_and_admin_cannot_open(users, login):
    for who in ("sup1", "admin"):
        c = login(users[who])
        assert c.get(reverse("deliveries:returns")).status_code == 403
        assert c.get(reverse("deliveries:return_detail", args=[GoodsReturn.objects.first().pk])).status_code == 403
        assert "반품확인" not in c.get("/").content.decode()


def test_resync_after_watermark_reset(synced):
    """마이그레이션이 ORPD 기준일을 지우면 다음 동기화가 반품을 다시 다 읽음."""
    SyncWatermark.objects.filter(entity="ORPD").delete()
    GoodsReturnLine.objects.update(description="")
    run = run_sync(source=MockSource(synced))
    assert run.success, run.error
    assert not GoodsReturnLine.objects.filter(description="").exists()


def test_handler_shown(users, login):
    """반품담당자: 구매 담당자(OSLP), 담당자 없음(-1)이면 문서 작성자(OUSR)."""
    _, f = mapping.return_fields({"DocEntry": 1, "DocNum": 1, "DocDate": "2026-12-01", "SlpCode": -1,
                                  "SlpName": "-담당자 없음-", "U_NAME": "이입고"})
    assert f["buyer_name"] == "" and f["created_by_name"] == "이입고"
    with_buyer = GoodsReturn.objects.exclude(buyer_name="").first()
    without = GoodsReturn.objects.filter(buyer_name="").first()
    assert with_buyer and without and without.handler == "이입고"
    c = login(users["buyer"])
    body = c.get(reverse("deliveries:returns"), {"date_from": "2000-01-01", "canceled": "all"}).content.decode()
    assert "반품담당자" in body and with_buyer.buyer_name in body
    body = c.get(reverse("deliveries:return_detail", args=[with_buyer.pk])).content.decode()
    assert with_buyer.buyer_name in body
    docs = c.get(reverse("deliveries:returns"), {"date_from": "2000-01-01", "q": with_buyer.buyer_name}).context["docs"]
    assert docs and all(d.buyer_name == with_buyer.buyer_name for d in docs)


def test_list_newest_number_first(users, login):
    c = login(users["buyer"])
    docs = c.get(reverse("deliveries:returns"), {"date_from": "2000-01-01"}).context["docs"]
    nums = [d.doc_num for d in docs]
    assert len(nums) > 1 and nums == sorted(nums, reverse=True)
