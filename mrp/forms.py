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
                self.add_error("item_code", "등록되지 않은 품목코드입니다.")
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


class AutoForm(forms.ModelForm):
    """자동 발주 제안 조건."""

    usage_days = forms.IntegerField(label="사용량을 볼 기간(일)", min_value=7, max_value=365, initial=90,
                                    help_text="최근 이 기간의 출고량으로 하루 사용량을 냅니다.")
    cover_days = forms.IntegerField(label="한 번에 확보할 일수", min_value=1, max_value=180, initial=14,
                                    help_text="제작기간 뒤로 며칠 쓸 만큼 살지. 발주 주기와 같게 두면 됩니다.")
    safety_days = forms.IntegerField(label="안전 일수", min_value=0, max_value=90, initial=7,
                                     help_text="품목 마스터에 최소 재고가 없으면 하루 사용량 × 이 일수를 안전재고로 봅니다.")

    class Meta:
        model = MrpPlan
        fields = ["title", "note"]
        widgets = {"note": forms.Textarea(attrs={"rows": 2})}
        labels = {"note": "메모 (선택)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            for k in ("usage_days", "cover_days", "safety_days"):
                if k in (self.instance.params or {}):
                    self.fields[k].initial = self.instance.params[k]

    def params(self):
        d = self.cleaned_data
        return {"usage_days": d["usage_days"], "cover_days": d["cover_days"], "safety_days": d["safety_days"]}


class DecisionForm(forms.Form):
    note = forms.CharField(label="메모", max_length=300, required=False)
