from django.urls import path
from . import views

app_name = 'sms_parser'

urlpatterns = [
    path('receive/', views.receive_sms, name='receive_sms'),
    path('stats/', views.sms_stats, name='sms_stats'),
    path('sync/', views.sync_transactions, name='sync_transactions'),
    path('sync-info/', views.get_sync_info, name='get_sync_info'),
]
