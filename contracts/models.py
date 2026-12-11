"""단가 계약: 업체·품목별로 합의한 단가와 적용 기간.

견적 비교에서 업체를 고른 뒤 그 견적으로 만들거나, 직접 등록합니다.
ERP에는 쓰지 않습니다. 구매담당이 ERP 발주를 넣을 때 참고하고, 계약 단가와 다른 발주 줄을 SCM이 찾아 줍니다.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone


class PriceContract(models.Model):
    partner = models.ForeignKey("sap.BusinessPartner", on_delete=models.PROTECT, related_name="price_contracts",
                                verbose_name="업체")
    item_code = models.CharField("품목코드", max_length=50, db_index=True)
    item_name = models.CharField("품목명", max_length=200, blank=True)
    unit = models.CharField("단위", max_length=20, blank=True)
    price = models.DecimalField("계약 단가(원)", max_digits=19, decimal_places=4)
    valid_from = models.DateField("적용 시작일", db_index=True)
    valid_to = models.DateField("적용 종료일", db_index=True)
    rfq = models.ForeignKey("quotes.Rfq", null=True, blank=True, on_delete=models.SET_NULL, related_name="contracts",
                            verbose_name="근거 견적문의")
    note = models.CharField("메모", max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    ended_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+")
    ended_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField("종료 사유", max_length=300, blank=True)

    class Meta:
        ordering = ["partner__card_name", "item_code", "-valid_from"]
        verbose_name = "단가 계약"
        verbose_name_plural = "단가 계약"

    def __str__(self):
        return f"{self.partner_id} {self.item_code} {self.price} ({self.valid_from}~{self.valid_to})"

    def state(self, today=None):
        today = today or timezone.localdate()
        if self.ended_at and self.valid_to < today:
            return "ended"
        if self.valid_from > today:
            return "future"
        if self.valid_to < today:
            return "expired"
        if (self.valid_to - today).days <= settings.ALERT_CONTRACT_DAYS:
            return "expiring"
        return "active"
