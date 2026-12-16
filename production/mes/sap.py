"""ERP 생산입고를 생산실적으로 읽기 (SAP는 읽기 전용)."""

from decimal import Decimal

from sap.sources import get_source

from .base import MesSource


class SapReceipts(MesSource):
    name = "sap"

    def __init__(self):
        self.src = get_source()

    def close(self):
        self.src.close()

    def results(self, date_from, date_to):
        return [{"work_date": r["DocDate"], "item_code": r.get("ItemCode") or "", "item_name": r.get("Dscription") or "",
                 "qty": Decimal(str(r.get("Quantity") or 0)), "unit": r.get("unitMsr") or ""}
                for r in self.src.production_receipts(date_from, date_to)]

