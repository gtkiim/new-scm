import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from accounts.models import ActivityLog
from orders.models import Drawing, PoConfirmation
from sap.models import PurchaseOrder

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path / "media"


def pdf(name="도면.pdf", size=100):
    return SimpleUploadedFile(name, b"%PDF-1.4 " + b"x" * size, content_type="application/pdf")


def vendor_po(user):
    po = PurchaseOrder.objects.filter(status="open", partner__in=user.partners.all()).first()
    if po is None:
        # 예시 데이터는 오늘 날짜 기준이라 업체에 열린 발주가 없을 수 있다
        po = PurchaseOrder.objects.filter(status="open").order_by("doc_entry").first()
        user.partners.add(po.partner)
    return po


def upload(client, po, item, rev, f=None, note=""):
    return client.post(reverse("orders:drawing_upload", args=[po.doc_entry]),
                       {"item_code": item, "revision": rev, "file": f or pdf(), "note": note})


def test_purchaser_uploads_and_vendor_downloads(client, login, users):
    po = vendor_po(users["sup1"])
    item = po.lines.first().item_code
    login(users["buyer"])
    resp = upload(client, po, item, "A", note="초도")
    assert resp.status_code == 302
    d = Drawing.objects.get(item_code=item)
    assert d.revision == "A" and d.original_name == "도면.pdf" and d.source_po == po.doc_entry
    assert "도면.pdf" not in d.file.name  # 저장 이름은 무작위

    login(users["sup1"])
    detail = client.get(reverse("orders:po_detail", args=[po.doc_entry])).content.decode()
    assert "Rev.A" in detail and "도면 올리기" not in detail
    resp = client.get(reverse("orders:drawing_download", args=[d.pk]))
    assert resp.status_code == 200 and b"".join(resp.streaming_content).startswith(b"%PDF")
    assert "attachment" in resp["Content-Disposition"]
    assert ActivityLog.objects.filter(action="drawing_download", user=users["sup1"]).exists()


def test_other_vendor_cannot_download(client, login, users):
    po = vendor_po(users["sup1"])
    item = po.lines.first().item_code
    login(users["buyer"])
    upload(client, po, item, "A")
    d = Drawing.objects.get()
    # 그 품목 발주를 받은 적 없는 외주업체
    login(users["prod"])
    assert client.get(reverse("orders:drawing_download", args=[d.pk])).status_code == 404


def test_vendor_cannot_upload(client, login, users):
    po = vendor_po(users["sup1"])
    login(users["sup1"])
    assert upload(client, po, po.lines.first().item_code, "A").status_code == 403
    assert not Drawing.objects.exists()


def test_rejects_bad_type_and_item_not_on_po(client, login, users):
    po = vendor_po(users["sup1"])
    login(users["buyer"])
    upload(client, po, po.lines.first().item_code, "A", f=SimpleUploadedFile("x.exe", b"MZ"))
    upload(client, po, "NOT-ON-PO", "A")
    assert not Drawing.objects.exists()


def test_new_revision_flags_confirmed_po(client, login, users):
    po = vendor_po(users["sup1"])
    item = po.lines.first().item_code
    login(users["buyer"])
    upload(client, po, item, "A")
    login(users["sup1"])
    client.post(reverse("orders:po_confirm", args=[po.doc_entry]))
    assert PoConfirmation.objects.get(po=po, is_current=True).status == "confirmed"

    login(users["buyer"])
    upload(client, po, item, "B")
    c = PoConfirmation.objects.get(po=po, is_current=True)
    assert c.status == "needs_reconfirm"
    login(users["sup1"])
    body = client.get(reverse("orders:po_detail", args=[po.doc_entry])).content.decode()
    assert f"{item} 도면 Rev.A → Rev.B" in body


def test_deactivate_hides_from_vendor(client, login, users):
    po = vendor_po(users["sup1"])
    item = po.lines.first().item_code
    login(users["buyer"])
    upload(client, po, item, "A")
    d = Drawing.objects.get()
    client.post(reverse("orders:drawing_deactivate", args=[d.pk]))
    d.refresh_from_db()
    assert not d.is_active
    login(users["sup1"])
    assert client.get(reverse("orders:drawing_download", args=[d.pk])).status_code == 404
    assert "Rev.A" not in client.get(reverse("orders:po_detail", args=[po.doc_entry])).content.decode()
