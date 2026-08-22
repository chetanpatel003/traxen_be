from django.urls import path

from . import views

urlpatterns = [
    # Connection (OAuth2)
    path('status/', views.status_view, name='splitwise-status'),
    path('connect/', views.connect_view, name='splitwise-connect'),
    path('callback/', views.callback_view, name='splitwise-callback'),
    path('disconnect/', views.disconnect_view, name='splitwise-disconnect'),

    # Live proxy (nothing stored)
    path('balance/', views.balance_view, name='splitwise-balance'),
    path('activity/', views.activity_view, name='splitwise-activity'),
    path('me/', views.me_view, name='splitwise-me'),
    path('friends/', views.friends_view, name='splitwise-friends'),
    path('groups/', views.groups_view, name='splitwise-groups'),
    path('expenses/', views.expenses_view, name='splitwise-expenses'),
    path('expenses/<int:expense_id>/', views.expense_detail_view, name='splitwise-expense-detail'),

    # Two-way
    path('sync/', views.sync_view, name='splitwise-sync'),  # import expenses -> transactions
    path('transactions/<int:pk>/split/', views.split_transaction_view, name='splitwise-split'),
]
