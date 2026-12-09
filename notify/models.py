"""보낼 메일 대기열. SAP 동기화 중에는 줄만 쌓고, 동기화가 끝난 뒤 따로 보냅니다.

메일 서버가 잠깐 안 돼도 다음 동기화 때 다시 보냅니다(최대 MAIL_MAX_ATTEMPTS번).
같은 알림(종류, 대상, 받는 사람)은 한 번만 쌓입니다.
"""

from django.db import models
from django.utils import timezone


class Outbox(models.Model):
    kind = models.CharField("종류", max_length=30)  # 예: po_new
    ref = models.CharField("대상", max_length=50)  # 예: 발주 DocEntry
    to = models.EmailField("받는 사람")
    subject = models.CharField("제목", max_length=200)
    body = models.TextField("본문")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "메일"
        verbose_name_plural = "메일 대기열"
        constraints = [models.UniqueConstraint(fields=["kind", "ref", "to"], name="uniq_outbox_item")]

    def __str__(self):
        return f"{self.kind} {self.ref} → {self.to}"
