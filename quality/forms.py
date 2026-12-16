from datetime import timedelta

from django import forms
from django.utils import timezone

from orders.files import MultipleFileField
from sap.models import BusinessPartner, Item, PurchaseOrder

from .models import Ncr

DATE = forms.DateInput(attrs={"type": "date"})


def _plain(v):
    """20.0000 → '20', 2.5000 → '2.5' (입력칸에 보일 값)."""
    return f"{v.normalize():f}" if v is not None else None


class NcrForm(forms.ModelForm):
    """NCR 발행·수정 (구매담당)."""

    partner = forms.ModelChoiceField(label="외주업체", queryset=BusinessPartner.objects.filter(active=True).order_by("card_name"))
    po_num = forms.IntegerField(label="발주번호", required=False, min_value=1,
                                help_text="알면 넣어 주세요. 품목명·단위를 발주에서 가져옵니다.")
    files = MultipleFileField(label="불량 사진·자료 (여러 장 가능)", required=False)

    class Meta:
        model = Ncr
        fields = ["partner", "item_code", "item_name", "unit", "lot_no", "defect_qty", "defect_type", "description",
                  "found_date", "reply_due", "disposition", "replace_due"]
        widgets = {
            "found_date": DATE, "reply_due": DATE, "replace_due": DATE,
            "description": forms.Textarea(attrs={"rows": 4, "placeholder": "예: 외경 Ø20.0 ±0.05 규격인데 Ø20.12로 측정됨 (5개 중 5개)"}),
            "disposition": forms.RadioSelect,
        }
        labels = {"replace_due": "대체품 납기 (대체품 요청일 때)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["item_name"].required = False
        self.fields["item_code"].help_text = "품목코드를 넣으면 품목명을 비워 두어도 됩니다."
        if not self.instance.pk:
            self.fields["reply_due"].initial = timezone.localdate() + timedelta(days=7)
        elif self.instance.po_doc_num:
            self.fields["po_num"].initial = self.instance.po_doc_num
        if self.instance.pk:
            del self.fields["files"]

    def clean(self):
        d = super().clean()
        partner, num, code = d.get("partner"), d.get("po_num"), (d.get("item_code") or "").strip()
        d["item_code"] = code
        self.po = None
        if num and partner:
            self.po = PurchaseOrder.objects.filter(doc_num=num, partner=partner).first()
            if self.po is None:
                self.add_error("po_num", f"{partner.card_name}의 발주 {num}을(를) 찾을 수 없습니다.")
            elif code:
                line = self.po.lines.filter(item_code=code).first()
                if line is None:
                    self.add_error("item_code", f"발주 {num}에 품목 {code}이(가) 없습니다.")
                else:
                    d["item_name"] = d.get("item_name") or line.description
                    d["unit"] = d.get("unit") or line.unit
        if code and not d.get("item_name"):
            item = Item.objects.filter(item_code=code).first()
            if item:
                d["item_name"] = item.item_name
                d["unit"] = d.get("unit") or item.unit
        if not d.get("item_name"):
            self.add_error("item_name", "품목명을 적거나 품목코드를 넣어 주세요.")
        if d.get("defect_qty") is not None and d["defect_qty"] <= 0:
            self.add_error("defect_qty", "불량 수량은 0보다 커야 합니다.")
        return d

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.item_name = self.cleaned_data["item_name"]
        obj.unit = self.cleaned_data.get("unit") or ""
        obj.po_doc_entry = self.po.doc_entry if self.po else None
        obj.po_doc_num = self.po.doc_num if self.po else None
        if obj.disposition != Ncr.Disposition.REPLACE:
            obj.replace_due = None
        if commit:
            obj.save()
        return obj


class ReplyForm(forms.ModelForm):
    """외주업체 회신: 원인, 대책, 적용일 (대체품 요청이면 납품 가능일)."""

    files = MultipleFileField(label="첨부 (개선 사진, 8D 보고서 등)", required=False)

    class Meta:
        model = Ncr
        fields = ["cause", "countermeasure", "apply_date", "replace_promise"]
        widgets = {
            "cause": forms.Textarea(attrs={"rows": 3}),
            "countermeasure": forms.Textarea(attrs={"rows": 3}),
            "apply_date": DATE, "replace_promise": DATE,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for k in ("cause", "countermeasure", "apply_date"):
            self.fields[k].required = True
        if self.instance.disposition != Ncr.Disposition.REPLACE:
            del self.fields["replace_promise"]
        else:
            self.fields["replace_promise"].required = True


class ProcessForm(forms.ModelForm):
    """불량품 처리 기록 (구매담당). 반품 보냄 → ERP 반품 연결 → 대체품 입고 또는 대금 차감."""

    sap_return = forms.TypedChoiceField(label="ERP 구매 반품", required=False, coerce=int, empty_value=None)

    class Meta:
        model = Ncr
        fields = ["disposition", "return_qty", "returned_at", "replace_due", "replaced_qty", "replaced_at",
                  "credit_amount", "process_note"]
        widgets = {"returned_at": DATE, "replace_due": DATE, "replaced_at": DATE, "disposition": forms.Select}

    def __init__(self, *args, returns=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.returns = {r.doc_entry: r for r in returns}
        self.fields["sap_return"].choices = [("", "연결 안 함")] + [
            (r.doc_entry, f"반품 {r.doc_num} · {r.doc_date:%Y-%m-%d} · {r.qty.normalize():f}") for r in returns
        ]
        self.fields["sap_return"].initial = self.instance.sap_return_entry
        self.initial["return_qty"] = _plain(self.instance.return_qty_value)
        self.initial["replaced_qty"] = _plain(self.instance.replaced_qty) if self.instance.replaced_qty else None
        self.fields["replaced_qty"].required = False

    def clean(self):
        d = super().clean()
        if d.get("replaced_qty") is None:
            d["replaced_qty"] = 0
        for k in ("return_qty", "replaced_qty", "credit_amount"):
            if d.get(k) is not None and d[k] < 0:
                self.add_error(k, "0 이상으로 적어 주세요.")
        if d.get("replaced_qty") and not d.get("replaced_at"):
            d["replaced_at"] = timezone.localdate()
        return d

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.replaced_qty = self.cleaned_data["replaced_qty"]
        entry = self.cleaned_data.get("sap_return")
        r = self.returns.get(entry) if entry else None
        obj.sap_return_entry = r.doc_entry if r else None
        obj.sap_return_num = r.doc_num if r else None
        if commit:
            obj.save()
        return obj


class NoteForm(forms.Form):
    note = forms.CharField(max_length=300, required=False)


class ReasonForm(forms.Form):
    note = forms.CharField(max_length=300)
