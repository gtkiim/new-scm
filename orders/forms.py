from django import forms

from sap.models import BusinessPartner, PurchaseOrder

CONFIRM_CHOICES = [
    ("", "전체"),
    ("new", "신규(수락대기)"),
    ("confirmed", "확정"),
    ("needs_reconfirm", "변경(재수락 필요)"),
    ("rejected", "거부"),
    ("closed", "마감"),
    ("canceled", "취소"),
]

QUICK_CHOICES = [
    ("", ""),
    ("todo", "수락 필요"),
    ("due_week", "이번 주 납기"),
    ("overdue", "납기 지난 미납"),
    ("new7", "최근 7일 새 발주"),
    ("stale", "오래 수락 안 된 발주"),
    ("unconfirmed", "미확정"),
    ("urgent", "긴급·우선 미결 발주"),
]

URGENCY_CHOICES = [
    ("", "전체"),
    ("hot", "긴급+우선"),
    ("urgent", "긴급"),
    ("high", "우선"),
    ("normal", "보통"),
]

SORTS = {
    "doc_num": "doc_num", "partner": "partner__card_name", "cur": "currency", "total": "doc_total",
    "buyer": "buyer_name", "date": "doc_date", "due": "doc_due_date", "state": "confirm_status",
    "done": "confirmed_at", "urg": "urg_rank",
}


class PoFilterForm(forms.Form):
    partner = forms.ModelChoiceField(label="업체", queryset=BusinessPartner.objects.none(), required=False, empty_label="전체")
    confirm = forms.ChoiceField(label="상태", required=False, choices=CONFIRM_CHOICES)
    urg = forms.ChoiceField(label="긴급도", required=False, choices=URGENCY_CHOICES)
    q = forms.CharField(label="발주번호", required=False, widget=forms.TextInput(attrs={"placeholder": "발주번호 또는 품목"}))
    date_from = forms.DateField(label="발주일", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="~", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    f = forms.ChoiceField(required=False, choices=QUICK_CHOICES, widget=forms.HiddenInput)
    o = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fixed_partner = None
        if user is not None and user.sees_all_partners:
            self.fields["partner"].queryset = (
                BusinessPartner.objects.filter(purchase_orders__isnull=False).distinct().order_by("card_name")
            )
        elif user is not None:
            own = BusinessPartner.objects.filter(pk__in=user.partner_codes).order_by("card_name")
            if len(own) > 1:
                self.fields["partner"].queryset = own
            else:
                self.fixed_partner = own.first()
                del self.fields["partner"]


class CancelForm(forms.Form):
    reason = forms.CharField(label="취소 사유", widget=forms.Textarea(attrs={"rows": 3}), max_length=1000)


class DrawingForm(forms.Form):
    item_code = forms.ChoiceField(label="품목")
    revision = forms.CharField(label="개정", max_length=20, help_text="예: A, B, 01")
    file = forms.FileField(label="도면 파일")
    note = forms.CharField(label="메모", max_length=300, required=False)

    def __init__(self, *args, po=None, **kwargs):
        super().__init__(*args, **kwargs)
        seen = {}
        if po is not None:
            for ln in po.lines.order_by("line_num"):
                seen.setdefault(ln.item_code, f"{ln.item_code} {ln.description}")
        self.fields["item_code"].choices = list(seen.items())
        from django.conf import settings

        self.fields["file"].widget.attrs["accept"] = ",".join(settings.DRAWING_EXTENSIONS)

    def clean_revision(self):
        rev = self.cleaned_data["revision"].strip()
        if not rev:
            raise forms.ValidationError("개정 번호를 입력해 주세요.")
        return rev

    def clean_file(self):
        from .files import validate_upload

        return validate_upload(self.cleaned_data["file"])
