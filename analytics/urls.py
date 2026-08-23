from django.urls import path

from . import views

urlpatterns = [
    path('overview/', views.overview, name='analytics-overview'),
    path('financial-health/', views.financial_health, name='analytics-financial-health'),
    path('trends/', views.trends, name='analytics-trends'),
    path('spending/', views.spending, name='analytics-spending'),
    path('goals/', views.goals, name='analytics-goals'),
    path('behavior/', views.behavior, name='analytics-behavior'),
    # v2 rolling-horizon engine: the four cards from one endpoint (dual resolvers).
    path('cards/', views.cards, name='analytics-cards'),
    # Detail payload for one card, fetched on tap so Home stays fast.
    path('card/<str:key>/', views.card_detail, name='analytics-card-detail'),
    # Daily spend for the current week — powers the Home chart.
    path('weekly-spending/', views.weekly_spending, name='analytics-weekly-spending'),
]
