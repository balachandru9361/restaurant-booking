from django.conf import settings


def create_payment(booking):
    if settings.PAYMENT_MODE == 'mock':
        return f'MOCK-{booking.pk}'
    if settings.PAYMENT_MODE == 'razorpay':
        # TODO: use a Razorpay client with RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET
        # and create an order via client.order.create(...).
        raise NotImplementedError('Razorpay order creation is not configured yet.')
    raise ValueError(f'Unsupported PAYMENT_MODE: {settings.PAYMENT_MODE}')


def verify_payment(request, booking):
    if settings.PAYMENT_MODE == 'mock':
        return True
    if settings.PAYMENT_MODE == 'razorpay':
        # TODO: verify the Razorpay signature using RAZORPAY_KEY_SECRET before
        # accepting payment; do not trust client-supplied payment status.
        raise NotImplementedError('Razorpay signature verification is not configured yet.')
    raise ValueError(f'Unsupported PAYMENT_MODE: {settings.PAYMENT_MODE}')


def refund(booking):
    if booking.payment_status == 'refunded':
        return {'status': 'refunded', 'ref': booking.refund_ref}
    if settings.PAYMENT_MODE == 'mock':
        return {'status': 'refunded', 'ref': f'RF-{booking.pk}'}
    if settings.PAYMENT_MODE == 'razorpay':
        # TODO: call client.payment.refund(payment_ref, {'speed': 'optimum'})
        # for an instant refund, using keys from RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET.
        raise NotImplementedError('Razorpay refunds are not configured yet.')
    raise ValueError(f'Unsupported PAYMENT_MODE: {settings.PAYMENT_MODE}')
