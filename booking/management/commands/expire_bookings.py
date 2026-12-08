from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from booking.models import TableBooking
from payments.gateway import refund


class Command(BaseCommand):
    help = 'Expire unpaid table bookings and refund requests not reviewed in time.'

    def handle(self, *args, **options):
        now = timezone.now()
        payment_deadline = now - timedelta(minutes=15)
        approval_deadline = now - timedelta(hours=3)
        expired = 0
        rejected = 0

        unpaid_ids = list(TableBooking.objects.filter(
            status='pending_payment',
            payment_status='unpaid',
            created_at__lt=payment_deadline,
        ).values_list('pk', flat=True))
        for booking_id in unpaid_ids:
            with transaction.atomic():
                booking = TableBooking.objects.select_for_update().filter(pk=booking_id).first()
                if (
                    booking
                    and booking.status == 'pending_payment'
                    and booking.payment_status == 'unpaid'
                    and booking.created_at < payment_deadline
                ):
                    booking.status = 'expired'
                    booking.save(update_fields=['status'])
                    expired += 1

        overdue_ids = list(TableBooking.objects.filter(
            status='pending_approval',
            paid_at__isnull=False,
            paid_at__lt=approval_deadline,
        ).values_list('pk', flat=True))
        for booking_id in overdue_ids:
            with transaction.atomic():
                booking = TableBooking.objects.select_for_update().filter(pk=booking_id).first()
                if (
                    not booking
                    or booking.status != 'pending_approval'
                    or booking.paid_at is None
                    or booking.paid_at >= approval_deadline
                ):
                    continue

                if booking.payment_status == 'paid':
                    result = refund(booking)
                    if result.get('status') != 'refunded':
                        raise RuntimeError(f'Refund failed for booking #{booking.pk}.')
                    booking.payment_status = 'refunded'
                    booking.refund_ref = result.get('ref', '')
                    booking.refunded_at = now

                booking.status = 'rejected'
                booking.reject_reason = 'No response from restaurant'
                booking.decided_at = now
                booking.save(update_fields=[
                    'status', 'reject_reason', 'decided_at', 'payment_status',
                    'refund_ref', 'refunded_at',
                ])
                rejected += 1

        self.stdout.write(self.style.SUCCESS(
            f'Expired {expired} unpaid booking(s); rejected {rejected} overdue booking(s).'
        ))
