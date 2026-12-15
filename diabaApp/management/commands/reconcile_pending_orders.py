from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone
from diabaApp import models
from diabaApp.services.order_payment_service import check_and_reconcile_payment_status


class Command(BaseCommand):
    help = "Reconcile stuck pending_payment orders older than 2 minutes and younger than 24 hours."

    def handle(self, *args, **options):
        now = timezone.now()
        cutoff_recent = now - timedelta(minutes=2)
        cutoff_oldest = now - timedelta(hours=24)

        pending_orders = models.OrderDetail.objects.filter(
            status="pending_payment",
            is_deleted=False,
            created_at__lte=cutoff_recent,
            created_at__gte=cutoff_oldest,
        ).order_by("id")

        paid_cnt = 0
        failed_cnt = 0
        still_pending = 0

        for order in pending_orders:
            res = check_and_reconcile_payment_status(reference=order.payment_id, order_id=order.id)
            st = res.get("status")
            if st == "paid":
                paid_cnt += 1
            elif st == "failed":
                failed_cnt += 1
            else:
                still_pending += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Reconciled pending_payment orders: paid={paid_cnt}, failed={failed_cnt}, pending={still_pending}"
            )
        )
