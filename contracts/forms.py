from django import forms
from django.forms import formset_factory

from sap.models import BusinessPartner, Item

from .models import PriceContract


def _partners():
    return BusinessPartner.objects.filter(active=True).order_by("card_name")


class HeaderForm(forms.Form):
    partner = forms.ModelChoiceField(label="업체", queryset=_partners())
    valid_from = forms.DateField(label="적용 시작일", widget=forms.DateInput(attrs={"type": "date"}))
    valid_to = forms.DateField(label="적용 종료일", widget=forms.DateInput(attrs={"type": "date"}))
    note = forms.CharField(label="메모 (선택)", max_length=300, required=False)

    def clean(self):
        d = super().clean()
        if d.get("valid_from") and d.get("valid_to") and d["valid_to"] < d["valid_from"]:
            self.add_error("valid_to", "종료일이 시작일보다 앞입니다.")
        return d


class LineForm(forms.Form):
    item_code = forms.CharField(label="품목코드", max_length=50, required=False)
    item_name = forms.CharField(label="품목명", max_length=200, required=False)
    unit = forms.CharField(label="단위", max_length=20, required=False)
    price = forms.DecimalField(label="계약 단가(원)", max_digits=19, decimal_places=4, required=False, min_value=0)

    def clean(self):
        d = super().clean()
        code = (d.get("item_code") or "").strip()
        d["item_code"] = code
        filled = bool(code or d.get("price") is not None)
        if filled:
            item = Item.objects.filter(item_code=code).first() if code else None
            if not code:
                self.add_error("item_code", "품목코드를 입력해 주세요.")
            elif item is None:
                self.add_error("item_code", "등록되지 않은 품목코드입니다.")
            else:
                d["item_name"] = d.get("item_name") or item.item_name
                d["unit"] = d.get("unit") or item.unit
            if d.get("price") in (None, ""):
                self.add_error("price", "단가를 입력해 주세요.")
            elif d["price"] <= 0:
                self.add_error("price", "단가는 0보다 커야 합니다.")
        d["_filled"] = filled
        return d


class BaseLineFormSet(forms.BaseFormSet):
    def clean(self):
        if any(self.errors):
            return
        codes = [f.cleaned_data["item_code"] for f in self.forms if f.cleaned_data.get("_filled")]
        if not codes:
            raise forms.ValidationError("품목을 하나 이상 입력해 주세요.")
        dup = {c for c in codes if codes.count(c) > 1}
        if dup:
            raise forms.ValidationError("같은 품목이 두 번 들어 있습니다: " + ", ".join(sorted(dup)))


LineFormSet = formset_factory(LineForm, formset=BaseLineFormSet, extra=0)


class ContractForm(forms.ModelForm):
    class Meta:
        model = PriceContract
        fields = ["price", "valid_from", "valid_to", "note"]
        widgets = {"valid_from": forms.DateInput(attrs={"type": "date"}), "valid_to": forms.DateInput(attrs={"type": "date"})}

    def clean(self):
        d = super().clean()
        if d.get("valid_from") and d.get("valid_to") and d["valid_to"] < d["valid_from"]:
            self.add_error("valid_to", "종료일이 시작일보다 앞입니다.")
        if d.get("price") is not None and d["price"] <= 0:
            self.add_error("price", "단가는 0보다 커야 합니다.")
        return d


class EndForm(forms.Form):
    end_date = forms.DateField(label="마지막 적용일", widget=forms.DateInput(attrs={"type": "date"}))
    reason = forms.CharField(label="종료 사유", max_length=300)
