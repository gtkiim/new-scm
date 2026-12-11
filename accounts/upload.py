"""시스템관리자: 외주업체 계정을 엑셀로 한꺼번에 만들기.

- 첫 시트 첫 줄은 제목 줄: 아이디, 이름, 이메일, 연락처, 거래처코드
- 거래처코드는 여러 개면 쉼표로 나눔 (예: V1001, V1002)
- 한 줄이라도 문제가 있으면 파일 전체를 받지 않음 (아이디 중복, 없는 거래처코드, 잘못된 이메일 등)
- 만드는 계정은 모두 외주업체 역할, 사용, 첫 로그인 때 비밀번호 변경
"""

import re

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from sap.models import BusinessPartner

from .models import User

HEADERS = ["아이디", "이름", "이메일", "연락처", "거래처코드"]
MAX_ROWS = 300
USERNAME_RE = re.compile(r"^[\w.@+-]+$")


class UploadError(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


def _blank(v):
    return v is None or (isinstance(v, str) and not v.strip())


def _text(v):
    if _blank(v):
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _codes(v):
    s = _text(v)
    return [c.strip() for c in re.split(r"[,;/\n]", s) if c.strip()]


def is_business_number(username):
    digits = username.replace("-", "")
    return digits.isdigit() and len(digits) == 10


def parse(f):
    """올린 파일 → [{"username", "display_name", "email", "phone", "partner_codes"}].
    문제가 있으면 UploadError(줄별 오류 목록)."""
    from openpyxl import load_workbook

    name = (getattr(f, "name", "") or "").lower()
    if not name.endswith((".xlsx", ".xlsm")):
        raise UploadError(["엑셀 파일(.xlsx)만 올릴 수 있습니다."])
    try:
        wb = load_workbook(f, read_only=True, data_only=True)
    except Exception:
        raise UploadError(["엑셀 파일을 열 수 없습니다. 양식 파일에 적어 올려 주세요."])
    ws = wb.worksheets[0]
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    wb.close()
    while rows and all(_blank(v) for v in rows[-1]):
        rows.pop()
    if not rows:
        raise UploadError(["빈 파일입니다."])

    n_col = len(HEADERS)
    head = [_text(v) for v in (rows[0] + [None] * n_col)[:n_col]]
    if head != HEADERS:
        raise UploadError([f"첫 줄은 제목 줄이어야 합니다: {', '.join(HEADERS)} "
                           f"(지금: {', '.join(h or '(빈칸)' for h in head)})"])
    extra = [i + 1 for i, r in enumerate(rows) if any(not _blank(v) for v in r[n_col:])]
    if extra:
        raise UploadError([f"{', '.join(HEADERS)} 다섯 칸만 올릴 수 있습니다. 여섯째 칸 이후에 값이 있는 줄: "
                           f"{', '.join(map(str, extra[:10]))}{' 등' if len(extra) > 10 else ''}"])

    body = [(i + 1, (r + [None] * n_col)[:n_col]) for i, r in enumerate(rows[1:], start=1)]
    body = [(n, r) for n, r in body if not all(_blank(v) for v in r)]
    if not body:
        raise UploadError(["제목 줄 아래에 업체가 없습니다."])
    if len(body) > MAX_ROWS:
        raise UploadError([f"한 번에 {MAX_ROWS}줄까지 올릴 수 있습니다."])

    # 대소문자만 다른 기존 아이디도 막음
    taken = {u.lower() for u in User.objects.values_list("username", flat=True)}
    all_codes = {c for _, r in body for c in _codes(r[4])}
    partners = {p.card_code: p for p in BusinessPartner.objects.filter(card_code__in=all_codes)}

    errors, out, seen = [], [], set()
    for n, (username, display_name, email, phone, codes) in body:
        username, display_name, email, phone = _text(username), _text(display_name), _text(email), _text(phone)
        codes = _codes(codes)
        row_err = []
        if not username:
            row_err.append("아이디가 비어 있습니다")
        elif len(username) > 150 or not USERNAME_RE.match(username):
            row_err.append("아이디는 영문, 숫자, @ . + - _ 만 쓸 수 있습니다")
        elif is_business_number(username):
            row_err.append("사업자번호 형태의 아이디는 쓸 수 없습니다")
        elif username.lower() in taken:
            row_err.append(f"아이디 {username}은(는) 이미 있습니다")
        elif username.lower() in seen:
            row_err.append(f"아이디 {username}이(가) 파일에 두 번 있습니다")
        if username:
            seen.add(username.lower())
        if not display_name:
            row_err.append("이름(회사명이나 담당자명)이 비어 있습니다")
        elif len(display_name) > 100:
            row_err.append("이름은 100자까지 쓸 수 있습니다")
        if email:
            try:
                validate_email(email)
            except ValidationError:
                row_err.append(f"이메일 {email}이(가) 올바르지 않습니다")
        if len(phone) > 40:
            row_err.append("연락처는 40자까지 쓸 수 있습니다")
        if not codes:
            row_err.append("거래처코드가 비어 있습니다")
        for c in codes:
            p = partners.get(c)
            if p is None:
                row_err.append(f"거래처코드 {c}이(가) ERP에 없습니다")
            elif not p.active:
                row_err.append(f"거래처 {c}({p.card_name})는 ERP에서 사용 중지된 거래처입니다")
        if row_err:
            errors.append(f"{n}번째 줄: " + ", ".join(row_err))
        else:
            out.append({"username": username, "display_name": display_name, "email": email, "phone": phone,
                        "partner_codes": list(dict.fromkeys(codes))})
    if errors:
        raise UploadError(errors)
    return out


def template_workbook():
    """올리기 양식. 둘째 시트에 쓸 수 있는 거래처 목록을 넣어 둠."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "업체 계정 올리기"
    ws.append(HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for col, w in zip("ABCDE", [24, 20, 28, 16, 24]):
        ws.column_dimensions[col].width = w
    ws2 = wb.create_sheet("거래처 목록(참고)")
    ws2.append(["거래처코드", "회사명", "이미 연결된 계정"])
    for c in ws2[1]:
        c.font = Font(bold=True)
    linked = {}
    for code, username in User.partners.through.objects.values_list("businesspartner_id", "user__username"):
        linked.setdefault(code, []).append(username)
    for p in BusinessPartner.objects.filter(active=True).order_by("card_name"):
        ws2.append([p.card_code, p.card_name, ", ".join(sorted(linked.get(p.card_code, [])))])
    for col, w in zip("ABC", [14, 32, 30]):
        ws2.column_dimensions[col].width = w
    return wb


def result_workbook(created):
    """만든 계정과 임시 비밀번호. 화면에서 한 번만 내려받음 (서버에 남기지 않음)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "임시 비밀번호"
    ws.append(["아이디", "이름", "이메일", "거래처", "임시 비밀번호"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in created:
        ws.append([r["username"], r["display_name"], r["email"], r["partners"], r["password"]])
    for col, w in zip("ABCDE", [24, 20, 28, 36, 18]):
        ws.column_dimensions[col].width = w
    return wb
