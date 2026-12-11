from django import forms
from django.forms import formset_factory

from orders.files import MultipleFileField
from sap.models import BusinessPartner, Item

from .models import Rfq, RfqVendor


class RfqForm(forms.ModelForm):
    vendors = forms.ModelMultipleChoiceField(
        label="견적 받을 외주업체",
        queryset=BusinessPartner.objects.filter(active=True).order_by("card_name"),
        widget=forms.SelectMultiple(attrs={"size": 8}),
        help_text="Ctrl(맥은 Cmd)을 누른 채 여러 곳을 고를 수 있습니다.",
    )
    files = MultipleFileField(label="도면 (여러 장 가능)", required=True)

    class Meta:
        model = Rfq
        fields = ["title", "reply_due", "description"]
        widgets = {
            "reply_due": forms.DateInput(attrs={"type": "date"}),
            "description": forms.Textarea(attrs={"rows": 4, "placeholder": "재질, 표면처리, 포장 조건 등"}),
        }

    def __init__(self, *args, editing=False, locked_vendors=(), **kwargs):
        super().__init__(*args, **kwargs)
        if editing:
            # 수정 때는 도면을 따로 추가·삭제
            del self.fields["files"]
        self.locked_vendors = set(locked_vendors)

    def clean_vendors(self):
        vendors = self.cleaned_data["vendors"]
        missing = self.locked_vendors - {v.pk for v in vendors}
        if missing:
            raise forms.ValidationError("이미 회신한 업체는 뺄 수 없습니다: " + ", ".join(sorted(missing)))
        return vendors


class RfqLineForm(forms.Form):
    item_code = forms.CharField(label="품목코드", max_length=50, required=False)
    item_name = forms.CharField(label="품목명", max_length=200, required=False)
    spec = forms.CharField(label="규격", max_length=200, required=False)
    quantity = forms.DecimalField(label="수량", max_digits=19, decimal_places=4, required=False, min_value=0)
    unit = forms.CharField(label="단위", max_length=20, required=False)

    def clean(self):
        data = super().clean()
        code = (data.get("item_code") or "").strip()
        if code and not data.get("item_name"):
            item = Item.objects.filter(item_code=code).first()
            if item:
                data["item_name"] = item.item_name
                data["spec"] = data.get("spec") or item.spec
                data["unit"] = data.get("unit") or item.unit
        filled = any(data.get(k) for k in ("item_code", "item_name", "spec", "quantity"))
        if filled:
            if not data.get("item_name"):
                self.add_error("item_name", "품목명을 입력해 주세요.")
            if data.get("quantity") in (None, ""):
                self.add_error("quantity", "수량을 입력해 주세요.")
        data["_filled"] = filled
        return data


class BaseLineFormSet(forms.BaseFormSet):
    def clean(self):
        if any(self.errors):
            return
        if not any(f.cleaned_data.get("_filled") for f in self.forms):
            raise forms.ValidationError("품목을 하나 이상 입력해 주세요.")


LineFormSet = formset_factory(RfqLineForm, formset=BaseLineFormSet, extra=0)


class AddFilesForm(forms.Form):
    files = MultipleFileField(label="도면 추가", required=True)


class ReplyForm(forms.ModelForm):
    decision = forms.ChoiceField(
        label="회신",
        choices=[(RfqVendor.Status.REPLIED, "견적 드립니다"), (RfqVendor.Status.DECLINED, "견적이 어렵습니다")],
        widget=forms.RadioSelect,
        initial=RfqVendor.Status.REPLIED,
    )
    files = MultipleFileField(label="견적서 첨부 (선택)", required=False)

    def __init__(self, *args, lines=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.rfq_lines = list(lines)
        self.fields["amount"].required = False
        have = {p.line_no: f"{p.price.normalize():f}" for p in self.instance.line_prices.all()} if self.instance.pk else {}
        for ln in self.rfq_lines:
            self.fields[f"price_{ln.line_no}"] = forms.DecimalField(
                label=f"{ln.line_no}. {ln.item_name}", max_digits=19, decimal_places=4, min_value=0, required=False,
                initial=have.get(ln.line_no), widget=forms.NumberInput(attrs={"step": "any", "class": "rfq-price",
                                                                              "data-qty": f"{ln.quantity.normalize():f}"}))

    def price_fields(self):
        return [(ln, self[f"price_{ln.line_no}"]) for ln in self.rfq_lines]

    def line_prices(self):
        return {ln.line_no: self.cleaned_data.get(f"price_{ln.line_no}") for ln in self.rfq_lines
                if self.cleaned_data.get(f"price_{ln.line_no}") not in (None, "")}

    class Meta:
        model = RfqVendor
        fields = ["amount", "lead_days", "valid_until", "reply_note"]
        widgets = {
            "valid_until": forms.DateInput(attrs={"type": "date"}),
            "reply_note": forms.Textarea(attrs={"rows": 3}),
        }
        labels = {"reply_note": "회신 내용·조건"}

    def clean(self):
        data = super().clean()
        if data.get("decision") == RfqVendor.Status.REPLIED:
            prices = self.line_prices()
            if data.get("amount") in (None, "") and self.rfq_lines and len(prices) == len(self.rfq_lines):
                # 품목별 단가를 다 넣으면 견적 금액은 단가 × 수량 합계로
                data["amount"] = round(sum(prices[ln.line_no] * ln.quantity for ln in self.rfq_lines))
                self.instance.amount = data["amount"]
            if data.get("amount") in (None, ""):
                self.add_error("amount", "견적 금액을 입력하거나 품목별 단가를 모두 넣어 주세요.")
        elif not data.get("reply_note"):
            self.add_error("reply_note", "견적이 어려운 이유를 적어 주세요.")
        return data


class SelectForm(forms.Form):
    reason = forms.CharField(label="선정 사유", max_length=300, required=False,
                             widget=forms.TextInput(attrs={"placeholder": "예: 최저가, 납기 가장 빠름"}))


class CompleteForm(forms.Form):
    note = forms.CharField(label="완료 메모 (선택)", max_length=300, required=False,
                           widget=forms.TextInput(attrs={"placeholder": "예: 대성정밀로 결정"}))
