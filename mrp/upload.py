"""MRP 등록 화면 엑셀 올리기: 품목코드(생산오더번호 MRP는 생산오더번호), 필요수량, 필요일 세 칸만.

- 첫 줄은 제목 줄(품목코드, 필요수량, 필요일)
- 넷째 칸(D열) 이후에 값이 하나라도 있으면 파일 전체를 받지 않음
- 품목코드가 ERP 품목에 없거나, 수량·날짜가 잘못된 줄이 하나라도 있으면 파일 전체를 받지 않음
- 생산오더번호 MRP: 생산오더가 ERP에 없거나 마감·취소됐거나 같은 오더가 두 번 있으면 받지 않음.
  필요수량·필요일은 비워도 되고, 비우면 오더의 남은 수량과 완료예정일을 채움
"""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from sap.models import Item

HEADERS = ["품목코드", "필요수량", "필요일"]
ORDER_HEADERS = ["생산오더번호", "필요수량", "필요일"]
MAX_ROWS = 500


class UploadError(Exception):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


def _blank(v):
    return v is None or (isinstance(v, str) and not v.strip())


def _date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip().replace(".", "-").replace("/", "-")
    try:
        return date.fromisoformat(s)
    except ValueError:
        pass
    parts = s.split("-")
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        try:
            return date(int(parts[0]), int(parts[1]), int(parts[2]))
        except ValueError:
            return None
    return None


def _qty(v):
    if isinstance(v, bool):
        return None
    try:
        q = Decimal(str(v).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return q if q > 0 else None


def _order_num(v):
    if isinstance(v, bool) or _blank(v):
        return None
    if isinstance(v, float):
        return int(v) if v.is_integer() and v > 0 else None
    s = str(v).strip()
    return int(s) if s.isdigit() and int(s) > 0 else None


def parse(f, orders=False):
    """올린 파일 → [{"item_code", "quantity", "need_date"}] (orders=True면 "order_num"도).
    문제가 있으면 UploadError(줄별 오류 목록)."""
    headers = ORDER_HEADERS if orders else HEADERS
    from openpyxl import load_workbook

    name = (getattr(f, "name", "") or "").lower()
    if not name.endswith((".xlsx", ".xlsm")):
        raise UploadError(["엑셀 파일(.xlsx)만 올릴 수 있습니다."])
    try:
        wb = load_workbook(f, read_only=True, data_only=True)
    except Exception:
        raise UploadError(["엑셀 파일을 열 수 없습니다. 양식 파일에 적어 올려 주세요."])
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    rows = [list(r) for r in rows]
    while rows and all(_blank(v) for v in rows[-1]):
        rows.pop()
    if not rows:
        raise UploadError(["빈 파일입니다."])

    errors = []
    # 세 칸을 넘는 값이 있으면 받지 않음
    extra = [i + 1 for i, r in enumerate(rows) if any(not _blank(v) for v in r[3:])]
    if extra:
        errors.append(f"{', '.join(headers)} 세 칸만 올릴 수 있습니다. 넷째 칸 이후에 값이 있는 줄: "
                      f"{', '.join(map(str, extra[:10]))}{' 등' if len(extra) > 10 else ''}")
        raise UploadError(errors)
    head = [str(v).strip() if v is not None else "" for v in (rows[0] + [None] * 3)[:3]]
    if head != headers:
        raise UploadError([f"첫 줄은 제목 줄이어야 합니다: {', '.join(headers)} (지금: {', '.join(h or '(빈칸)' for h in head)})"])

    body = [(i + 1, (r + [None] * 3)[:3]) for i, r in enumerate(rows[1:], start=1)]
    body = [(n, r) for n, r in body if not all(_blank(v) for v in r)]
    if not body:
        raise UploadError(["제목 줄 아래에 품목이 없습니다." if not orders else "제목 줄 아래에 생산오더가 없습니다."])
    if len(body) > MAX_ROWS:
        raise UploadError([f"한 번에 {MAX_ROWS}줄까지 올릴 수 있습니다."])
    if orders:
        return _parse_orders(body)

    codes = {str(r[0]).strip() for _, r in body if not _blank(r[0])}
    known = set(Item.objects.filter(item_code__in=codes).values_list("item_code", flat=True))
    out = []
    for n, (code, qty, need) in body:
        code = "" if _blank(code) else str(code).strip()
        row_err = []
        if not code:
            row_err.append("품목코드가 비어 있습니다")
        elif code not in known:
            row_err.append(f"품목코드 {code}이(가) ERP에 없습니다")
        q = None if _blank(qty) else _qty(qty)
        if q is None:
            row_err.append("필요수량은 0보다 큰 숫자여야 합니다")
        d = None if _blank(need) else _date(need)
        if d is None:
            row_err.append("필요일은 2027-01-15 같은 날짜여야 합니다")
        if row_err:
            errors.append(f"{n + 1}번째 줄: " + ", ".join(row_err))
        else:
            out.append({"item_code": code, "quantity": q, "need_date": d})
    if errors:
        raise UploadError(errors)
    return out


def _parse_orders(body):
    from . import services

    nums = {_order_num(r[0]) for _, r in body} - {None}
    try:
        found = services.read_orders(nums) if nums else {}
    except Exception as exc:
        raise UploadError([f"ERP에서 생산오더를 읽지 못했습니다: {type(exc).__name__}: {exc}"])
    errors, out, seen = [], [], set()
    for n, (raw, qty, need) in body:
        row_err = []
        num = _order_num(raw)
        if num is None:
            row_err.append("생산오더번호가 비어 있습니다" if _blank(raw) else "생산오더번호는 숫자여야 합니다")
        else:
            problem = services.order_problem(num, found.get(num))
            if problem is None and num in seen:
                problem = f"생산오더 {num}이(가) 두 번 있습니다"
            if problem:
                row_err.append(problem)
            seen.add(num)
        q = None
        if not _blank(qty):
            q = _qty(qty)
            if q is None:
                row_err.append("필요수량은 0보다 큰 숫자여야 합니다 (비우면 남은 수량)")
        d = None
        if not _blank(need):
            d = _date(need)
            if d is None:
                row_err.append("필요일은 2027-01-15 같은 날짜여야 합니다 (비우면 완료예정일)")
        if row_err:
            errors.append(f"{n + 1}번째 줄: " + ", ".join(row_err))
            continue
        o = found[num]
        out.append({"order_num": num, "item_code": o.get("ItemCode") or "",
                    "quantity": q if q is not None else services.order_remaining(o),
                    "need_date": d or services.order_due(o)})
    if errors:
        raise UploadError(errors)
    return out


def template_workbook(orders=False):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "MRP 올리기"
    ws.append(ORDER_HEADERS if orders else HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for col, w in zip("ABC", [18, 12, 14]):
        ws.column_dimensions[col].width = w
    return wb
