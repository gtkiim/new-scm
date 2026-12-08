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
