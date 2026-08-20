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


def _win_payload(w):
    return {
        'type': w['type'],
        'start_date': w['startDate'].date().isoformat(),
        'end_date': w['endDate'].date().isoformat(),
        'days_total': w['daysTotal'],
        'days_elapsed': w['daysElapsed'],
        'days_remaining': w['daysRemaining'],
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def cards(request):
    """Analytics v2 — the four cards from one engine (spec §6, AnalyticsResultV2).

    The dropdown drives TWO resolvers: a backward trailing window (Financial Health,
    Budget Performance) and a forward forecast horizon (Money Forecast, Safe to Spend).
    ?range=this_month|3m|6m|all_time|specific_month|custom  (+ month=YYYY-MM for
    specific_month, +start_date/end_date for custom).
    """
    user = request.user
    today = timezone.now()
    selection = periods.normalize_selection(request.query_params.get('range'))

    start_date = end_date = month = None
    try:
        if selection == 'customRange':
            sd, ed = request.query_params.get('start_date'), request.query_params.get('end_date')
            if not sd or not ed:
                return Response({'error': 'custom range requires start_date and end_date',
                                 'code': 'INVALID_RANGE'}, status=status.HTTP_400_BAD_REQUEST)
            start_date = datetime.strptime(sd, '%Y-%m-%d').date()
            end_date = datetime.strptime(ed, '%Y-%m-%d').date()
        elif selection == 'specificMonth':
            m = request.query_params.get('month')
            if not m:
                return Response({'error': 'specific_month requires month=YYYY-MM',
                                 'code': 'INVALID_RANGE'}, status=status.HTTP_400_BAD_REQUEST)
            month = datetime.strptime(f'{m}-01', '%Y-%m-%d').date()
    except ValueError:
        return Response({'error': 'Bad date parameter (expected YYYY-MM-DD / YYYY-MM)',
                         'code': 'INVALID_RANGE'}, status=status.HTTP_400_BAD_REQUEST)

    inception = _earliest_transaction_date(user)
    trailing = periods.resolve_trailing_window(
        selection, today, start_date=start_date, end_date=end_date, month=month, inception=inception)
    horizon = periods.resolve_forecast_horizon(
        selection, today, start_date=start_date, end_date=end_date, month=month)

    # Financial Health reuses the existing engine (unchanged formulas) over the
    # trailing window, adapted into the ResolvedRange it expects.
    try:
        rr = ResolvedRange(key=selection, start=trailing['startDate'], end=trailing['endDate'],
                           prev_start=trailing['previousStartDate'], prev_end=trailing['previousEndDate'])
        financial_health = build_health(user, rr)
    except Exception:
        logger.exception('cards: financial_health failed')
        financial_health = None

    try:
        budget_perf = budget_performance.compute(user, trailing)
    except Exception:
        logger.exception('cards: budget_performance failed')
        budget_perf = {'available': False, 'emptyState': 'Unavailable'}

    try:
        forecast = money_forecast.compute(user, horizon, today=today)
    except Exception:
        logger.exception('cards: money_forecast failed')
        forecast = {'value': None, 'label': 'Not enough data', 'actualOrEstimated': None,
                    'confidence': None}

    try:
        sts = safe_to_spend.compute(user, horizon, today=today)
    except Exception:
        logger.exception('cards: safe_to_spend failed')
        sts = {'total': None, 'daily': None, 'status': None, 'dataAvailability': 'unavailable'}

    return Response({
        'selection': selection,
        'trailingWindow': {**_win_payload(trailing), 'is_current': trailing['isCurrent']},
        'forecastHorizon': {**_win_payload(horizon), 'is_forecastable': horizon['isForecastable']},
        'financialHealth': financial_health,
        'budgetPerformance': budget_perf,
        'moneyForecast': forecast,
        'safeToSpend': sts,
    })
