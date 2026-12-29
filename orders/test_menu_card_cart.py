from django.test import TestCase
from django.urls import reverse

from menu.models import Category, FoodItem
class MenuCardCartTests(TestCase):
    def setUp(self):
        category = Category.objects.create(name='Card Cart', slug='card-cart')
        self.food = FoodItem.objects.create(
            category=category,
            name='Card Cart Dish',
            price='25.00',
        )

    def ajax_post(self, url, data=None):
        return self.client.post(
            url,
            data or {},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

    def test_add_increase_decrease_and_remove_card_item(self):
        add_url = reverse('orders:add_to_cart', args=[self.food.pk])
        update_url = reverse('orders:update_cart_qty', args=[self.food.pk])
        remove_url = reverse('orders:remove_from_cart', args=[self.food.pk])

        added = self.ajax_post(add_url, {'quantity': 1})
        self.assertTrue(added.json()['success'])
        self.assertEqual(added.json()['items'][0]['quantity'], 1)

        increased = self.ajax_post(update_url, {'action': 'inc'})
        self.assertTrue(increased.json()['success'])
        self.assertEqual(increased.json()['quantity'], 2)

        decreased = self.ajax_post(update_url, {'action': 'dec'})
        self.assertTrue(decreased.json()['success'])
        self.assertEqual(decreased.json()['quantity'], 1)

        removed = self.ajax_post(remove_url)
        self.assertTrue(removed.json()['success'])
        self.assertEqual(removed.json()['items'], [])

    def test_cart_data_returns_card_quantity_after_refresh(self):
        self.ajax_post(
            reverse('orders:add_to_cart', args=[self.food.pk]),
            {'quantity': 3},
        )

        data = self.client.get(reverse('orders:cart_data')).json()
        item = next(i for i in data['items'] if i['item_id'] == self.food.pk)

        self.assertEqual(item['quantity'], 3)
