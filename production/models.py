from django.db import models
from django.utils import timezone


class OrderCheck(models.Model):
    """ERP 릴리즈 생산오더와 MES 작업지시 비교 결과 (동기화 때마다 한 줄씩 남김, 최근 것만 씀)."""

    checked_at = models.DateTimeField("확인 시각", default=timezone.now, db_index=True)
    sap_released = models.IntegerField("ERP 릴리즈 오더 수", default=0)
    mes_open = models.IntegerField("MES 진행 작업지시 수", default=0)
    # [{doc_entry, doc_num, item_code, item_name, sap_qty, sap_status, wo_no, mes_qty, mes_status}]
    missing_in_mes = models.JSONField("ERP 릴리즈인데 MES에 없음", default=list, blank=True)
    done_in_mes = models.JSONField("ERP 릴리즈인데 MES는 완료", default=list, blank=True)
    extra_in_mes = models.JSONField("MES 진행인데 ERP는 릴리즈 아님", default=list, blank=True)
    qty_diff = models.JSONField("수량 다름", default=list, blank=True)
    error = models.TextField("오류", blank=True)

    class Meta:
        ordering = ["-checked_at"]

    @property
    def mismatch(self):
        return not self.error and bool(self.missing_in_mes or self.done_in_mes or self.extra_in_mes)

    @property
    def mismatch_count(self):
        return len(self.missing_in_mes) + len(self.done_in_mes) + len(self.extra_in_mes)
