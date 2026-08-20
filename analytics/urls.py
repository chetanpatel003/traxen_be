from django.urls import path

from . import views

urlpatterns = [
    path('overview/', views.overview, name='analytics-overview'),
    path('financial-health/', views.financial_health, name='analytics-financial-health'),
    path('trends/', views.trends, name='analytics-trends'),
    path('spending/', views.spending, name='analytics-spending'),
    path('goals/', views.goals, name='analytics-goals'),
    path('behavior/', views.behavior, name='analytics-behavior'),
]
