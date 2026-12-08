"""개발용 데모 계정 만들기. 운영 서버에서는 실행되지 않습니다."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Q

from accounts.models import Role, User
from sap.models import BusinessPartner

DEMO_PASSWORD = "Demo!2026scm"


class Command(BaseCommand):
    help = "개발용 데모 계정(역할별 1개씩)을 만듭니다. DJANGO_DEBUG=1 일 때만."

    def handle(self, **opts):
        if not settings.DEBUG:
            raise CommandError("개발 환경(DJANGO_DEBUG=1)에서만 쓸 수 있습니다.")
        supplier = (
            BusinessPartner.objects.filter(kind="supplier")
            .annotate(n=Count("purchase_orders", filter=Q(purchase_orders__status="open")))
            .order_by("-n", "card_code")
            .first()
        )
        producer = BusinessPartner.objects.filter(kind="producer").order_by("card_code").first()
        if not supplier or not producer:
            raise CommandError("먼저 'python manage.py sync_sap'로 거래처를 복사해 주세요.")
        specs = [
            ("admin", "시스템관리자", Role.ADMIN, None),
            ("buyer", "김구매", Role.PURCHASER, None),
            ("supplier1", f"{supplier.card_name} 담당", Role.SUPPLIER, supplier),
            ("producer1", f"{producer.card_name} 담당", Role.PRODUCER, producer),
        ]
        for username, name, role, partner in specs:
            u, created = User.objects.get_or_create(username=username, defaults={"display_name": name, "role": role})
            u.display_name, u.role = name, role
            u.set_password(DEMO_PASSWORD)
            u.must_change_password = False
            if role == Role.ADMIN:
                u.is_staff = u.is_superuser = True
            u.save()
            if partner:
                u.partners.set([partner])
            self.stdout.write(f"{'만듦' if created else '갱신'}: {username} ({role.label})")
        # 화면에서 '확인' 상태도 보이도록 공급업체 데모 발주 2건을 미리 확인 처리
        from orders.models import PoConfirmation
        from sap.models import PurchaseOrder

        sup_user = User.objects.get(username="supplier1")
        for po in PurchaseOrder.objects.filter(partner=supplier, status="open").order_by("doc_date")[:2]:
            if not PoConfirmation.objects.filter(po=po, is_current=True).exists():
                PoConfirmation.objects.create(po=po, confirmed_by=sup_user, snapshot=po.snapshot(), confirmed_ip="127.0.0.1")
        self.stdout.write(self.style.SUCCESS(f"비밀번호는 모두 {DEMO_PASSWORD} 입니다."))
