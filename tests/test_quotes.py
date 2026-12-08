from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from quotes.models import Rfq, RfqVendor

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path / "media"


def pdf(name):
    return SimpleUploadedFile(name, b"%PDF-1.4 drawing", content_type="application/pdf")


def create_rfq(client, vendors, files=None, due_days=7):
    data = {
        "title": "브래킷 가공 견적", "reply_due": (timezone.localdate() + timedelta(days=due_days)).isoformat(),
        "description": "SUS304, 표면 연마", "vendors": [v.pk for v in vendors],
        "lines-TOTAL_FORMS": "3", "lines-INITIAL_FORMS": "0", "lines-MIN_NUM_FORMS": "0", "lines-MAX_NUM_FORMS": "1000",
        "lines-0-item_name": "브래킷 A", "lines-0-quantity": "500", "lines-0-unit": "EA",
        "lines-1-item_code": "PK-10001", "lines-1-quantity": "1000",
        "files": files if files is not None else [pdf("도면1.pdf"), pdf("도면2.dwg")],
    }
    return client.post(reverse("quotes:rfq_create"), data)


def partners(users, *keys):
    return [users[k].partners.first() for k in keys]


def test_purchaser_creates_rfq_with_multiple_drawings(client, login, users):
    login(users["buyer"])
    resp = create_rfq(client, partners(users, "sup1", "sup2"))
    assert resp.status_code == 302
    rfq = Rfq.objects.get()
    assert rfq.number.startswith("Q") and rfq.files.count() == 2 and rfq.vendors.count() == 2
    assert [ln.item_name for ln in rfq.lines.all()] == ["브래킷 A", "용기 100ml"]  # 품목코드로 이름 채움


def test_rfq_requires_at_least_one_drawing(client, login, users):
    login(users["buyer"])
    resp = create_rfq(client, partners(users, "sup1"), files=[])
    assert resp.status_code == 200 and not Rfq.objects.exists()
    assert "파일을 하나 이상" in resp.content.decode()


def test_vendor_sees_only_own_rfq_and_reply(client, login, users):
    login(users["buyer"])
    create_rfq(client, partners(users, "sup1", "sup2"))
    rfq = Rfq.objects.get()
    login(users["prod"])  # 견적문의를 받지 않은 업체
    assert client.get(reverse("quotes:rfq_detail", args=[rfq.pk])).status_code == 404
    assert client.get(reverse("quotes:rfq_file_download", args=[rfq.files.first().pk])).status_code == 404

    login(users["sup1"])
    resp = client.get(reverse("quotes:rfq_detail", args=[rfq.pk]))
    assert resp.status_code == 200
    v1 = RfqVendor.objects.get(rfq=rfq, partner=users["sup1"].partners.first())
    assert v1.first_viewed_at is not None
    resp = client.post(reverse("quotes:rfq_reply", args=[rfq.pk, v1.pk]), {
        f"v{v1.pk}-decision": "replied", f"v{v1.pk}-amount": "1250000", f"v{v1.pk}-lead_days": "14",
        f"v{v1.pk}-reply_note": "포장 포함", f"v{v1.pk}-files": [pdf("견적서.pdf")],
    })
    assert resp.status_code == 302
    v1.refresh_from_db()
    assert v1.status == "replied" and v1.amount == 1250000 and v1.files.count() == 1

    # 다른 업체는 이 견적서를 볼 수 없음
    login(users["sup2"])
    assert client.get(reverse("quotes:reply_file_download", args=[v1.files.first().pk])).status_code == 404
    assert "1,250,000" not in client.get(reverse("quotes:rfq_detail", args=[rfq.pk])).content.decode()
    v2 = RfqVendor.objects.get(rfq=rfq, partner=users["sup2"].partners.first())
    assert v2.status == "waiting"


def test_remind_and_vendor_sees_badge(client, login, users):
    login(users["buyer"])
    create_rfq(client, partners(users, "sup1", "sup2"))
    rfq = Rfq.objects.get()
    client.post(reverse("quotes:rfq_remind", args=[rfq.pk]))
    client.post(reverse("quotes:rfq_remind", args=[rfq.pk]))
    assert set(rfq.vendors.values_list("reminder_count", flat=True)) == {2}
    login(users["sup1"])
    assert "독촉 2회" in client.get(reverse("quotes:rfq_list")).content.decode()
    assert "독촉 받은 견적문의" in client.get(reverse("dashboard:home")).content.decode()


def test_complete_locks_everything(client, login, users):
    login(users["buyer"])
    create_rfq(client, partners(users, "sup1"))
    rfq = Rfq.objects.get()
    v = rfq.vendors.get()
    client.post(reverse("quotes:rfq_complete", args=[rfq.pk]), {"note": "결정"})
    rfq.refresh_from_db()
    assert rfq.is_locked and rfq.completed_note == "결정"
    # 구매관리자도 더 못 고침
    assert client.get(reverse("quotes:rfq_edit", args=[rfq.pk])).status_code == 403
    assert client.post(reverse("quotes:rfq_remind", args=[rfq.pk])).status_code == 403
    assert client.post(reverse("quotes:rfq_add_files", args=[rfq.pk]), {"files": [pdf("x.pdf")]}).status_code == 403
    assert client.post(reverse("quotes:rfq_complete", args=[rfq.pk])).status_code == 403
    # 외주업체도 회신 못 함
    login(users["sup1"])
    resp = client.post(reverse("quotes:rfq_reply", args=[rfq.pk, v.pk]), {f"v{v.pk}-decision": "replied", f"v{v.pk}-amount": "1"})
    assert resp.status_code == 403
    assert "회신 보내기" not in client.get(reverse("quotes:rfq_detail", args=[rfq.pk])).content.decode()


def test_edit_cannot_remove_replied_vendor(client, login, users):
    login(users["buyer"])
    create_rfq(client, partners(users, "sup1", "sup2"))
    rfq = Rfq.objects.get()
    v1 = rfq.vendors.get(partner=users["sup1"].partners.first())
    v1.status = "replied"
    v1.save()
    resp = client.post(reverse("quotes:rfq_edit", args=[rfq.pk]), {
        "title": "수정", "reply_due": rfq.reply_due.isoformat(), "vendors": [users["sup2"].partners.first().pk],
        "lines-TOTAL_FORMS": "1", "lines-INITIAL_FORMS": "0", "lines-MIN_NUM_FORMS": "0", "lines-MAX_NUM_FORMS": "1000",
        "lines-0-item_name": "브래킷", "lines-0-quantity": "1",
    })
    assert resp.status_code == 200 and "이미 회신한 업체" in resp.content.decode()


def test_last_drawing_cannot_be_removed(client, login, users):
    login(users["buyer"])
    create_rfq(client, partners(users, "sup1"), files=[pdf("only.pdf")])
    f = Rfq.objects.get().files.get()
    client.post(reverse("quotes:rfq_file_delete", args=[f.pk]))
    assert Rfq.objects.get().files.count() == 1


def test_overdue_filter(client, login, users):
    login(users["buyer"])
    create_rfq(client, partners(users, "sup1"), due_days=-1)
    resp = client.get(reverse("quotes:rfq_list"), {"status": "open", "f": "overdue"})
    assert resp.context["page"].paginator.count == 1
    assert "기한 지남" in resp.content.decode()
