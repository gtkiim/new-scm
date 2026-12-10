from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from analysis import services
from sap.models import BusinessPartner, PurchaseOrder, PurchaseOrderLine


_entry = [100]


def po(partner, day, lines, status=PurchaseOrder.Status.CLOSED, cur="KRW"):
    """lines: [(품목코드, 수량, 단가)]"""
    _entry[0] += 1
    p = PurchaseOrder.objects.create(
        doc_entry=_entry[0], doc_num=_entry[0], partner=partner, doc_date=day, doc_due_date=day,
        status=status, currency=cur, doc_total=sum(q * pr for _, q, pr in lines),
    )
    for i, (code, qty, price) in enumerate(lines):
        PurchaseOrderLine.objects.create(
            po=p, line_num=i, item_code=code, description=f"{code} 이름", quantity=qty, open_qty=0,
            price=Decimal(str(price)), line_total=Decimal(str(qty * price)), unit="EA",
        )
    return p


@pytest.fixture
def vendors(db):
    a = BusinessPartner.objects.create(card_code="A01", card_name="가나상사")
    b = BusinessPartner.objects.create(card_code="B01", card_name="다라산업")
    c = BusinessPartner.objects.create(card_code="C01", card_name="마바화학")
    return a, b, c


@pytest.mark.parametrize("d_from,d_to,mode,expected", [
    (date(2026, 12, 1), date(2026, 12, 10), "prev", (date(2026, 11, 1), date(2026, 11, 10))),
    (date(2026, 10, 1), date(2026, 12, 31), "prev", (date(2026, 7, 1), date(2026, 9, 30))),
    (date(2026, 3, 1), date(2026, 3, 31), "prev", (date(2026, 2, 1), date(2026, 2, 28))),
    (date(2026, 12, 5), date(2026, 12, 18), "prev", (date(2026, 11, 21), date(2026, 12, 4))),
    (date(2026, 1, 1), date(2026, 12, 10), "year", (date(2025, 1, 1), date(2025, 12, 10))),
    (date(2024, 2, 1), date(2024, 2, 29), "year", (date(2023, 2, 1), date(2023, 2, 28))),
])
def test_compare_period(d_from, d_to, mode, expected):
    assert services.compare_period(d_from, d_to, mode) == expected


def test_spend_by_vendor_compares_periods(vendors):
    a, b, c = vendors
    po(a, date(2026, 11, 3), [("X1", 10, 1000)])              # 이번 10,000
    po(a, date(2026, 11, 20), [("X1", 5, 1000), ("X2", 1, 500)])  # 이번 5,500
    po(a, date(2026, 10, 15), [("X1", 10, 1000)])             # 비교 10,000
    po(b, date(2026, 11, 10), [("Y1", 1, 3000)])              # 신규
    po(c, date(2026, 10, 5), [("Z1", 2, 1000)])               # 이번엔 없음
    po(c, date(2026, 11, 5), [("Z1", 100, 1000)], status=PurchaseOrder.Status.CANCELED)  # 취소는 뺌
    rows, totals = services.spend_by_vendor(date(2026, 11, 1), date(2026, 11, 30), date(2026, 10, 1), date(2026, 10, 31))
    by = {r.code: r for r in rows}
    assert [r.code for r in rows] == ["A01", "B01", "C01"]  # 금액 큰 순
    assert by["A01"].amount == 15500 and by["A01"].orders == 2 and by["A01"].prev_amount == 10000
    assert by["A01"].diff == 5500 and round(by["A01"].rate, 1) == 55.0
    assert by["B01"].rate is None and by["B01"].prev_amount == 0
    assert by["C01"].amount == 0 and by["C01"].rate == -100
    (t,) = totals
    assert t.amount == 18500 and t.prev_amount == 12000 and t.vendors == 2
    assert round(by["A01"].share + by["B01"].share, 6) == 100
    rows, _ = services.spend_by_vendor(date(2026, 11, 1), date(2026, 11, 30), date(2026, 10, 1), date(2026, 10, 31), sort="-rate")
    assert [r.code for r in rows] == ["A01", "C01", "B01"]  # 신규는 맨 뒤


def test_price_changes(vendors):
    a, b, _ = vendors
    po(a, date(2026, 9, 1), [("X1", 1, 1000), ("X2", 1, 200)])
    po(a, date(2026, 10, 1), [("X1", 1, 1000)])           # 그대로
    po(a, date(2026, 11, 2), [("X1", 1, 1100), ("X2", 1, 180)])  # X1 +10%, X2 -10%
    po(a, date(2026, 11, 20), [("X1", 1, 1100)])          # 그대로
    po(a, date(2026, 11, 25), [("X1", 1, 900)], status=PurchaseOrder.Status.CANCELED)  # 취소는 뺌
    po(b, date(2026, 11, 3), [("X1", 1, 700)])            # 다른 업체의 같은 품목은 따로 봄
    po(b, date(2026, 12, 3), [("X1", 1, 770)])            # 기간 밖

    changes = services.price_changes(date(2026, 11, 1), date(2026, 11, 30))
    got = {(c.partner_code, c.item_code): c for c in changes}
    assert set(got) == {("A01", "X1"), ("A01", "X2")}
    x1 = got[("A01", "X1")]
    assert (x1.old_price, x1.new_price, x1.old_date, x1.new_date) == (1000, 1100, date(2026, 10, 1), date(2026, 11, 2))
    assert round(x1.rate, 1) == 10.0 and x1.up
    assert round(got[("A01", "X2")].rate, 1) == -10.0 and not got[("A01", "X2")].up

    assert [c.item_code for c in services.price_changes(date(2026, 11, 1), date(2026, 11, 30), direction="up")] == ["X1"]
    assert [c.item_code for c in services.price_changes(date(2026, 11, 1), date(2026, 11, 30), direction="down")] == ["X2"]
    assert services.price_changes(date(2026, 11, 1), date(2026, 12, 31), partner="B01")[0].rate == pytest.approx(10)
    s = services.price_summary(changes)
    assert s["count"] == 2 and s["up"] == 1 and s["down"] == 1 and s["vendors"] == 1


def test_pages_for_buyer_only(users, login):
    client = login(users["buyer"])
    for name in ["analysis:spend", "analysis:prices"]:
        r = client.get(reverse(name))
        assert r.status_code == 200
    r = client.get(reverse("analysis:spend"), {"p": "this_year", "compare": "year", "o": "-diff"})
    assert r.status_code == 200 and r.context["rows"]
    r = client.get(reverse("analysis:prices"), {"date_from": "2020-01-01", "date_to": "2030-01-01", "dir": "up"})
    assert r.status_code == 200 and all(c.up for c in r.context["changes"])
    for name in ["analysis:spend_export", "analysis:prices_export"]:
        r = client.get(reverse(name), {"p": "this_year"})
        assert r.status_code == 200 and r["Content-Type"].startswith("application/vnd.openxml")
    assert "구매분석" in client.get(reverse("dashboard:home")).content.decode()

    for role in ["sup1", "admin"]:
        c = login(users[role])
        assert c.get(reverse("analysis:spend")).status_code == 403
        assert c.get(reverse("analysis:prices")).status_code == 403


def test_bad_dates_fall_back(users, login):
    client = login(users["buyer"])
    r = client.get(reverse("analysis:spend"), {"date_from": "abc", "date_to": "2026-13-40"})
    assert r.status_code == 200
    r = client.get(reverse("analysis:spend"), {"date_from": "2026-12-10", "date_to": "2026-11-01"})
    assert r.context["date_from"] < r.context["date_to"]
