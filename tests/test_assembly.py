from datetime import date
from decimal import Decimal as D

import pytest
from django.urls import reverse

from mrp import assembly
from mrp.models import AssemblyPriority

pytestmark = pytest.mark.django_db


def order(num, due, planned, done=0, vendor="", status="R", item="FG"):
    return {"DocEntry": num, "DocNum": num, "ItemCode": item, "ProdName": item, "PlannedQty": planned, "CmpltQty": done,
            "DueDate": due, "Status": status, "U_Vendor": vendor}


def line(entry, code, planned, issued=0):
    return {"DocEntry": entry, "LineNum": 0, "ItemCode": code, "PlannedQty": planned, "IssuedQty": issued}


def stock(code, on_hand, mtd="B", on_order=0, committed=0):
    return {"ItemCode": code, "ItemName": code + " 이름", "InvntryUom": "EA", "OnHand": on_hand, "PrcrmntMtd": mtd,
            "OnOrder": on_order, "IsCommited": committed}


def by_num(rows):
    return {r.doc_num: r for r in rows}


def test_earlier_due_gets_stock_first_and_states():
    rows = assembly.calculate(
        [order(2, date(2027, 1, 20), 100), order(1, date(2027, 1, 10), 100), order(3, date(2027, 1, 30), 100)],
        [line(1, "A", 200), line(2, "A", 200), line(3, "A", 200), line(1, "B", 100), line(2, "B", 100), line(3, "B", 100)],
        [stock("A", 300), stock("B", 1000)],
    )
    assert [r.doc_num for r in rows] == [1, 2, 3]  # 납기순 배정
    r = by_num(rows)
    assert r[1].max_qty == 100 and r[1].state == assembly.READY and r[1].shortages == []
    assert r[2].max_qty == 50 and r[2].state == assembly.PARTIAL
    (s,) = r[2].shortages
    assert s.item_code == "A" and s.available == 100 and s.need == 200 and s.short == 100 and s.limiting and not s.make
    assert r[3].max_qty == 0 and r[3].state == assembly.BLOCKED and r[3].shortages[0].available == 0


def test_priority_beats_due_date():
    rows = assembly.calculate(
        [order(1, date(2027, 1, 10), 10), order(2, date(2027, 3, 1), 10)],
        [line(1, "A", 10), line(2, "A", 10)],
        [stock("A", 10)],
        priorities={2: 1},
    )
    r = by_num(rows)
    assert r[2].seq == 1 and r[2].state == assembly.READY and r[2].priority == 1
    assert r[1].seq == 2 and r[1].state == assembly.BLOCKED


def test_remaining_uses_unissued_material_and_vendor_names():
    # 남은 수량 60 (100-40), 자재는 계획 200 중 80 출고 → 남은 120 = 1개당 2
    rows = assembly.calculate(
        [order(1, date(2027, 1, 10), 100, done=40, vendor="V9"), order(2, date(2027, 1, 11), 5),
         order(3, date(2027, 1, 12), 5, status="L")],
        [line(1, "S", 200, issued=80), line(2, "S", 10)],
        [stock("S", 70, mtd="M")],
        vendor_names={"V9": "(주)청솔"},
    )
    r = by_num(rows)
    assert 3 not in r  # 마감 오더는 뺌
    assert r[1].remaining == 60 and r[1].max_qty == 35 and r[1].vendor_name == "(주)청솔"
    assert r[1].shortages[0].make  # 조달방법 생산
    assert r[2].vendor_name == assembly.IN_HOUSE and r[2].max_qty == 0
    assert r[2].shortages[0].available == 0


def test_order_without_material_lines_is_blocked():
    (r,) = assembly.calculate([order(1, date(2027, 1, 10), 10)], [], [])
    assert r.no_lines and r.state == assembly.BLOCKED


def test_page_for_buyer_and_menu(users, login):
    c = login(users["buyer"])
    res = c.get(reverse("mrp:asm_list"))
    assert res.status_code == 200
    html = res.content.decode()
    assert "조립가능" in html and "바로 가능" in html and "불가능" in html
    labels = [g["label"] for g in res.context["MENU"]]
    assert labels.index("조립가능") == labels.index("생산 MRP") + 1
    rows = [e["order"] for b in res.context["bands"] for e in b["entries"] if "order" in e]
    assert rows and all(r.vendor_name for r in rows)
    for sort in ["due", "seq", "doc"]:
        assert c.get(reverse("mrp:asm_list"), {"sort": sort}).status_code == 200


def test_vendor_cannot_open(users, login):
    c = login(users["sup1"])
    assert c.get(reverse("mrp:asm_list")).status_code == 403


def test_priority_save_clear_and_reorder(users, login):
    c = login(users["buyer"])
    rows = [e["order"] for b in c.get(reverse("mrp:asm_list"), {"sort": "seq"}).context["bands"]
            for e in b["entries"] if "order" in e]
    last = max(rows, key=lambda r: r.seq)
    res = c.post(reverse("mrp:asm_priority"), {"doc_num": last.doc_num, "priority": "1", "next": "/mrp/assembly/?sort=seq"})
    assert res.status_code == 302 and res["Location"] == "/mrp/assembly/?sort=seq"
    assert AssemblyPriority.objects.get(doc_num=last.doc_num).priority == 1
    rows = [e["order"] for b in c.get(reverse("mrp:asm_list")).context["bands"] for e in b["entries"] if "order" in e]
    assert next(r for r in rows if r.doc_num == last.doc_num).seq == 1
    c.post(reverse("mrp:asm_priority"), {"doc_num": last.doc_num, "priority": "abc"})
    assert AssemblyPriority.objects.get(doc_num=last.doc_num).priority == 1
    c.post(reverse("mrp:asm_priority"), {"doc_num": last.doc_num, "priority": "5"})  # 긴급·우선·보통 말고는 안 받음
    assert AssemblyPriority.objects.get(doc_num=last.doc_num).priority == 1
    c.post(reverse("mrp:asm_priority"), {"doc_num": last.doc_num, "priority": ""})
    assert not AssemblyPriority.objects.exists()
    AssemblyPriority.objects.create(doc_num=1, priority=3)
    c.post(reverse("mrp:asm_priority_clear"), {"next": "https://evil.example/"})
    assert not AssemblyPriority.objects.exists()


def test_erp_error_shows_message(users, login, monkeypatch):
    def boom(source=None):
        raise ConnectionError("down")

    monkeypatch.setattr(assembly, "load", boom)
    res = login(users["buyer"]).get(reverse("mrp:asm_list"))
    assert res.status_code == 200 and "ERP에서 생산오더를 읽지 못했습니다" in res.content.decode()


def test_shortage_shows_sap_stock_on_order_committed_available():
    (r,) = assembly.calculate([order(1, date(2027, 1, 10), 10)], [line(1, "A", 20)],
                              [stock("A", 5, on_order=30, committed=12)])
    (s,) = r.shortages
    assert (s.on_hand, s.on_order, s.committed) == (5, 30, 12)
    assert s.sap_available == 23  # 5 - 12 + 30


def test_page_shows_sap_columns(users, login):
    html = login(users["buyer"]).get(reverse("mrp:asm_list")).content.decode()
    for label in ["재고</th>", "구매</th>", "약정</th>", "가용</th>"]:
        assert label in html


def test_due_signal():
    today = date(2027, 1, 1)
    assert assembly.due_signal(date(2027, 1, 16), today) == "green"  # 15일
    assert assembly.due_signal(date(2027, 1, 15), today) == "yellow"  # 14일
    assert assembly.due_signal(date(2027, 1, 9), today) == "yellow"  # 8일
    assert assembly.due_signal(date(2027, 1, 8), today) == "red"  # 7일
    assert assembly.due_signal(date(2026, 12, 20), today) == "red"  # 지남
    assert assembly.due_signal(None, today) == ""


def test_page_shows_due_signals(users, login):
    html = login(users["buyer"]).get(reverse("mrp:asm_list")).content.decode()
    assert 'class="asm-sig ' in html


def test_vendor_falls_back_to_item_master_default_vendor():
    rows = assembly.calculate(
        [order(1, date(2027, 1, 10), 1, vendor="V1", item="FG1"), order(2, date(2027, 1, 11), 1, item="FG1"),
         order(3, date(2027, 1, 12), 1, item="FG2")],
        [], [dict(stock("FG1", 0), U_MrpVendor="V2"), stock("FG2", 0)],
        vendor_names={"V1": "일번", "V2": "이번"},
    )
    r = by_num(rows)
    assert (r[1].vendor_name, r[1].vendor_from) == ("일번", "생산오더")
    assert (r[2].vendor_name, r[2].vendor_from) == ("이번", "품목 마스터")
    assert (r[3].vendor_name, r[3].vendor_from) == (assembly.IN_HOUSE, "")


def test_kind_from_item_properties_skips_default_names():
    props = {1: "스킨케어", 2: "품목 등록정보 2", 3: "선케어", 4: "", 5: "품목등록정보5", 6: "Items Property 6"}
    assert assembly.property_names(props) == {1: "스킨케어", 3: "선케어"}
    kinds = assembly.item_kinds({"FG1": [3, 1, 2], "FG2": [2, 4]}, props)
    assert kinds == {"FG1": ["스킨케어", "선케어"], "FG2": []}
    rows = assembly.calculate(
        [order(1, date(2027, 1, 10), 1, item="FG1"), order(2, date(2027, 1, 11), 1, item="FG2")],
        [], [stock("FG1", 0), stock("FG2", 0)], kinds=kinds,
    )
    r = by_num(rows)
    assert r[1].kind == "스킨케어" and r[1].kinds == ["스킨케어", "선케어"] and r[2].kind == assembly.NO_KIND


def test_kind_grouping_and_filter(users, login):
    c = login(users["buyer"])
    res = c.get(reverse("mrp:asm_list"))
    assert res.context["sort"] == "kind"
    kinds = res.context["kinds"]
    names = {k["name"] for k in kinds}
    assert not any("등록정보" in n for n in names)
    # 품목 마스터에서 이름을 붙인 등록정보는 오더가 없어도 모두 보이고(번호 순), 없는 것은 0
    assert [k["name"] for k in kinds][:4] == ["스킨케어", "선케어", "클렌징", "마스크팩"]
    assert {"OEM", "수출용"} <= names and len(kinds) >= 14
    assert next(k for k in kinds if k["name"] == "OEM")["count"] == 0
    groups = [e["group"] for b in res.context["bands"] for e in b["entries"] if "group" in e]
    assert set(groups) <= names
    one = next(k for k in kinds if k["count"])
    res1 = c.get(reverse("mrp:asm_list"), {"kind": one["name"]})
    rows = [e["order"] for b in res1.context["bands"] for e in b["entries"] if "order" in e]
    assert len(rows) == one["count"] and all(one["name"] in r.kinds for r in rows)
    res = c.get(reverse("mrp:asm_list"), {"kind": "없는 품종"})
    assert not [e for b in res.context["bands"] for e in b["entries"]]
    assert "asm-pick-list" in res.content.decode()


def test_kind_sort_hides_no_kind_until_show_all(users, login, monkeypatch):
    from sap.sources import mock
    monkeypatch.setattr(mock, "MOCK_PROPERTY_FLAGS", {"FG-20005": [2], "FG-20006": [3]})
    c = login(users["buyer"])

    def orders(res):
        return [e["order"] for b in res.context["bands"] for e in b["entries"] if "order" in e]

    res = c.get(reverse("mrp:asm_list"))
    shown = orders(res)
    assert shown and all(r.kinds for r in shown)
    hidden = res.context["hidden_no_kind"]
    assert hidden > 0 and "모두 보기" in res.content.decode()
    res = c.get(reverse("mrp:asm_list") + res.context["toggle_all_url"])
    assert res.context["show_all"] and len(orders(res)) == len(shown) + hidden
    # 다른 정렬에서는 원래대로 모두 보임
    res = c.get(reverse("mrp:asm_list"), {"sort": "due"})
    assert len(orders(res)) == len(shown) + hidden


def test_priority_levels_urgent_then_high_then_normal_by_due():
    orders = [order(1, date(2027, 1, 1), 10), order(2, date(2027, 3, 1), 10), order(3, date(2027, 2, 1), 10), order(4, date(2027, 4, 1), 10)]
    lines = [line(o["DocEntry"], "A", 10) for o in orders]
    rows = by_num(assembly.calculate(orders, lines, [stock("A", 100)], {4: assembly.URGENT, 2: assembly.HIGH, 3: assembly.HIGH}))
    assert [rows[n].seq for n in (4, 3, 2, 1)] == [1, 2, 3, 4]  # 긴급 → 우선(납기순 3, 2) → 보통
    assert (rows[4].priority_label, rows[3].priority_label, rows[1].priority_label) == ("긴급", "우선", "보통")
    assert (rows[4].priority_class, rows[1].priority_class) == ("urgent", "normal")


def test_priority_select_on_page(users, login):
    c = login(users["buyer"])
    rows = [e["order"] for b in c.get(reverse("mrp:asm_list")).context["bands"] for e in b["entries"] if "order" in e]
    c.post(reverse("mrp:asm_priority"), {"doc_num": rows[0].doc_num, "priority": "2"})
    html = c.get(reverse("mrp:asm_list")).content.decode()
    assert 'class="asm-pri high"' in html and ">긴급</option>" in html and 'type="number"' not in html


class KindSource:
    def item_properties(self):
        return {1: "스킨케어", 2: "품목 등록정보 2", 3: "선케어", 4: "OEM"}

    def property_items(self, numbers):
        assert sorted(numbers) == [1, 3, 4]  # 기본 이름은 묻지 않음
        return [
            {"ItemCode": "B2", "ItemName": "비", "InvntryUom": "EA", "PrcrmntMtd": "M", "OnHand": 5, "validFor": "Y", "frozenFor": "N", "Props": [1, 3]},
            {"ItemCode": "A1", "ItemName": "에이", "InvntryUom": "EA", "PrcrmntMtd": "B", "OnHand": 0, "validFor": "N", "frozenFor": "N", "Props": [1]},
        ]

    def open_production_orders(self):
        return [order(1, date(2027, 1, 1), 10, item="B2"), order(2, date(2027, 1, 2), 10, done=10, item="B2"),
                order(3, date(2027, 1, 3), 5, item="B2")]

    def close(self):
        pass


def test_load_kinds_groups_items_by_property():
    kinds = assembly.load_kinds(KindSource())
    assert [(k["num"], k["name"]) for k in kinds] == [(1, "스킨케어"), (3, "선케어"), (4, "OEM")]
    skin, sun, oem = kinds
    assert [i.item_code for i in skin["items"]] == ["A1", "B2"]
    a1, b2 = skin["items"]
    assert not a1.active and b2.make and b2.kinds == ["스킨케어", "선케어"] and b2.open_orders == 2  # 다 만든 오더는 뺌
    assert [i.item_code for i in sun["items"]] == ["B2"] and oem["items"] == []


def test_kind_list_page_and_menu(users, login):
    c = login(users["buyer"])
    res = c.get(reverse("mrp:asm_kinds"))
    assert res.status_code == 200
    asm = next(g for g in res.context["MENU"] if g["label"] == "조립가능")
    assert [i["label"] for i in asm["items"]] == ["조립가능 조회", "품종 리스트"]
    kinds = res.context["kinds"]
    assert [k["name"] for k in kinds][:4] == ["스킨케어", "선케어", "클렌징", "마스크팩"]
    assert not any("등록정보" in k["name"] for k in kinds)
    cur = res.context["current"]
    assert cur["count"] and res.context["items"]
    for k in kinds:
        r = c.get(reverse("mrp:asm_kinds"), {"kind": k["num"]})
        assert r.context["current"]["num"] == k["num"]
        assert all(k["name"] in i.kinds for i in r.context["items"])
    first = res.context["items"][0]
    r = c.get(reverse("mrp:asm_kinds"), {"kind": cur["num"], "q": first.item_code})
    assert [i.item_code for i in r.context["items"]] == [first.item_code]
    assert c.get(reverse("mrp:asm_kinds"), {"kind": cur["num"], "q": "없는품목zz"}).context["items"] == []
    assert login(users["sup1"]).get(reverse("mrp:asm_kinds")).status_code == 403


def test_kind_list_erp_error(users, login, monkeypatch):
    def boom(source=None):
        raise ConnectionError("down")

    monkeypatch.setattr(assembly, "load_kinds", boom)
    res = login(users["buyer"]).get(reverse("mrp:asm_kinds"))
    assert res.status_code == 200 and "ERP에서 품목 마스터를 읽지 못했습니다" in res.content.decode()


def test_kind_export_excel(users, login):
    from io import BytesIO

    from openpyxl import load_workbook

    c = login(users["buyer"])
    page = c.get(reverse("mrp:asm_kinds"))
    cur, items = page.context["current"], page.context["items"]
    html = page.content.decode()
    assert reverse("mrp:asm_kinds_export") + "?all=1" in html and f"{reverse('mrp:asm_kinds_export')}?kind={cur['num']}" in html

    res = c.get(reverse("mrp:asm_kinds_export"), {"kind": cur["num"]})
    assert res.status_code == 200 and res["Content-Type"].startswith("application/vnd.openxmlformats")
    assert f"kind_{cur['num']}_" in res["Content-Disposition"]
    ws = load_workbook(BytesIO(res.content)).active
    assert ws.title == cur["name"] and ws["A1"].value == "품목코드"
    assert [r[0] for r in ws.iter_rows(min_row=2, values_only=True)] == [i.item_code for i in items]

    first = items[0]
    res = c.get(reverse("mrp:asm_kinds_export"), {"kind": cur["num"], "q": first.item_code})
    ws = load_workbook(BytesIO(res.content)).active
    assert [r[0] for r in ws.iter_rows(min_row=2, values_only=True)] == [first.item_code]

    res = c.get(reverse("mrp:asm_kinds_export"), {"all": "1"})
    wb = load_workbook(BytesIO(res.content))
    assert wb.sheetnames == ["품종 요약", "품종별 품목"]
    kinds = page.context["kinds"]
    summary = list(wb["품종 요약"].iter_rows(min_row=2, values_only=True))
    assert [(r[1], r[2]) for r in summary] == [(k["name"], k["count"]) for k in kinds]
    assert wb["품종별 품목"].max_row - 1 == sum(k["count"] for k in kinds)
    assert login(users["sup1"]).get(reverse("mrp:asm_kinds_export")).status_code == 403


def test_kind_export_erp_error(users, login, monkeypatch):
    def boom(source=None):
        raise ConnectionError("down")

    monkeypatch.setattr(assembly, "load_kinds", boom)
    res = login(users["buyer"]).get(reverse("mrp:asm_kinds_export"))
    assert res.status_code == 302 and res.url == reverse("mrp:asm_kinds")


def test_excluded_material_skipped_only_in_that_order():
    orders = [order(1, date(2027, 1, 10), 10), order(2, date(2027, 1, 20), 10)]
    lines = [line(1, "A", 10), line(1, "B", 10), line(2, "A", 10), line(2, "B", 10)]
    planning = [stock("A", 100), stock("B", 0)]
    r = by_num(assembly.calculate(orders, lines, planning))
    assert r[1].state == r[2].state == assembly.BLOCKED
    r = by_num(assembly.calculate(orders, lines, planning, excluded={1: {"B"}}))
    assert r[1].state == assembly.READY and r[1].shortages == [] and r[1].excluded == [("B", "B 이름")]
    assert r[1].component_count == 1
    assert r[2].state == assembly.BLOCKED and [s.item_code for s in r[2].shortages] == ["B"]  # 다른 오더는 그대로


def test_excluded_material_does_not_use_stock():
    orders = [order(1, date(2027, 1, 10), 10), order(2, date(2027, 1, 20), 10)]
    lines = [line(1, "A", 10), line(2, "A", 10)]
    r = by_num(assembly.calculate(orders, lines, [stock("A", 10)], excluded={1: {"A"}}))
    assert r[1].state == assembly.READY and r[1].component_count == 0 and not r[1].no_lines
    assert r[2].state == assembly.READY  # 1번이 A를 쓰지 않으니 2번이 재고를 모두 받음


def test_exclude_and_undo_view(users, login):
    from mrp.models import AssemblyExclusion

    c = login(users["buyer"])
    rows = [e["order"] for b in c.get(reverse("mrp:asm_list")).context["bands"] for e in b["entries"] if "order" in e]
    target = next(r for r in rows if r.shortages)
    codes = [s.item_code for s in target.shortages]
    for code in codes:
        res = c.post(reverse("mrp:asm_exclude"), {"doc_num": target.doc_num, "item_code": code, "next": "/mrp/assembly/?sort=doc"})
        assert res.status_code == 302 and res["Location"] == "/mrp/assembly/?sort=doc"
    assert AssemblyExclusion.objects.filter(doc_num=target.doc_num).count() == len(codes)
    res = c.get(reverse("mrp:asm_list"))
    rows = {e["order"].doc_num: e["order"] for b in res.context["bands"] for e in b["entries"] if "order" in e}
    after = rows[target.doc_num]
    assert not after.shortages and {c for c, _ in after.excluded} == set(codes)
    assert after.state == assembly.READY  # 부족 자재가 모두 빠지면 바로 가능
    assert "asm-undo" in res.content.decode()
    c.post(reverse("mrp:asm_exclude"), {"doc_num": target.doc_num, "item_code": codes[0], "undo": "1"})
    assert AssemblyExclusion.objects.filter(doc_num=target.doc_num).count() == len(codes) - 1
    c.post(reverse("mrp:asm_exclude"), {"doc_num": "abc", "item_code": "X"})
    assert AssemblyExclusion.objects.count() == len(codes) - 1


def test_vendor_cannot_exclude(users, login):
    from mrp.models import AssemblyExclusion

    res = login(users["sup1"]).post(reverse("mrp:asm_exclude"), {"doc_num": 1, "item_code": "A"})
    assert res.status_code == 403 and not AssemblyExclusion.objects.exists()
