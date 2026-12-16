"""시정조치(NCR): 발행 → 업체 회신 → 구매담당 반품 처리(반품 보냄, ERP 반품 연결, 대체품 입고·대금 차감) → 종결."""

from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from notify.models import Outbox
from quality.models import Ncr, NcrFile
from quality.services import returning_q
from sap.models import GoodsReturn, PurchaseOrder

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path / "media"


def png(name="불량.png"):
    return SimpleUploadedFile(name, b"\x89PNG\r\n\x1a\nfake", content_type="image/png")


def _po(users, key="sup1"):
    code = users[key].partners.first().pk
    return PurchaseOrder.objects.filter(partner_id=code).prefetch_related("lines").first()


def issue(client, users, disposition="replace", key="sup1", **extra):
    po = _po(users, key)
    line = po.lines.first()
    data = {
        "partner": po.partner_id, "po_num": po.doc_num, "item_code": line.item_code, "item_name": "",
        "defect_qty": "5", "defect_type": "dimension", "description": "외경 규격 초과",
        "found_date": timezone.localdate().isoformat(),
        "reply_due": (timezone.localdate() + timedelta(days=7)).isoformat(),
        "disposition": disposition, "replace_due": (timezone.localdate() + timedelta(days=10)).isoformat(),
        "files": [png()],
    }
    data.update(extra)
    return client.post(reverse("quality:ncr_create"), data), po, line


def test_buyer_issues_ncr_and_vendor_notified(client, login, users):
    users["sup1"].email = "sup1@example.com"
    users["sup1"].save()
    login(users["buyer"])
    resp, po, line = issue(client, users)
    assert resp.status_code == 302
    ncr = Ncr.objects.get()
    assert ncr.number.startswith("N") and ncr.po_doc_entry == po.doc_entry and ncr.item_name == line.description
    assert ncr.status == Ncr.Status.ISSUED and ncr.disposition == Ncr.Disposition.REPLACE and ncr.replace_due
    assert ncr.files.filter(kind=NcrFile.Kind.DEFECT).count() == 1
    assert Outbox.objects.filter(kind="ncr_issued", to="sup1@example.com").exists()
    body = client.get(reverse("quality:ncr_detail", args=[ncr.pk])).content.decode()
    assert "반품 보냄" in body and "ERP 반품 연결" in body and "대체품 입고" in body


def test_wrong_po_rejected(client, login, users):
    login(users["buyer"])
    resp, *_ = issue(client, users, po_num="999999")
    assert resp.status_code == 200 and "찾을 수 없습니다" in resp.content.decode()
    assert not Ncr.objects.exists()


def test_vendor_scope_and_reply(client, login, users):
    login(users["buyer"])
    issue(client, users)
    ncr = Ncr.objects.get()
    login(users["sup2"])
    assert client.get(reverse("quality:ncr_detail", args=[ncr.pk])).status_code == 404
    assert ncr.number not in client.get(reverse("quality:ncr_list")).content.decode()
    login(users["sup1"])
    assert ncr.number in client.get(reverse("quality:ncr_list")).content.decode()
    page = client.get(reverse("quality:ncr_detail", args=[ncr.pk])).content.decode()
    assert "회신 보내기" in page and "처리 내용 저장" not in page
    # 업체는 반품 처리 기록, 종결을 할 수 없음
    assert client.post(reverse("quality:ncr_process", args=[ncr.pk]), {"disposition": "scrap"}).status_code == 403
    assert client.post(reverse("quality:ncr_close", args=[ncr.pk])).status_code == 403
    # 대체품 요청이면 납품 가능일 필수
    r = client.post(reverse("quality:ncr_reply", args=[ncr.pk]), {"cause": "공구 마모", "countermeasure": "교체 주기 단축",
                                                                   "apply_date": timezone.localdate().isoformat()})
    assert r.status_code == 200
    r = client.post(reverse("quality:ncr_reply", args=[ncr.pk]), {
        "cause": "공구 마모", "countermeasure": "교체 주기 단축", "apply_date": timezone.localdate().isoformat(),
        "replace_promise": (timezone.localdate() + timedelta(days=5)).isoformat()})
    assert r.status_code == 302
    ncr.refresh_from_db()
    assert ncr.status == Ncr.Status.REPLIED and ncr.first_viewed_at and ncr.replace_promise
    assert Outbox.objects.filter(kind="ncr_replied").exists() or not users["buyer"].email


def test_buyer_runs_whole_return_process(client, login, users):
    login(users["buyer"])
    issue(client, users)
    ncr = Ncr.objects.get()
    url = reverse("quality:ncr_process", args=[ncr.pk])
    today = timezone.localdate().isoformat()
    # 1. 반품 보냄
    r = client.post(url, {"disposition": "replace", "return_qty": "5", "returned_at": today, "replaced_qty": ""})
    assert r.status_code == 302
    ncr.refresh_from_db()
    assert ncr.returned_at and ncr.return_stage == "ERP 반품 연결 전"
    # 2. ERP 반품 연결: 같은 업체·품목의 반품이 후보로 나옴
    ret = GoodsReturn.objects.create(doc_entry=990001, doc_num=77001, partner_code=ncr.partner_id,
                                     doc_date=timezone.localdate())
    ret.lines.create(line_num=0, item_code=ncr.item_code, quantity=5)
    other = GoodsReturn.objects.create(doc_entry=990002, doc_num=77002, partner_code=ncr.partner_id,
                                       doc_date=timezone.localdate())
    other.lines.create(line_num=0, item_code="NOPE", quantity=1)
    page = client.get(reverse("quality:ncr_detail", args=[ncr.pk])).content.decode()
    assert "반품 77001" in page and "반품 77002" not in page
    client.post(url, {"disposition": "replace", "return_qty": "5", "returned_at": today, "sap_return": "990001",
                      "replaced_qty": ""})
    ncr.refresh_from_db()
    assert ncr.sap_return_num == 77001 and ncr.return_stage == "대체품 입고 전"
    # 반품확인 화면에 연결된 NCR이 보임
    assert ncr.number in client.get(reverse("deliveries:return_detail", args=[990001])).content.decode()
    # 3. 대체품 일부 입고 → 아직, 다 들어오면 끝
    client.post(url, {"disposition": "replace", "return_qty": "5", "returned_at": today, "sap_return": "990001",
                      "replaced_qty": "3"})
    ncr.refresh_from_db()
    assert ncr.replaced_at and not ncr.return_done
    assert Ncr.objects.filter(pk=ncr.pk).filter(returning_q()).exists()
    client.post(url, {"disposition": "replace", "return_qty": "5", "returned_at": today, "sap_return": "990001",
                      "replaced_qty": "5"})
    ncr.refresh_from_db()
    assert ncr.return_done and ncr.return_stage == "반품 처리 끝"
    # 4. 종결 → 잠김
    client.post(reverse("quality:ncr_close", args=[ncr.pk]), {"note": "대체품 검사 합격"})
    ncr.refresh_from_db()
    assert ncr.status == Ncr.Status.CLOSED and ncr.is_locked
    assert client.post(url, {"disposition": "scrap"}).status_code == 403


def test_credit_and_non_return_dispositions(client, login, users):
    login(users["buyer"])
    issue(client, users, disposition="credit")
    ncr = Ncr.objects.get()
    assert ncr.replace_due is None
    assert [s[0] for s in ncr.steps()] == ["반품 보냄", "ERP 반품 연결", "대금 차감"]
    client.post(reverse("quality:ncr_process", args=[ncr.pk]), {"disposition": "use_as_is", "replaced_qty": ""})
    ncr.refresh_from_db()
    assert ncr.steps() == [] and ncr.return_stage == "" and ncr.return_done


def test_remind_rework_cancel(client, login, users):
    users["sup1"].email = "sup1@example.com"
    users["sup1"].save()
    login(users["buyer"])
    issue(client, users, disposition="scrap")
    ncr = Ncr.objects.get()
    client.post(reverse("quality:ncr_remind", args=[ncr.pk]))
    ncr.refresh_from_db()
    assert ncr.reminder_count == 1 and Outbox.objects.filter(kind="ncr_remind").exists()
    Ncr.objects.filter(pk=ncr.pk).update(status=Ncr.Status.REPLIED, cause="x", countermeasure="y")
    client.post(reverse("quality:ncr_rework", args=[ncr.pk]), {"note": "근거 사진 추가"})
    ncr.refresh_from_db()
    assert ncr.status == Ncr.Status.ISSUED and ncr.rework_count == 1
    assert Outbox.objects.filter(kind="ncr_rework").exists()
    client.post(reverse("quality:ncr_cancel", args=[ncr.pk]), {"note": "중복 발행"})
    ncr.refresh_from_db()
    assert ncr.status == Ncr.Status.CANCELED


def test_issue_from_delivery_line(client, login, users):
    from deliveries.models import Delivery, DeliveryLine

    po = _po(users)
    line = po.lines.first()
    d = Delivery.objects.create(number="D2612-9999", partner_id=po.partner_id, ship_date=timezone.localdate(),
                                arrival_date=timezone.localdate(), created_by=users["sup1"])
    dl = DeliveryLine.objects.create(delivery=d, line_no=1, po_line=line, po_doc_entry=po.doc_entry,
                                     po_doc_num=po.doc_num, po_line_num=line.line_num, item_code=line.item_code,
                                     description=line.description, quantity=10, lot_no="L-1")
    login(users["buyer"])
    assert f"?dline={dl.pk}" in client.get(reverse("deliveries:detail", args=[d.pk])).content.decode()
    form = client.get(reverse("quality:ncr_create"), {"dline": dl.pk}).content.decode()
    assert "D2612-9999" in form and 'value="L-1"' in form
    resp, *_ = issue(client, users, delivery=str(d.pk), lot_no="L-1")
    ncr = Ncr.objects.get()
    assert ncr.delivery_id == d.pk
    assert ncr.number in client.get(reverse("deliveries:detail", args=[d.pk])).content.decode()


def test_home_mobile_and_evaluation(client, login, users):
    login(users["buyer"])
    issue(client, users)
    ncr = Ncr.objects.get()
    assert "품질관리" in client.get(reverse("dashboard:home")).content.decode()
    login(users["sup1"])
    home = client.get(reverse("dashboard:home")).content.decode()
    assert "회신할 NCR" in home
    m = client.get(reverse("m:home")).content.decode()
    assert "회신할 시정조치(NCR)" in m
    assert ncr.number in client.get(reverse("m:ncr_list")).content.decode()
    r = client.post(reverse("m:ncr_detail", args=[ncr.pk]), {
        "cause": "a", "countermeasure": "b", "apply_date": timezone.localdate().isoformat(),
        "replace_promise": timezone.localdate().isoformat()})
    assert r.status_code == 302
    ncr.refresh_from_db()
    assert ncr.status == Ncr.Status.REPLIED
    login(users["buyer"])
    assert client.post(reverse("m:ncr_detail", args=[ncr.pk]), {}).status_code == 403
    from evaluation.services import evaluate

    today = timezone.localdate()
    rows = {v.code: v for v in evaluate(today - timedelta(days=365), today)}
    if ncr.partner_id in rows:
        assert rows[ncr.partner_id].ncr_count == 1


def test_image_view_and_permissions(client, login, users):
    login(users["buyer"])
    issue(client, users)
    f = NcrFile.objects.get()
    assert client.get(reverse("quality:ncr_file_view", args=[f.pk])).status_code == 200
    login(users["sup2"])
    assert client.get(reverse("quality:ncr_file", args=[f.pk])).status_code == 404
    login(users["admin"])
    assert client.get(reverse("quality:ncr_list")).status_code == 403
