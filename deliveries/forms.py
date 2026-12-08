from datetime import timedelta

from django import forms
from django.utils import timezone

from .models import Delivery


class HeaderForm(forms.Form):
    ship_date = forms.DateField(label="출하일", widget=forms.DateInput(attrs={"type": "date"}))
    arrival_date = forms.DateField(label="입고 예정일", widget=forms.DateInput(attrs={"type": "date"}))
    vehicle = forms.CharField(label="차량·운송", max_length=100, required=False,
                              widget=forms.TextInput(attrs={"placeholder": "예: 12가3456 / 택배"}))
    note = forms.CharField(label="비고", max_length=300, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        today = timezone.localdate()
        self.fields["ship_date"].initial = today
        self.fields["arrival_date"].initial = today + timedelta(days=1)

    def clean(self):
        d = super().clean()
        ship, arrive = d.get("ship_date"), d.get("arrival_date")
        today = timezone.localdate()
        if ship and ship < today - timedelta(days=7):
            self.add_error("ship_date", "출하일이 너무 지난 날짜입니다.")
        if ship and arrive and arrive < ship:
            self.add_error("arrival_date", "입고 예정일은 출하일과 같거나 뒤여야 합니다.")
        return d


class CancelForm(forms.Form):
    reason = forms.CharField(label="취소 사유", max_length=300)


class ReceiveForm(forms.Form):
    note = forms.CharField(label="입고 메모", max_length=300, required=False,
                           widget=forms.TextInput(attrs={"placeholder": "예: 수량 이상 없음"}))


class ListFilterForm(forms.Form):
    q = forms.CharField(label="번호·발주번호·품목", required=False)
    date_from = forms.DateField(label="입고 예정일부터", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="까지", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    STATUS_TABS = [("submitted", "납품 예정"), ("received", "입고 완료"), ("canceled", "취소"), ("all", "전체")]

    @staticmethod
    def status_value(raw):
        valid = {k for k, _ in ListFilterForm.STATUS_TABS}
        return raw if raw in valid else Delivery.Status.SUBMITTED
