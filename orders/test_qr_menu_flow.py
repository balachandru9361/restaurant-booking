from django.test import TestCase
from django.urls import reverse

from booking.models import Table
from menu.models import Category, FoodItem


class QRMenuFlowTests(TestCase):
    def setUp(self):
        self.table = Table.objects.create(number=17, capacity=4)
        category = Category.objects.create(name='QR Menu', slug='qr-menu')
        FoodItem.objects.create(
            category=category,
            name='QR Menu Dish',
            price='10.00',
        )

    def test_scan_saves_table_and_welcome_targets_public_menu(self):
        response = self.client.get(
            reverse('orders:select_table', args=[self.table.pk])
        )

        self.assertRedirects(
            response,
            reverse('qr_welcome'),
            fetch_redirect_response=False,
        )
        self.assertEqual(self.client.session['selected_table'], self.table.pk)

        welcome = self.client.get(reverse('qr_welcome'))
        self.assertEqual(welcome.status_code, 200)
        self.assertEqual(welcome.context['menu_url'], reverse('menu_list'))
        self.assertContains(welcome, 'var MENU = "/menu/"')

        menu = self.client.get(reverse('menu_list'))
        self.assertEqual(menu.status_code, 200)
