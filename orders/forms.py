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
        from pathlib import Path

        from django.conf import settings

        f = self.cleaned_data["file"]
        ext = Path(f.name).suffix.lower()
        if ext not in settings.DRAWING_EXTENSIONS:
            raise forms.ValidationError(
                f"올릴 수 없는 파일 형식입니다. 가능한 형식: {', '.join(settings.DRAWING_EXTENSIONS)}"
            )
        if f.size > settings.DRAWING_MAX_MB * 1024 * 1024:
            raise forms.ValidationError(f"파일은 {settings.DRAWING_MAX_MB}MB까지 올릴 수 있습니다.")
        return f
