"""SAP에서 데이터를 읽는 창구.

모든 구현은 SAP Business One 표준 테이블의 열 이름 그대로 dict를 돌려줍니다.
(예: {"DocEntry": 123, "CardCode": "V0001", "DocDate": date(...), ...})
그래서 테스트 데이터(mock)와 실제 HANA가 같은 변환 코드(mapping.py)를 씁니다.

읽기만 합니다. 어떤 구현도 SAP에 쓰면 안 됩니다.
"""

from abc import ABC, abstractmethod
from datetime import date
from typing import Iterable


class SapSource(ABC):
    name = "base"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        pass

    @abstractmethod
    def partners(self, updated_since: date | None) -> Iterable[dict]:
        """OCRD (공급·생산 거래처, CardType='S')"""

    def partners_by_codes(self, codes: list[str]) -> Iterable[dict]:
        """OCRD를 코드로 직접 읽음 (날짜·구분과 상관없이). 발주에만 먼저 나온 거래처를 채울 때."""
        return []

    @abstractmethod
    def items(self, updated_since: date | None) -> Iterable[dict]:
        """OITM"""

    @abstractmethod
    def purchase_orders(self, updated_since: date | None, doc_date_from: date) -> Iterable[dict]:
        """OPOR 머리. updated_since가 없으면 doc_date_from 이후 전체."""

    @abstractmethod
    def purchase_order_lines(self, doc_entries: list[int]) -> Iterable[dict]:
        """POR1 줄"""

    @abstractmethod
    def work_orders(self, updated_since: date | None, due_date_from: date) -> Iterable[dict]:
        """OWOR"""

    @abstractmethod
    def goods_receipts(self, updated_since: date | None, doc_date_from: date) -> Iterable[dict]:
        """OPDN 머리 (입고). updated_since가 없으면 doc_date_from 이후 전체."""

    @abstractmethod
    def goods_receipt_lines(self, doc_entries: list[int]) -> Iterable[dict]:
        """PDN1 줄 (BaseType=22면 BaseEntry/BaseLine이 발주와 줄)"""

    # ── 구매 MRP용 (계산할 때 그때그때 읽음) ──

    @abstractmethod
    def boms(self, parent_codes: list[str]) -> Iterable[dict]:
        """OITT + ITT1 (품목 줄만). 열: Father, Qauntity(머리 기준 수량), Code(하위품목), Quantity"""

    @abstractmethod
    def item_planning(self, item_codes: list[str]) -> Iterable[dict]:
        """OITM 재고·계획 값. 열: ItemCode, ItemName, InvntryUom, BuyUnitMsr, OnHand, OnOrder(미입고 발주), IsCommited(약정: 미결 생산오더·판매오더가 잡은 양), PrcrmntMtd(조달방법 B=구매, M=제조),
        U_MrpVendor, U_MrpMoq, U_MrpMultiple, U_MrpLead, U_MrpPrice (설정의 SAP_ITEM_*_FIELD 열을 이 이름으로)"""

    def item_properties(self) -> dict:
        """품목 등록정보 이름 OITG: {번호 1~64: 이름}. 조립가능의 품종. 이름을 붙이지 않은 것은 '품목 등록정보 N'."""
        return {}

    def item_property_flags(self, item_codes: list[str]) -> dict:
        """품목마다 켜진 등록정보 번호 (OITM.QryGroup1~64 = 'Y'): {ItemCode: [번호, ...]}"""
        return {}

    def property_items(self, numbers: list[int]) -> Iterable[dict]:
        """등록정보(번호들) 중 하나라도 켜진 품목. 품종 리스트 화면용.
        열: ItemCode, ItemName, InvntryUom, PrcrmntMtd(B=구매, M=제조), OnHand, validFor, frozenFor, Props(켜진 번호 목록)"""
        return []

    # ── 생산오더번호 MRP용 ──

    def production_orders(self, doc_nums: list[int]) -> Iterable[dict]:
        """OWOR을 생산오더번호(DocNum)로 (외주·사내 구분 없이). 열: DocEntry, DocNum, ItemCode, ProdName, PlannedQty,
        CmpltQty, DueDate, Status(P=계획, R=릴리즈, L=마감, C=취소)"""
        raise NotImplementedError

    def open_production_orders(self) -> Iterable[dict]:
        """미결 생산오더 전체 (Status P 계획, R 릴리즈. 외주·사내 모두). 조립가능 화면용.
        열: production_orders와 같고 U_Vendor(외주업체 거래처코드, 설정의 SAP_WORK_ORDER_VENDOR_FIELD. 사내 오더는 비어 있음)"""
        raise NotImplementedError

    def production_order_lines(self, doc_entries: list[int]) -> Iterable[dict]:
        """WOR1 자재 목록 중 품목 줄 (자원 줄은 뺌). 열: DocEntry, LineNum, ItemCode, PlannedQty, IssuedQty"""
        raise NotImplementedError

    # ── 업체 평가용 (동기화) ──

    def goods_returns(self, updated_since: date | None, doc_date_from: date) -> Iterable[dict]:
        """ORPD 머리 (구매 반품). 업체 평가의 불량률에 씀."""
        return []

    def goods_return_lines(self, doc_entries: list[int]) -> Iterable[dict]:
        """RPD1 줄. 열: DocEntry, LineNum, ItemCode, Quantity"""
        return []

    # ── 자동 발주 제안용 (계산할 때 그때그때 읽음) ──

    def item_usage(self, date_from: date, date_to: date) -> Iterable[dict]:
        """기간 동안 품목별 사용량(출고량) 합계. 열: ItemCode, Qty.
        OINM(재고 거래)의 OutQty - InQty를 설정의 SAP_USAGE_TRANS_TYPES 거래 유형만 더함."""
        return []

    def production_orders_by_entry(self, doc_entries) -> Iterable[dict]:
        """생산오더 DocEntry로 읽기 (상태 무관). 생산 › 오더 불일치 확인용.
        열: DocEntry, DocNum, ItemCode, ProdName, PlannedQty, Status"""
        return []

    def production_receipts(self, date_from: date, date_to: date) -> Iterable[dict]:
        """생산입고 (OIGN/IGN1 중 생산오더를 기준으로 한 줄, 취소 문서 제외). 생산 › 생산실적용.
        열: DocDate, ItemCode, Dscription, Quantity, unitMsr"""
        return []

    def purchase_items(self) -> Iterable[dict]:
        """조달방법이 '구매'(B)이고 사용 중인 품목의 계획 값 (item_planning과 같은 열 + MinLevel)."""
        return []
