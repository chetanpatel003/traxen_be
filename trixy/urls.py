from django.urls import path

from . import views

urlpatterns = [
    path('chats/', views.ChatListView.as_view(), name='trixy-chats'),
    path('chats/<int:pk>/', views.ChatDetailView.as_view(), name='trixy-chat-detail'),
    path('messages/', views.SendMessageView.as_view(), name='trixy-send'),
]
