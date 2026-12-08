from django import forms

from sap.models import BusinessPartner, PurchaseOrder

CONFIRM_CHOICES = [
    ("", "전체"),
    ("todo", "확인 필요"),
    ("unconfirmed", "미확인"),
    ("confirmed", "확인"),
    ("needs_reconfirm", "재확인 필요"),
]

QUICK_CHOICES = [
    ("", ""),
    ("todo", "확인 필요"),
    ("due_week", "이번 주 납기"),
    ("overdue", "납기 지난 미납"),
    ("new7", "최근 7일 새 발주"),
    ("stale", "오래 확인 안 된 발주"),
]


class PoFilterForm(forms.Form):
    q = forms.CharField(label="발주번호·품목", required=False)
    partner = forms.ModelChoiceField(label="거래처", queryset=BusinessPartner.objects.none(), required=False, empty_label="전체")
    status = forms.ChoiceField(
        label="SAP 상태", required=False, choices=[("", "전체")] + list(PurchaseOrder.Status.choices)
    )
    confirm = forms.ChoiceField(label="확인 여부", required=False, choices=CONFIRM_CHOICES)
    date_from = forms.DateField(label="발주일부터", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="발주일까지", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    due_from = forms.DateField(label="납기일부터", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    due_to = forms.DateField(label="납기일까지", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    f = forms.ChoiceField(required=False, choices=QUICK_CHOICES, widget=forms.HiddenInput)

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None and user.is_purchaser:
            self.fields["partner"].queryset = BusinessPartner.objects.filter(purchase_orders__isnull=False).distinct()
        else:
            del self.fields["partner"]


class CancelForm(forms.Form):
    reason = forms.CharField(label="취소 사유", widget=forms.Textarea(attrs={"rows": 3}), max_length=1000)
