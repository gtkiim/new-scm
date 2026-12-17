"""테스트 데이터 파일(JSON)을 SAP처럼 읽는 구현. 서버와 HANA가 준비되기 전 개발용."""

import json
from datetime import date
from pathlib import Path

from .base import SapSource


def _d(value):
    return date.fromisoformat(value) if value else None


DATE_FIELDS = {"DocDate", "DocDueDate", "UpdateDate", "ShipDate", "StartDate", "DueDate", "PostDate", "CreateDate"}


def _decode(row):
    return {k: (_d(v) if k in DATE_FIELDS else v) for k, v in row.items()}


# 테스트 데이터 품목 등록정보 (OITG). 4, 5번은 이름을 붙이지 않은 기본 이름
# 품목 등록정보 1~64. 이름을 붙이지 않은 번호는 ERP 기본 이름("품목 등록정보 N") 그대로
MOCK_PROPERTIES = {n: f"품목 등록정보 {n}" for n in range(1, 65)}
MOCK_PROPERTIES.update({1: "스킨케어", 2: "선케어", 3: "클렌징", 6: "마스크팩", 7: "립케어", 8: "바디케어", 9: "헤어케어",
                        10: "향수", 11: "네일", 12: "남성용", 13: "유아용", 14: "기획세트", 15: "수출용", 16: "OEM", 64: "조립"})
MOCK_PROPERTY_FLAGS = {"FG-20005": [2, 4], "FG-20006": [3], "FG-20003": [1, 64], "FG": [1, 5]}  # 품목코드, 없으면 앞부분


class MockSource(SapSource):
    name = "mock"

    def __init__(self, path: Path):
        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(
                f"테스트 데이터 파일이 없습니다: {self.path}. 'python manage.py mock_sap generate'로 만들어 주세요."
            )
        self.data = json.loads(self.path.read_text(encoding="utf-8"))

    def _rows(self, table):
        return [_decode(r) for r in self.data.get(table, [])]

    @staticmethod
    def _since(rows, since):
        return [r for r in rows if since is None or (r.get("UpdateDate") and r["UpdateDate"] >= since)]

    def partners(self, updated_since):
        return [r for r in self._since(self._rows("OCRD"), updated_since) if r.get("CardType") == "S"]

    def partners_by_codes(self, codes):
        want = set(codes)
        return [r for r in self._rows("OCRD") if r.get("CardCode") in want]

    def items(self, updated_since):
        return self._since(self._rows("OITM"), updated_since)

    def purchase_orders(self, updated_since, doc_date_from):
        rows = self._rows("OPOR")
        if updated_since is None:
            return [r for r in rows if r["DocDate"] >= doc_date_from]
        return self._since(rows, updated_since)

    def purchase_order_lines(self, doc_entries):
        wanted = set(doc_entries)
        return [r for r in self._rows("POR1") if r["DocEntry"] in wanted]

    def work_orders(self, updated_since, due_date_from):
        rows = self._rows("OWOR")
        if updated_since is None:
            return [r for r in rows if r.get("DueDate") and r["DueDate"] >= due_date_from]
        return self._since(rows, updated_since)

    def goods_receipts(self, updated_since, doc_date_from):
        rows = self._rows("OPDN")
        if updated_since is None:
            return [r for r in rows if r["DocDate"] >= doc_date_from]
        return self._since(rows, updated_since)

    def goods_receipt_lines(self, doc_entries):
        wanted = set(doc_entries)
        return [r for r in self._rows("PDN1") if r["DocEntry"] in wanted]

    def boms(self, parent_codes):
        wanted = set(parent_codes)
        heads = {r["Code"]: r for r in self._rows("OITT")}
        out = []
        for r in self._rows("ITT1"):
            if r["Father"] in wanted and r.get("Type", 4) == 4 and r["Father"] in heads:
                out.append({"Father": r["Father"], "Qauntity": heads[r["Father"]].get("Qauntity", 1),
                            "Code": r["Code"], "Quantity": r["Quantity"], "ChildNum": r.get("ChildNum", 0)})
        return out

    def goods_returns(self, updated_since, doc_date_from):
        rows = self._rows("ORPD")
        if updated_since is None:
            return [r for r in rows if r["DocDate"] >= doc_date_from]
        return self._since(rows, updated_since)

    def goods_return_lines(self, doc_entries):
        wanted = set(doc_entries)
        return [r for r in self._rows("RPD1") if r["DocEntry"] in wanted]

    def item_usage(self, date_from, date_to):
        from django.conf import settings

        types = {int(t) for t in settings.SAP_USAGE_TRANS_TYPES}
        out = {}
        for r in self._rows("OINM"):
            if date_from <= r["DocDate"] <= date_to and int(r["TransType"]) in types:
                out[r["ItemCode"]] = out.get(r["ItemCode"], 0) + r.get("OutQty", 0) - r.get("InQty", 0)
        return [{"ItemCode": k, "Qty": v} for k, v in out.items()]

    def production_receipts(self, date_from, date_to):
        from production.mes.mock import MockMes

        return [{"DocDate": r["work_date"], "ItemCode": r["item_code"], "Dscription": r["item_name"], "Quantity": r["qty"],
                 "unitMsr": r["unit"]} for r in MockMes().results(date_from, date_to)]

    def purchase_items(self):
        codes = [r["ItemCode"] for r in self._rows("OITM")
                 if r.get("PrcrmntMtd", "B") == "B" and r.get("PrchseItem", "Y") == "Y" and r.get("validFor", "Y") == "Y"]
        rows = self.item_planning(codes)
        mins = {r["ItemCode"]: r.get("MinLevel", 0) for r in self._rows("OITM")}
        for r in rows:
            r["MinLevel"] = mins.get(r["ItemCode"], 0)
        return rows

    def item_planning(self, item_codes):
        from django.conf import settings

        wanted = set(item_codes)
        released = {o["DocEntry"] for o in self._rows("OWOR") if o.get("Status") == "R"}
        committed = {}
        for ln in self._rows("WOR1"):
            if ln["DocEntry"] in released:
                rest = (ln.get("PlannedQty") or 0) - (ln.get("IssuedQty") or 0)
                committed[ln["ItemCode"]] = committed.get(ln["ItemCode"], 0) + max(rest, 0)
        out = []
        for r in self._rows("OITM"):
            if r["ItemCode"] not in wanted:
                continue

            def val(field):
                return r.get(field) if field else None

            out.append({
                "ItemCode": r["ItemCode"], "ItemName": r.get("ItemName"), "InvntryUom": r.get("InvntryUom") or r.get("BuyUnitMsr"),
                "BuyUnitMsr": r.get("BuyUnitMsr"), "PrcrmntMtd": r.get("PrcrmntMtd", "B"), "OnHand": r.get("OnHand", 0), "OnOrder": r.get("OnOrder", 0),
                "IsCommited": r.get("IsCommited", round(committed.get(r["ItemCode"], 0), 4)),
                "U_MrpVendor": val(settings.SAP_ITEM_VENDOR_FIELD), "U_MrpMoq": val(settings.SAP_ITEM_MOQ_FIELD),
                "U_MrpMultiple": val(settings.SAP_ITEM_MULTIPLE_FIELD), "U_MrpLead": val(settings.SAP_ITEM_LEAD_FIELD),
                "U_MrpPrice": val(settings.SAP_ITEM_PRICE_FIELD),
            })
        return out

    def item_properties(self):
        return dict(MOCK_PROPERTIES)

    def item_property_flags(self, item_codes):
        out = {}
        for code in item_codes:
            flags = MOCK_PROPERTY_FLAGS.get(code) or MOCK_PROPERTY_FLAGS.get(code.split("-")[0])
            if flags:
                out[code] = list(flags)
        return out

    def property_items(self, numbers):
        wanted = {int(n) for n in numbers}
        rows = self._rows("OITM")
        flags = self.item_property_flags([r["ItemCode"] for r in rows])
        out = []
        for r in rows:
            props = sorted(n for n in flags.get(r["ItemCode"], []) if n in wanted)
            if props:
                out.append({"ItemCode": r["ItemCode"], "ItemName": r.get("ItemName"), "InvntryUom": r.get("InvntryUom") or r.get("BuyUnitMsr"),
                            "PrcrmntMtd": r.get("PrcrmntMtd", "M" if r["ItemCode"].startswith("FG") else "B"), "OnHand": r.get("OnHand", 0),
                            "validFor": r.get("validFor", "Y"), "frozenFor": r.get("frozenFor", "N"), "Props": props})
        return out

    def production_orders(self, doc_nums):
        wanted = {int(n) for n in doc_nums}
        return [{k: r.get(k) for k in ("DocEntry", "DocNum", "ItemCode", "ProdName", "PlannedQty", "CmpltQty", "DueDate", "Status")}
                for r in self._rows("OWOR") if r["DocNum"] in wanted]

    def open_production_orders(self):
        keys = ("DocEntry", "DocNum", "ItemCode", "ProdName", "PlannedQty", "CmpltQty", "DueDate", "Status", "U_Vendor")
        return [{k: r.get(k) for k in keys} for r in self._rows("OWOR") if r.get("Status") in ("P", "R")]

    def production_orders_by_entry(self, doc_entries):
        wanted = {int(n) for n in doc_entries}
        keys = ("DocEntry", "DocNum", "ItemCode", "ProdName", "PlannedQty", "Status")
        return [{k: r.get(k) for k in keys} for r in self._rows("OWOR") if r["DocEntry"] in wanted]

    def production_order_lines(self, doc_entries):
        wanted = {int(n) for n in doc_entries}
        return [r for r in self._rows("WOR1") if r["DocEntry"] in wanted and r.get("ItemType", 4) == 4]
