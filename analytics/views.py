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


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def card_detail(request, key):
    """
    Detail payload for ONE insight card.

    Fetched only when a card is opened, so a heavy computation never delays Analytics
    Home, and a failure here is confined to the card the user tapped (spec §24/§25).

    key: financial-health | budget-performance | money-forecast | safe-to-spend
    """
    from datetime import date as _date
    from .services import card_details, engine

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

    valid = {'financial-health', 'budget-performance', 'money-forecast', 'safe-to-spend'}
    if key not in valid:
        return Response({'error': f'Unknown card {key!r}', 'code': 'UNKNOWN_CARD'},
                        status=status.HTTP_404_NOT_FOUND)

    try:
        # The card summary comes from the SAME engine the home screen used, so a detail
        # screen can never show a different headline number from the tile that opened it.
        cards = engine.calculate(request.user, range_key, start_date, end_date)
        period = cards.get('period', {})
        payload = {'period': period}

        if key == 'financial-health':
            payload['card'] = cards.get('financialHealth', {})
            # The 7-component breakdown lives in the health service; a component with no
            # data reports available=False rather than a misleading zero.
            resolved = _resolve_for_health(request.user, range_key, start_date, end_date)
            payload['breakdown'] = resolved

        elif key == 'budget-performance':
            payload['card'] = cards.get('budgetPerformance', {})
            p_start = _parse_iso(period.get('start_date'))
            p_end = _parse_iso(period.get('end_date'))
            if p_start and p_end:
                payload['split'] = card_details.budget_split(request.user, p_start, p_end)

        elif key == 'money-forecast':
            card = cards.get('moneyForecast', {})
            payload['card'] = card
            if card.get('available'):
                payload['series'] = card_details.forecast_series(
                    request.user,
                    _date.today(),
                    int(card.get('horizon_days') or 30),
                    card.get('projected_balance'),
                )

        elif key == 'safe-to-spend':
            payload['card'] = cards.get('safeToSpend', {})

        return Response(payload)
    except Exception:
        logger.exception('card_detail: failed for %s', key)
        return Response({'error': "Couldn't calculate this insight", 'code': 'DETAIL_ERROR'},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR)


def _parse_iso(value):
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def _resolve_for_health(user, range_key, start_date, end_date):
    """The health score's component breakdown for the selected period."""
    from .services import date_ranges, health
    resolved = date_ranges.resolve(
        user, range_key,
        start_date.isoformat() if start_date else None,
        end_date.isoformat() if end_date else None,
    )
    return health.build_health(user, resolved)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def weekly_spending(request):
    """
    GET /api/analytics/weekly-spending/ — spend per day for the current week (Mon–Sun).

    Built from the same transfer-clean scope the rest of analytics uses, so the Home chart
    cannot disagree with the Analytics page. Days that have not happened yet are returned
    with `future: true` rather than a zero, so the chart can stop the line at today
    instead of drawing a cliff to the floor.
    """
    from datetime import timedelta
    from decimal import Decimal

    from django.db.models import Sum
    from django.db.models.functions import TruncDate

    from .services.transfers import AnalyticsScope

    today = timezone.localtime().date()
    monday = today - timedelta(days=today.weekday())
    start = timezone.make_aware(datetime.combine(monday, datetime.min.time()))
    end = timezone.localtime()

    try:
        scope = AnalyticsScope(request.user, start, end)
        rows = (scope.expense_qs.annotate(d=TruncDate('date'))
                .values('d').annotate(t=Sum('amount')))
        by_day = {r['d']: Decimal(str(r['t'] or 0)) for r in rows if r['d']}

        names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
        days = []
        for i in range(7):
            day = monday + timedelta(days=i)
            amount = by_day.get(day, Decimal('0.00'))
            days.append({
                'day': names[i],
                'date': day.isoformat(),
                'amount': str(amount.quantize(Decimal('0.01'))),
                'future': day > today,
                'today': day == today,
            })

        spent = [Decimal(d['amount']) for d in days if not d['future']]
        total = sum(spent, Decimal('0.00'))
        return Response({
            'days': days,
            'total': str(total.quantize(Decimal('0.01'))),
            'average': str((total / len(spent)).quantize(Decimal('0.01'))) if spent else '0.00',
            'week_start': monday.isoformat(),
        })
    except Exception:
        logger.exception('weekly_spending failed')
        return Response({'error': "Couldn't load this week's spending", 'code': 'WEEKLY_ERROR'},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR)
