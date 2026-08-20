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

from .services.date_ranges import resolve, InvalidDateRange
from .services.snapshot import build_overview
from .services.health import build_health
from .services.trends import build_trends
from .services.spending import build_spending
from .services.goals import build_goals
from .services.behavior import build_behavior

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
