from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from orders.models import Order, OrderItem
from reviews.models import Review
from .models import Category, FoodItem


class MenuItemDietFormTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username='menu-admin',
            email='menu-admin@example.com',
            password='test-password',
        )
        self.client.force_login(self.admin)
        self.category = Category.objects.create(name='Fish', slug='fish')

    def test_add_and_edit_menu_item_can_change_diet(self):
        add_response = self.client.post(
            reverse('dashboard:add_menu_item'),
            {
                'category': self.category.pk,
                'name': 'Nethili 65',
                'description': '',
                'price': '120.00',
                'is_veg': 'False',
                'is_available': 'on',
            },
        )
        self.assertRedirects(add_response, reverse('dashboard:manage_menu'))
        item = FoodItem.objects.get(name='Nethili 65')
        self.assertFalse(item.is_veg)

        edit_url = reverse('dashboard:edit_menu_item', args=[item.pk])
        edit_response = self.client.get(edit_url)
        self.assertEqual(edit_response.status_code, 200)
        self.assertIs(edit_response.context['form']['is_veg'].value(), False)
        self.assertIn('value="False" selected', edit_response.content.decode())
        self.assertEqual(
            edit_response.content.decode().count(
                'ADDITIONAL IMAGES (optional, select 2-3):'
            ),
            1,
        )

        edit_response = self.client.post(
            edit_url,
            {
                'category': self.category.pk,
                'name': item.name,
                'description': '',
                'price': '120.00',
                'is_veg': 'True',
                'is_available': 'on',
            },
        )
        self.assertRedirects(edit_response, reverse('dashboard:manage_menu'))
        item.refresh_from_db()
        self.assertTrue(item.is_veg)


class ItemDetailOrderRatingTests(TestCase):
    def setUp(self):
        category = Category.objects.create(name='Main dishes', slug='main-dishes')
        self.item = FoodItem.objects.create(
            category=category,
            name='Chicken Biryani',
            description='A fragrant rice dish.',
            price='250.00',
        )

    def add_order_rating(self, name, rating, rated_at):
        order = Order.objects.create(
            guest_name=name,
            status='delivered',
            rating=rating,
            rated_at=rated_at,
        )
        OrderItem.objects.create(
            order=order,
            food_item=self.item,
            quantity=1,
            price=self.item.price,
        )
        return order

    def test_detail_shows_latest_ten_public_order_ratings_and_food_reviews(self):
        now = timezone.now()
        second_item = FoodItem.objects.create(
            category=self.item.category,
            name='Mutton Biryani',
            description='A spiced rice dish.',
            price='300.00',
        )
        for index in range(12):
            order = self.add_order_rating(
                f'Customer {index}',
                index % 5 + 1,
                now - timedelta(minutes=12 - index),
            )
            if index == 0:
                OrderItem.objects.create(
                    order=order,
                    food_item=self.item,
                    quantity=1,
                    price=self.item.price,
                    options_text='Extra spice',
                )
            if index == 11:
                OrderItem.objects.create(
                    order=order,
                    food_item=second_item,
                    quantity=1,
                    price=second_item.price,
                )

        reviewer = User.objects.create_user(username='food-reviewer')
        Review.objects.create(
            user=reviewer,
            food_item=self.item,
            rating=4,
            comment='Fresh and delicious.',
        )

        response = self.client.get(reverse('item_detail', args=[self.item.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['order_rating_count'], 12)
        self.assertEqual(response.context['order_avg_rating'], 2.8)
        self.assertEqual(len(response.context['order_ratings']), 10)
        self.assertEqual(response.context['order_ratings'][0].guest_name, 'Customer 11')
        self.assertEqual(response.context['order_ratings'][-1].guest_name, 'Customer 2')
        self.assertContains(response, 'Customer 11')
        self.assertContains(response, 'Fair')
        self.assertContains(response, 'Fresh and delicious.')
        self.assertContains(response, '12 ratings')

        second_response = self.client.get(
            reverse('item_detail', args=[second_item.pk]),
        )
        self.assertEqual(second_response.context['order_rating_count'], 1)
        self.assertEqual(second_response.context['order_avg_rating'], 2)
        self.assertContains(second_response, 'Customer 11')
        self.assertContains(second_response, 'Fair')
        self.assertNotContains(second_response, 'No reviews yet for this dish.')

    def test_detail_shows_guest_fallback_and_empty_message_when_no_reviews_exist(self):
        self.add_order_rating('', 1, timezone.now())
        response = self.client.get(reverse('item_detail', args=[self.item.pk]))
        self.assertContains(response, 'Guest')
        self.assertContains(response, 'Poor')

        Order.objects.all().delete()
        empty_response = self.client.get(reverse('item_detail', args=[self.item.pk]))
        self.assertContains(empty_response, 'No reviews yet for this dish.')

    def test_menu_list_does_not_show_order_rating_summary(self):
        self.add_order_rating('Public Customer', 5, timezone.now())

        response = self.client.get(reverse('menu_list'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Customer rating')
        self.assertNotContains(response, 'rating-summary')
