"""Read-only analytics endpoints.

All are GET, authenticated, and accept a `range` query param (today, 7d, 30d,
this_month, 90d, 6m, 1y, all_time, custom) plus start_date/end_date for custom.
Each view is a thin wrapper: resolve the window, delegate to a service, return.
"""
import logging

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status

from django.utils import timezone
from datetime import datetime

from .services.date_ranges import resolve, InvalidDateRange, ResolvedRange, _earliest_transaction_date
from .services.snapshot import build_overview
from .services.health import build_health
from .services.trends import build_trends
from .services.spending import build_spending
from .services.goals import build_goals
from .services.behavior import build_behavior
from .services import periods, budget_performance, money_forecast, safe_to_spend

logger = logging.getLogger(__name__)


def _resolve(request):
    return resolve(
        request.user,
        range_key=request.query_params.get('range'),
        start_date=request.query_params.get('start_date'),
        end_date=request.query_params.get('end_date'),
    )


def _run(request, builder):
    try:
        resolved = _resolve(request)
    except InvalidDateRange as exc:
        return Response({'error': str(exc), 'code': 'INVALID_RANGE'},
                        status=status.HTTP_400_BAD_REQUEST)
    try:
        return Response(builder(request.user, resolved))
    except Exception:  # pragma: no cover - defensive; keep analytics from 500-crashing the app
        logger.exception("Analytics computation failed for user=%s", request.user.id)
        return Response({'error': 'Failed to compute analytics.', 'code': 'ANALYTICS_ERROR'},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def overview(request):
    return _run(request, build_overview)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def financial_health(request):
    return _run(request, build_health)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def trends(request):
    return _run(request, build_trends)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def spending(request):
    return _run(request, build_spending)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def goals(request):
    return _run(request, build_goals)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def behavior(request):
    return _run(request, build_behavior)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def cards(request):
    """Analytics v3 — the four tiles from ONE central engine (the simple-truth model).

    Grounded only in Income + Expenditure + Goals + Budget. Each tile carries a value,
    a green/yellow/red state, a one-line human insight, and the raw numbers behind it.
    ?range=this_week|this_month|past_3_months|past_6_months|all_time|custom
    (+ start_date & end_date for custom).
    """
    from .services import engine
    range_key = request.query_params.get('range') or 'this_month'
    start_date = end_date = None
    try:
        sd = request.query_params.get('start_date')
        ed = request.query_params.get('end_date')
        if sd:
            start_date = datetime.strptime(sd, '%Y-%m-%d').date()
        if ed:
            end_date = datetime.strptime(ed, '%Y-%m-%d').date()
    except ValueError:
        return Response({'error': 'Bad date parameter (expected YYYY-MM-DD)',
                         'code': 'INVALID_RANGE'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        result = engine.calculate(request.user, range_key, start_date, end_date)
    except Exception:
        logger.exception('cards: analytics engine failed')
        return Response({'error': 'Could not compute analytics', 'code': 'ENGINE_ERROR'},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    return Response(result)
