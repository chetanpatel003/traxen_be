from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views
from . import auth_views
from . import otp_views
from . import goal_views
from . import pending_transaction_views
from . import learning_views
from . import analytics_views
from . import initial_sync_views
from . import money_views
from . import profile_views

router = DefaultRouter()
router.register(r'accounts', views.AccountViewSet)
router.register(r'account-types', views.AccountTypeViewSet)
router.register(r'transactions', views.TransactionViewSet)
router.register(r'categories', views.CategoryViewSet)
router.register(r'tags', views.TagViewSet)
router.register(r'budgets', views.BudgetViewSet)
router.register(r'goals', goal_views.GoalViewSet, basename='goal')

urlpatterns = [
    path('', include(router.urls)),
    path('dashboard/', views.dashboard_view, name='dashboard'),

    # Financial analytics (read-only, derived) — /api/analytics/*
    path('analytics/', include('analytics.urls')),

    # Splitwise integration (live proxy + two-way split sync) — /api/splitwise/*
    path('splitwise/', include('splitwise.urls')),

    # Push notifications (device registration, preferences, feed) — /api/notifications/*
    path('notifications/', include('notifications.urls')),

    # Trixy AI assistant (read-only chat over the user's own data) — /api/trixy/*
    path('trixy/', include('trixy.urls')),
    path('profile/emergency-fund/', views.emergency_fund_view, name='emergency-fund'),

    # Money sources — the unified Home carousel (bank + card + Splitwise + cash) and the
    # per-source header/summary/insights behind each tile.
    path('money-sources/', money_views.money_sources_view, name='money-sources'),
    path('money-sources/account/<int:account_id>/',
         money_views.account_source_view, name='money-source-account'),
    path('money-sources/account/<int:account_id>/insights/',
         money_views.account_insights_view, name='money-source-account-insights'),

    # Manually maintained cash
    path('cash/categories/', money_views.cash_categories_view, name='cash-categories'),
    path('cash/categories/<int:pk>/', money_views.cash_category_detail_view,
         name='cash-category-detail'),

    # The bank SMS a transaction was parsed from (read-only).
    path('transactions/<int:pk>/source-sms/', money_views.transaction_source_sms_view,
         name='transaction-source-sms'),

    # Manual balance correction — records the delta as an adjustment transaction.
    path('accounts/<int:pk>/adjust-balance/', profile_views.adjust_balance_view,
         name='account-adjust-balance'),
    
    # Authentication endpoints
    path('auth/signup/', auth_views.signup_view, name='signup'),
    path('auth/login/', auth_views.login_view, name='login'),
    path('auth/google/', auth_views.google_auth_view, name='google-auth'),
    path('auth/google/link/', auth_views.google_link_view, name='google-link'),
    path('auth/complete-profile/', auth_views.complete_profile_view, name='complete-profile'),
    path('auth/delete-account/', auth_views.delete_account_view, name='delete-account'),
    path('auth/profile/<int:user_id>/', auth_views.get_profile_view, name='get-profile'),
    # Self-profile for Settings — keyed on the token, not a user_id in the URL.
    path('auth/me/', profile_views.me_view, name='auth-me'),
    path('auth/verify-code/', auth_views.verify_code_view, name='verify-code'),
    path('auth/refresh-token/', auth_views.refresh_token_view, name='refresh-token'),
    
    # OTP endpoints
    path('auth/send-otp/', otp_views.send_otp_view, name='send-otp'),
    path('auth/verify-otp/', otp_views.verify_otp_view, name='verify-otp'),
    path('auth/resend-otp/', otp_views.resend_otp_view, name='resend-otp'),
    
    # Pending Transaction endpoints
    path('sms/pending/', pending_transaction_views.list_pending_transactions, name='list-pending-transactions'),
    path('sms/pending/count/', pending_transaction_views.get_pending_count, name='pending-count'),
    path('sms/pending/bulk-approve/', pending_transaction_views.bulk_approve_pending_transactions, name='bulk-approve-pending'),
    path('sms/pending/<int:pk>/', pending_transaction_views.get_pending_transaction, name='get-pending-transaction'),
    path('sms/pending/<int:pk>/approve/', pending_transaction_views.approve_pending_transaction, name='approve-pending-transaction'),
    path('sms/pending/<int:pk>/reject/', pending_transaction_views.reject_pending_transaction, name='reject-pending-transaction'),
    path('sms/pending/<int:pk>/edit/', pending_transaction_views.edit_pending_transaction, name='edit-pending-transaction'),
    
    # Learning System endpoints
    path('sms/learn/', learning_views.record_correction, name='record-correction'),
    path('sms/merchant-mappings/', learning_views.list_merchant_mappings, name='list-merchant-mappings'),
    path('sms/merchant-mappings/stats/', learning_views.get_mapping_stats, name='mapping-stats'),
    path('sms/merchant-mappings/<int:mapping_id>/', learning_views.delete_merchant_mapping, name='delete-merchant-mapping'),
    
    # Analytics endpoints
    path('sms/analytics/', analytics_views.get_analytics, name='get-analytics'),
    path('sms/analytics/summary/', analytics_views.get_analytics_summary, name='get-analytics-summary'),
    
    # Initial SMS Sync endpoints
    path('sms/initial-sync/', initial_sync_views.initial_sync_view, name='initial-sync'),
    path('sms/initial-sync-status/', initial_sync_views.initial_sync_status_view, name='initial-sync-status'),
    path('sms/mark-initial-sync-complete/', initial_sync_views.mark_initial_sync_complete_view, name='mark-initial-sync-complete'),
]
