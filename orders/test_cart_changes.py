from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from menu.models import Category, FoodItem
from .models import Order
from .views import _calc_tip


class CartTipTests(TestCase):
    def setUp(self):
        category = Category.objects.create(name='Cart Tips', slug='cart-tips')
        self.food = FoodItem.objects.create(
            category=category,
            name='Tip Test Dish',
            price='100.00',
        )

    def place_order(self, tip_amount):
        self.client.post(
            reverse('orders:add_to_cart', args=[self.food.pk]),
            {'quantity': 1},
        )
        return self.client.post(reverse('orders:confirm_order'), {
            'guest_name': 'Tip Customer',
            'guest_phone': '1234567890',
            'order_type': 'takeaway',
            'tip_amount': tip_amount,
        })

    def test_fixed_tip_calculation_accepts_only_supported_amounts(self):
        self.assertEqual(_calc_tip(Decimal('100.00'), '0'), Decimal('0.00'))
        self.assertEqual(_calc_tip(Decimal('100.00'), '50'), Decimal('50.00'))
        self.assertEqual(_calc_tip(Decimal('100.00'), '100'), Decimal('100.00'))
        self.assertEqual(_calc_tip(Decimal('100.00'), '5'), Decimal('0.00'))
        self.assertEqual(_calc_tip(Decimal('100.00'), '75'), Decimal('0.00'))

    def test_cart_has_no_customer_type_dropdown(self):
        self.client.post(
            reverse('orders:add_to_cart', args=[self.food.pk]),
            {'quantity': 1},
        )
        response = self.client.get(reverse('orders:view_cart'))

        self.assertNotContains(response, 'name="customer_type"')

    def test_confirmed_order_and_payment_use_server_calculated_fixed_tip(self):
        response = self.place_order('50')

        order = Order.objects.get()
        self.assertEqual(order.total_amount, Decimal('150.00'))
        self.assertIn(reverse('orders:initiate_payment', args=[order.pk]), response.url)

        payment = self.client.get(response.url)
        self.assertContains(payment, '150.00')

    def test_invalid_tip_amount_is_saved_as_no_tip(self):
        self.place_order('75')

        order = Order.objects.get()
        self.assertEqual(order.total_amount, Decimal('100.00'))

    def test_ajax_confirm_returns_payment_redirect_only_after_success(self):
        self.client.post(
            reverse('orders:add_to_cart', args=[self.food.pk]),
            {'quantity': 1},
        )
        response = self.client.post(
            reverse('orders:confirm_order'),
            {
                'guest_name': 'Tip Customer',
                'guest_phone': '1234567890',
                'order_type': 'takeaway',
                'tip_amount': '50',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        order = Order.objects.get()
        self.assertTrue(data['success'])
        self.assertEqual(
            data['redirect_url'],
            reverse('orders:initiate_payment', args=[order.pk]),
        )

    def test_ajax_confirm_returns_error_without_creating_order(self):
        response = self.client.post(
            reverse('orders:confirm_order'),
            {
                'guest_name': '',
                'guest_phone': '1234567890',
                'order_type': 'takeaway',
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['success'])
        self.assertEqual(Order.objects.count(), 0)
