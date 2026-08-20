from django.urls import path

from . import views

urlpatterns = [
    path('register-device/', views.register_device_view, name='register-device'),
    path('unregister-device/', views.unregister_device_view, name='unregister-device'),
    path('preferences/', views.preferences_view, name='notification-preferences'),
    path('test/', views.test_push_view, name='notification-test'),
    path('read/', views.mark_read_view, name='notifications-mark-all-read'),
    path('<int:pk>/read/', views.mark_read_view, name='notification-mark-read'),
    path('', views.notifications_list_view, name='notifications-list'),
]
