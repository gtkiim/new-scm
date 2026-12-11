"""시스템관리자: 외주업체 계정 엑셀 올리기."""
import base64
import re
from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from accounts.models import ActivityLog, Role, User
from accounts.upload import HEADERS
from sap.models import BusinessPartner

pytestmark = pytest.mark.django_db


def _xlsx(rows, headers=HEADERS, name="vendors.xlsx"):
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = BytesIO()
    wb.save(buf)
    return SimpleUploadedFile(name, buf.getvalue())


def _upload(client, f):
    return client.post(reverse("accounts:user_upload"), {"do_upload": "1", "upload": f})


def test_only_admin(client, login, users):
    login(users["buyer"])
    assert client.get(reverse("accounts:user_upload")).status_code == 403
    assert client.get(reverse("accounts:user_upload_template")).status_code == 403


def test_template_has_headers_and_partner_list(client, login, users):
    login(users["admin"])
    resp = client.get(reverse("accounts:user_upload_template"))
    assert resp.status_code == 200
    wb = load_workbook(BytesIO(resp.content))
    assert [c.value for c in wb.worksheets[0][1]] == HEADERS
    codes = {r[0] for r in wb.worksheets[1].iter_rows(min_row=2, values_only=True)}
    assert "V1001" in codes
    linked = {r[0]: r[2] for r in wb.worksheets[1].iter_rows(min_row=2, values_only=True)}
    assert "sup2" in (linked["V1001"] or "")


def test_upload_preview_then_create(client, login, users):
    login(users["admin"])
    f = _xlsx([
        ["newvendor1", "대한정밀", "a@example.com", "010-1111-2222", "V1002"],
        ["newvendor2", "한빛산업", None, None, "V1003, V1004"],
    ])
    resp = _upload(client, f)
    body = resp.content.decode()
    assert "계정 <strong>2개</strong>를 읽었습니다" in body
    assert not User.objects.filter(username="newvendor1").exists()  # 미리 보기에서는 아직 안 만듦

    payload = re.search(r'name="payload" value="([^"]+)"', body).group(1)
    resp = client.post(reverse("accounts:user_upload"), {"do_create": "1", "payload": payload})
    body = resp.content.decode()
    assert "외주업체 계정 2개를 만들었습니다" in body

    u1 = User.objects.get(username="newvendor1")
    u2 = User.objects.get(username="newvendor2")
    assert u1.role == Role.VENDOR and u1.must_change_password and u1.is_active
    assert u1.email == "a@example.com" and u1.phone == "010-1111-2222" and u1.display_name == "대한정밀"
    assert set(u2.partners.values_list("card_code", flat=True)) == {"V1003", "V1004"}
    assert ActivityLog.objects.filter(action="user_create", target="newvendor2", detail__via="excel").exists()

    # 화면의 임시 비밀번호로 로그인되고, 엑셀에도 같은 비밀번호가 있음
    pw = re.findall(r"<code>([^<]+)</code>", body)
    assert len(pw) == 2 and u1.check_password(pw[0])
    data = re.search(r"base64,([A-Za-z0-9+/=]+)", body).group(1)
    ws = load_workbook(BytesIO(base64.b64decode(data))).active
    assert ws.cell(2, 1).value == "newvendor1" and ws.cell(2, 5).value == pw[0]

    # 같은 미리 보기를 다시 보내도 두 번 만들지 않음
    resp = client.post(reverse("accounts:user_upload"), {"do_create": "1", "payload": payload})
    assert "이미 만들어진 아이디" in resp.content.decode()
    assert User.objects.filter(username__startswith="newvendor").count() == 2


def test_any_bad_row_rejects_whole_file(client, login, users):
    login(users["admin"])
    BusinessPartner.objects.filter(card_code="V1005").update(active=False)
    f = _xlsx([
        ["okvendor", "정상업체", None, None, "V1002"],
        ["SUP1", "중복", None, None, "V1002"],  # 기존 sup1과 대소문자만 다름
        ["123-45-67890", "사업자번호", None, None, "V1002"],
        ["dupe", "중복1", "not-an-email", None, "V9999"],
        ["dupe", "중복2", None, None, "V1005"],
        ["noname", None, None, None, None],
    ])
    body = _upload(client, f).content.decode()
    assert "계정을 만들지 않았습니다" in body
    assert "3번째 줄: 아이디 SUP1은(는) 이미 있습니다" in body
    assert "사업자번호 형태" in body
    assert "이메일 not-an-email이(가) 올바르지 않습니다" in body
    assert "거래처코드 V9999이(가) ERP에 없습니다" in body
    assert "파일에 두 번 있습니다" in body
    assert "사용 중지된 거래처" in body
    assert "7번째 줄: 이름(회사명이나 담당자명)이 비어 있습니다, 거래처코드가 비어 있습니다" in body
    assert not User.objects.filter(username="okvendor").exists()


@pytest.mark.parametrize("headers,name,msg", [
    (["아이디", "이름"], "v.xlsx", "첫 줄은 제목 줄이어야 합니다"),
    (HEADERS + ["비고"], "v.xlsx", "다섯 칸만 올릴 수 있습니다"),
    (HEADERS, "v.csv", "엑셀 파일(.xlsx)만"),
])
def test_bad_file_shape(client, login, users, headers, name, msg):
    login(users["admin"])
    row = ["x1", "가", None, None, "V1002"] + (["메모"] if len(headers) > 5 else [])
    body = _upload(client, _xlsx([row], headers=headers, name=name)).content.decode()
    assert msg in body


def test_tampered_payload_rejected(client, login, users):
    login(users["admin"])
    resp = client.post(reverse("accounts:user_upload"), {"do_create": "1", "payload": "bad"})
    assert resp.status_code == 302
    assert User.objects.filter(role=Role.VENDOR).count() == 3


def test_user_list_has_upload_button(client, login, users):
    login(users["admin"])
    assert reverse("accounts:user_upload") in client.get(reverse("accounts:user_list")).content.decode()
