from django import forms
from django.forms import formset_factory

from sap.models import Item

from .models import MrpPlan


class PlanForm(forms.ModelForm):
    class Meta:
        model = MrpPlan
        fields = ["title", "note"]
        widgets = {"note": forms.Textarea(attrs={"rows": 2, "placeholder": "예: 1월 생산계획분"})}
        labels = {"note": "메모 (선택)"}


class DemandForm(forms.Form):
    item_code = forms.CharField(label="상위품목코드", max_length=50, required=False,
                                widget=forms.TextInput(attrs={"list": "mrp-items", "autocomplete": "off", "class": "mrp-item"}))
    quantity = forms.DecimalField(label="필요수량", max_digits=19, decimal_places=4, required=False, min_value=0)
    need_date = forms.DateField(label="필요일", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def clean(self):
        data = super().clean()
        code = (data.get("item_code") or "").strip()
        data["item_code"] = code
        filled = bool(code or data.get("quantity") or data.get("need_date"))
        if filled:
            if not code:
                self.add_error("item_code", "상위품목코드를 입력해 주세요.")
            elif not Item.objects.filter(item_code=code).exists():
                self.add_error("item_code", "SAP에 없는 품목코드입니다.")
            if not data.get("quantity"):
                self.add_error("quantity", "필요수량을 입력해 주세요.")
            if not data.get("need_date"):
                self.add_error("need_date", "필요일을 입력해 주세요.")
        data["_filled"] = filled
        return data


class BaseDemandFormSet(forms.BaseFormSet):
    def clean(self):
        if any(self.errors):
            return
        if not any(f.cleaned_data.get("_filled") for f in self.forms):
            raise forms.ValidationError("상위품목을 하나 이상 입력해 주세요.")


DemandFormSet = formset_factory(DemandForm, formset=BaseDemandFormSet, extra=0)
