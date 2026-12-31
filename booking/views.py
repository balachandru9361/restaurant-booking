import logging
from datetime import datetime, timedelta
from decimal import Decimal

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import transaction
from django.utils import timezone
from django.http import JsonResponse
from django.core.mail import send_mail
from django.conf import settings
from django.views.decorators.http import require_POST
from .forms import TableBookingForm, SEATS_PER_TABLE, MAX_GUESTS, tables_needed
from .models import TableBooking, Table
from .availability import busy_table_ids_for_slot, free_tables_for_slot
from dashboard.models import Notification
from payments.gateway import create_payment, refund as refund_booking_payment, verify_payment

logger = logging.getLogger(__name__)

# Bookings in these states no longer hold a table.
INACTIVE_STATUSES = ('rejected', 'expired', 'cancelled')
PAYMENT_HOLD_MINUTES = 15
ADMIN_APPROVAL_MINUTES = 5


def _parse_slot(date_str, time_str):
    """'2026-09-20' + '19:30' -> aware datetime, or None if it can't be parsed."""
    try:
        d = datetime.strptime(date_str, '%Y-%m-%d').date()
        t = datetime.strptime(time_str[:5], '%H:%M').time()
    except (TypeError, ValueError):
        return None
    return timezone.make_aware(datetime.combine(d, t))


def _is_past_slot(slot_start):
    """True if the slot is already over (earlier than right now)."""
    return slot_start < timezone.now()


def _free_tables(slot_start, guests):
    """Free tables for this slot. Up to 6 guests: tables big enough for the party.
    7+ guests: every free table (the admin gives several tables together)."""
    if guests <= SEATS_PER_TABLE:
        return free_tables_for_slot(slot_start, guests)
    busy_ids = busy_table_ids_for_slot(slot_start)
    return [t for t in Table.objects.all().order_by('number') if t.id not in busy_ids]


def _enough_free_seats(free_tables, guests):
    """True if the free tables can seat the party. Up to 6 guests the tables are already
    filtered to ones big enough; for 7+ guests the admin may combine tables, so the total
    free seats must cover the guests (a single big table is enough too)."""
    if guests <= SEATS_PER_TABLE:
        return len(free_tables) >= 1
    return sum(t.capacity for t in free_tables) >= guests


def _booking_fee():
    return Decimal(str(settings.BOOKING_FEE)).quantize(Decimal('0.01'))


def _send_admin_delay_reminder(booking):
    """Create the delayed-admin notification once, using a server-side lock."""
    if (
        booking.status != 'pending_approval'
        or not booking.payment_submitted_at
        or timezone.now() < booking.payment_submitted_at + timedelta(minutes=ADMIN_APPROVAL_MINUTES)
        or booking.admin_reminder_sent
    ):
        return False

    Notification.objects.create(
        kind='booking_delay',
        message=(
            f'Booking #{booking.pk} is still awaiting admin approval '
            f'after {ADMIN_APPROVAL_MINUTES} minutes.'
        )[:255],
    )
    booking.admin_reminder_sent = True
    booking.save(update_fields=['admin_reminder_sent'])
    return True


def _booking_form_context(form):
    return {
        'form': form,
        'booking_fee': _booking_fee(),
    }


@login_required
def booking_create(request):
    if request.method == 'POST':
        form = TableBookingForm(request.POST)
        if form.is_valid():
            booking = form.save(commit=False)

            # Safety check (the form already limits this)
            if booking.guests > MAX_GUESTS:
                messages.error(request, f'Max {MAX_GUESTS} guests allowed per booking.')
                return render(request, 'booking/booking_form.html', _booking_form_context(form))

            if booking.guests < 1:
                messages.error(request, 'At least 1 guest is required.')
                return render(request, 'booking/booking_form.html', _booking_form_context(form))

            # Past date / past time is not allowed
            requested_slot = timezone.make_aware(
                datetime.combine(booking.booking_date, booking.booking_time)
            )
            if _is_past_slot(requested_slot):
                messages.error(
                    request,
                    'You cannot book a table for a past date or time. '
                    'Please choose a future date and time.'
                )
                return render(request, 'booking/booking_form.html', _booking_form_context(form))

            # The customer does not pick a table. We only check that enough
            # seats are free for this slot; the admin chooses the table(s)
            # when approving the request.
            if not _enough_free_seats(_free_tables(requested_slot, booking.guests), booking.guests):
                if booking.guests > SEATS_PER_TABLE:
                    msg = (f'Sorry, there are not enough free seats for {booking.guests} guests '
                           'at this time. Please choose another time or reduce guests.')
                else:
                    msg = ('Sorry, no table is free for this time slot. '
                           'Please choose another time or reduce guests.')
                messages.error(request, msg)
                return render(request, 'booking/booking_form.html', _booking_form_context(form))

            booking.user = request.user
            booking.table = None
            booking.amount_advance = _booking_fee()
            booking.amount_total = booking.amount_advance
            booking.status = 'pending_payment'
            with transaction.atomic():
                booking.save()
                booking.payment_ref = create_payment(booking)
                booking.save(update_fields=['payment_ref'])

            # --- Tell the customer the request was received (never fail the booking if mail is down) ---
            if request.user.email:
                try:
                    send_mail(
                        subject=f'Table Booking Request Received - {booking.booking_date}',
                        message=(
                            f"Hi {booking.name},\n\n"
                            f"We received your table booking request. Complete the booking fee payment "
                            f"within {PAYMENT_HOLD_MINUTES} minutes to submit it for approval.\n\n"
                            f"Date: {booking.booking_date}\n"
                            f"Time: {booking.booking_time.strftime('%I:%M %p')}\n"
                            f"Guests: {booking.guests}\n"
                            f"Booking fee: ₹{booking.amount_advance}\n"
                            f"Occasion: {booking.get_occasion_display()}\n\n"
                            f"Chandru Restaurant"
                        ),
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        recipient_list=[request.user.email],
                        fail_silently=False,
                    )
                except Exception:
                    logger.exception('Could not send booking email for booking %s', booking.id)

            request.session['last_booking_id'] = booking.id
            return redirect('booking_payment', booking_id=booking.id)
    else:
        form = TableBookingForm()

    return render(request, 'booking/booking_form.html', _booking_form_context(form))


# Kept as a Python alias for integrations importing the old view name.
book_table = booking_create


@login_required
def booking_payment(request, booking_id):
    with transaction.atomic():
        booking = get_object_or_404(
            TableBooking.objects.select_for_update(), pk=booking_id, user=request.user,
        )
        if booking.status == 'pending_payment' and timezone.now() >= (
            booking.created_at + timedelta(minutes=PAYMENT_HOLD_MINUTES)
        ):
            booking.status = 'expired'
            booking.save(update_fields=['status'])
            messages.error(request, 'Payment time expired. Please create a new booking request.')
            return redirect('booking_status', booking_id=booking.pk)
    if booking.status != 'pending_payment' or booking.payment_status != 'unpaid':
        return redirect('booking_status', booking_id=booking.pk)

    expires_at = booking.created_at + timedelta(minutes=PAYMENT_HOLD_MINUTES)
    seconds_left = max(int((expires_at - timezone.now()).total_seconds()), 0)
    return render(request, 'orders/razorpay_checkout.html', {
        'booking': booking,
        'payment_hold_minutes': PAYMENT_HOLD_MINUTES,
        'seconds_left': seconds_left,
        'payment_mode': settings.PAYMENT_MODE,
        'checkout_amount': booking.amount_advance,
        'qr_only': True,
    })


@login_required
@require_POST
def booking_payment_confirm(request, booking_id):
    with transaction.atomic():
        booking = get_object_or_404(
            TableBooking.objects.select_for_update(),
            pk=booking_id,
            user=request.user,
        )
        if booking.payment_status in ('submitted', 'paid') and booking.status == 'pending_approval':
            messages.info(request, 'Payment is submitted and awaiting verification and admin approval.')
            return redirect('booking_status', booking_id=booking.pk)
        if booking.status != 'pending_payment' or booking.payment_status != 'unpaid':
            messages.error(request, 'This booking is no longer waiting for payment.')
            return redirect('booking_status', booking_id=booking.pk)
        if timezone.now() >= booking.created_at + timedelta(minutes=PAYMENT_HOLD_MINUTES):
            booking.status = 'expired'
            booking.save(update_fields=['status'])
            messages.error(request, 'Payment time expired. Please create a new booking request.')
            return redirect('booking_status', booking_id=booking.pk)
        if not verify_payment(request, booking):
            messages.error(request, 'We could not verify this payment. Please try again.')
            return redirect('booking_payment', booking_id=booking.pk)

        now = timezone.now()
        booking.payment_status = 'submitted'
        booking.payment_submitted_at = now
        booking.status = 'pending_approval'
        booking.save(update_fields=[
            'payment_status', 'payment_submitted_at', 'status',
        ])

    messages.success(request, 'Payment submitted, awaiting verification.')
    return redirect('booking_status', booking_id=booking.pk)


@login_required
def booking_status(request, booking_id):
    with transaction.atomic():
        booking = get_object_or_404(
            TableBooking.objects.select_for_update(), pk=booking_id, user=request.user,
        )
        if booking.status == 'pending_payment' and timezone.now() >= (
            booking.created_at + timedelta(minutes=PAYMENT_HOLD_MINUTES)
        ):
            booking.status = 'expired'
            booking.save(update_fields=['status'])
        _send_admin_delay_reminder(booking)
    approval_seconds_left = 0
    if booking.payment_submitted_at:
        approval_seconds_left = max(
            int((
                booking.payment_submitted_at
                + timedelta(minutes=ADMIN_APPROVAL_MINUTES)
                - timezone.now()
            ).total_seconds()),
            0,
        )
    return render(request, 'booking/booking_success.html', {
        'booking': booking,
        'approval_seconds_left': approval_seconds_left,
    })


@login_required
def booking_status_json(request, booking_id):
    with transaction.atomic():
        booking = get_object_or_404(
            TableBooking.objects.select_for_update(), pk=booking_id, user=request.user,
        )
        _send_admin_delay_reminder(booking)

    now = timezone.now()
    approval_seconds_left = 0
    if booking.payment_submitted_at:
        approval_seconds_left = max(
            int((
                booking.payment_submitted_at
                + timedelta(minutes=ADMIN_APPROVAL_MINUTES)
                - now
            ).total_seconds()),
            0,
        )
    return JsonResponse({
        'status': booking.status,
        'payment_status': booking.payment_status,
        'payment_status_display': booking.get_payment_status_display(),
        'tables': booking.table_numbers,
        'approval_seconds_left': approval_seconds_left,
        'call_restaurant': approval_seconds_left == 0
            and booking.status == 'pending_approval',
    })


@login_required
def check_availability(request):
    """AJAX endpoint: are seats free for this date + time + guests?
    This is only a hint for the customer - the admin picks the real table(s),
    so for big parties we do not promise a number of tables."""
    date = request.GET.get('date')
    time = request.GET.get('time')
    guests = request.GET.get('guests', 1)

    try:
        guests = int(guests)
    except (TypeError, ValueError):
        guests = 1

    if not date or not time:
        return JsonResponse({'available': False, 'message': 'Date and time required'})

    if guests < 1:
        return JsonResponse({
            'available': False,
            'message': '⚠️ At least 1 guest is required.'
        })

    if guests > MAX_GUESTS:
        return JsonResponse({
            'available': False,
            'message': f'⚠️ Max {MAX_GUESTS} guests allowed per booking.'
        })

    slot_start = _parse_slot(date, time)
    if slot_start is None:
        return JsonResponse({'available': False, 'message': 'Invalid date or time'})

    if _is_past_slot(slot_start):
        return JsonResponse({
            'available': False,
            'message': '⚠️ This date/time is in the past. Please choose a future slot.'
        })

    big_party = guests > SEATS_PER_TABLE
    needed = tables_needed(guests)
    free_tables = _free_tables(slot_start, guests)
    free_seats = sum(t.capacity for t in free_tables)
    n = len(free_tables)

    if not _enough_free_seats(free_tables, guests):
        if not big_party:
            msg = '❌ No table free for this time. Try another slot.'
        else:
            msg = (f'❌ Not enough free seats for {guests} guests at this time '
                   f'({free_seats} seats free). Try another time or fewer guests.')
        return JsonResponse({
            'available': False,
            'remaining': free_seats,
            'tables_needed': needed,
            'message': msg,
        })

    if not big_party:
        msg = (f'✅ Available! {n} table{"s" if n != 1 else ""} free for this slot. '
               'Your table will be confirmed by the admin.')
    else:
        msg = (f'✅ Available! Our team will arrange seating for {guests} guests '
               'and confirm your booking.')
    return JsonResponse({
        'available': True,
        'remaining': free_seats,
        'tables_needed': needed,
        'message': msg,
    })


@login_required
def table_status_for_slot(request):
    """AJAX endpoint: per-table free/booked status for a given date + time.
    The customer no longer picks a table, but this stays so existing URLs and
    any admin/status widgets that call it keep working."""
    date = request.GET.get('date')
    time = request.GET.get('time')
    guests = request.GET.get('guests', 1)

    try:
        guests = int(guests)
    except (TypeError, ValueError):
        guests = 1

    slot_start = _parse_slot(date, time)
    if slot_start is None:
        return JsonResponse({'tables': []})

    busy_ids = busy_table_ids_for_slot(slot_start)
    big_party = guests > SEATS_PER_TABLE

    tables = Table.objects.all().order_by('number')
    data = [
        {
            'id': t.id,
            'number': t.number,
            'capacity': t.capacity,
            'busy': t.id in busy_ids,
            'fits': True if big_party else t.capacity >= guests,
        }
        for t in tables
    ]
    return JsonResponse({
        'tables': data,
        'tables_needed': tables_needed(guests),
        'seats_per_table': SEATS_PER_TABLE,
    })


@login_required
def bookings_for_date(request):
    """AJAX endpoint: bookings for a given date, plus how many seats are held
    at the chosen time (or right now, for today).
    There is no 2-hour window any more, so no 'until' time is sent."""
    date = request.GET.get('date')
    time = request.GET.get('time')

    if not date:
        return JsonResponse({
            'bookings': [],
            'tables': [],
            'total_capacity': 0,
            'booked_guests': 0,
            'remaining': 0,
        })

    try:
        datetime.strptime(date, '%Y-%m-%d')
    except (TypeError, ValueError):
        return JsonResponse({'bookings': [], 'tables': [], 'total_capacity': 0,
                             'booked_guests': 0, 'remaining': 0})

    # Rejected and cancelled bookings are not shown (they do not hold a table)
    bookings = (TableBooking.objects.filter(booking_date=date)
                .exclude(status__in=INACTIVE_STATUSES)
                .prefetch_related('extra_tables')
                .order_by('booking_time'))

    data = []
    for b in bookings:
        data.append({
            'time': b.booking_time.strftime('%I:%M %p'),
            'until': '',
            'guests': b.guests,
            # 0 while the admin has not chosen tables yet
            'tables_count': (1 if b.table_id else 0) + len(b.extra_tables.all()),
            'opened': b.released,
            'status': b.status,
        })

    tables = list(Table.objects.values('id', 'capacity'))
    total_capacity = sum(t['capacity'] for t in tables)

    # Seats held at the chosen time; if no time chosen, use "now" for today
    slot = _parse_slot(date, time) if time else None
    if slot is None and date == str(timezone.localdate()):
        slot = timezone.now()

    booked_seats = 0
    if slot is not None:
        busy_ids = busy_table_ids_for_slot(slot)
        booked_seats = sum(t['capacity'] for t in tables if t['id'] in busy_ids)

    return JsonResponse({
        'bookings': data,
        'tables': tables,
        'total_capacity': total_capacity,
        'booked_guests': booked_seats,
        'remaining': total_capacity - booked_seats,
    })


@login_required
def booking_success(request):
    booking_id = request.session.get('last_booking_id')
    booking = TableBooking.objects.filter(id=booking_id, user=request.user).first()
    if booking:
        return redirect('booking_status', booking_id=booking.pk)
    return render(request, 'booking/booking_success.html', {'booking': None})


@login_required
def booking_history(request):
    today = timezone.localdate()
    all_bookings = TableBooking.objects.filter(user=request.user)
    upcoming_bookings = all_bookings.filter(booking_date__gte=today)
    past_bookings = all_bookings.filter(booking_date__lt=today)

    context = {
        'upcoming_bookings': upcoming_bookings,
        'past_bookings': past_bookings,
    }
    return render(request, 'booking/booking_history.html', context)


@login_required
def cancel_booking(request, booking_id):
    booking = get_object_or_404(TableBooking, id=booking_id, user=request.user)

    # Already cancelled / rejected, or the table was already opened for the guests
    if booking.status in INACTIVE_STATUSES:
        messages.info(request, 'This booking is already closed.')
        return redirect('booking_history')
    if booking.released:
        messages.error(request, 'This booking is already in progress and cannot be cancelled.')
        return redirect('booking_history')

    if request.method == 'POST':
        with transaction.atomic():
            booking = get_object_or_404(
                TableBooking.objects.select_for_update(), pk=booking_id, user=request.user,
            )
            if booking.status in INACTIVE_STATUSES or booking.released:
                messages.error(request, 'This booking can no longer be cancelled.')
                return redirect('booking_history')
            fields = ['status']
            if booking.payment_status == 'paid':
                try:
                    result = refund_booking_payment(booking)
                except NotImplementedError as exc:
                    messages.error(request, str(exc))
                    return redirect('booking_history')
                if result.get('status') != 'refunded':
                    messages.error(request, 'Could not refund this booking. It was not cancelled.')
                    return redirect('booking_history')
                booking.payment_status = 'refunded'
                booking.refund_ref = result.get('ref', '')
                booking.refunded_at = timezone.now()
                fields += ['payment_status', 'refund_ref', 'refunded_at']
            booking.status = 'cancelled'
            booking.save(update_fields=fields)
        messages.success(request, 'Your booking has been cancelled.')
        return redirect('booking_history')

    return render(request, 'booking/booking/cancel_confirm.html', {'booking': booking})