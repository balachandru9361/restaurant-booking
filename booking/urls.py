from django.urls import path
from . import views

urlpatterns = [
    path('book/', views.booking_create, name='book_table'),
    path('<int:booking_id>/payment/', views.booking_payment, name='booking_payment'),
    path('<int:booking_id>/payment/confirm/', views.booking_payment_confirm, name='booking_payment_confirm'),
    path('<int:booking_id>/status/', views.booking_status, name='booking_status'),
    path('<int:booking_id>/status.json', views.booking_status_json, name='booking_status_json'),
    path('success/', views.booking_success, name='booking_success'),
    path('history/', views.booking_history, name='booking_history'),
    path('cancel/<int:booking_id>/', views.cancel_booking, name='cancel_booking'),
    path('check-availability/', views.check_availability, name='check_availability'),
    path('table-status/', views.table_status_for_slot, name='table_status'),
    path('bookings-for-date/', views.bookings_for_date, name='bookings_for_date'),
]