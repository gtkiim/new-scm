import time

from django.conf import settings
from django.core.management.base import BaseCommand

from sap.sync import run_sync


class Command(BaseCommand):
    help = "SAP → 새 SCM 복사본 동기화. --loop 이면 설정한 간격(기본 5분)마다 계속 실행"

    def add_arguments(self, parser):
        parser.add_argument("--full", action="store_true", help="수정일과 상관없이 전체 다시 읽기")
        parser.add_argument("--loop", action="store_true")

    def handle(self, full, loop, **opts):
        while True:
            run = run_sync(full=full)
            counts = ", ".join(f"{k} {v}" for k, v in run.counts.items())
            if run.success:
                self.stdout.write(self.style.SUCCESS(f"[{run.started_at:%H:%M:%S}] 성공 ({counts})"))
            else:
                self.stderr.write(f"[{run.started_at:%H:%M:%S}] 실패: {run.error}")
            try:  # 생산오더 불일치 확인 (ERP·MES 읽기만)
                from production import ordercheck

                if ordercheck.enabled():
                    chk = ordercheck.run()
                    if chk.error:
                        self.stderr.write(f"  오더 불일치 확인 오류: {chk.error}")
                    elif chk.mismatch:
                        self.stdout.write(f"  오더 불일치 {chk.mismatch_count}건 (ERP 릴리즈 {chk.sap_released}, MES 진행 {chk.mes_open})")
            except Exception as exc:  # 확인 문제로 동기화가 멈추면 안 됨
                self.stderr.write(f"  오더 불일치 확인 오류: {exc}")
            from notify.services import keepalive, send_pending

            try:
                sent, failed = send_pending()
                if sent or failed:
                    self.stdout.write(f"  메일: 보냄 {sent}, 실패 {failed}")
                from notify.alerts import maybe_run_daily

                daily = maybe_run_daily()
                if daily is not None:
                    self.stdout.write("  매일 알림: " + ", ".join(f"{k} {v}" for k, v in daily.items()))
                    sent, failed = send_pending()
                    if sent or failed:
                        self.stdout.write(f"  알림: 보냄 {sent}, 실패 {failed}")
                if loop and keepalive():
                    self.stdout.write("  메일 서버 로그인 확인 (하루 한 번)")
            except Exception as exc:  # 메일 문제로 동기화가 멈추면 안 됨
                self.stderr.write(f"  메일 오류: {exc}")
            if not loop:
                break
            full = False
            time.sleep(settings.SAP_SYNC_INTERVAL_SECONDS)
