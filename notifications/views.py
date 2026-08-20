"""
Notification API: device registration, preferences, in-app feed, and a test push.
All endpoints require the app token (default SimpleTokenAuthentication + IsAuthenticated).
"""
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.utils import timezone

from .models import DeviceToken, NotificationLog
from .serializers import NotificationPreferenceSerializer, NotificationLogSerializer
from .services import get_prefs, send_test_push


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def register_device_view(request):
    """
    POST /api/notifications/register-device/
    { "token": "<fcm-token>", "platform": "android" }
    Upserts the token and (re)activates it for the current user.
    """
    token = request.data.get('token') or request.data.get('fcm_token')
    platform = request.data.get('platform', 'android')
    if not token:
        return Response({'error': 'token is required', 'code': 'MISSING_TOKEN'},
                        status=status.HTTP_400_BAD_REQUEST)
    _, created = DeviceToken.objects.update_or_create(
        token=token,
        defaults={
            'user': request.user, 'platform': platform,
            'is_active': True, 'last_used_at': timezone.now(),
        },
    )
    return Response({'success': True, 'created': created}, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def unregister_device_view(request):
    """POST /api/notifications/unregister-device/ { "token": "<fcm-token>" }"""
    token = request.data.get('token') or request.data.get('fcm_token')
    if not token:
        return Response({'error': 'token is required', 'code': 'MISSING_TOKEN'},
                        status=status.HTTP_400_BAD_REQUEST)
    DeviceToken.objects.filter(user=request.user, token=token).update(is_active=False)
    return Response({'success': True})


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def preferences_view(request):
    """GET/PATCH /api/notifications/preferences/ — read or update the user's toggles."""
    prefs = get_prefs(request.user)
    if request.method == 'PATCH':
        ser = NotificationPreferenceSerializer(prefs, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data)
    return Response(NotificationPreferenceSerializer(prefs).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def notifications_list_view(request):
    """GET /api/notifications/ — recent notifications (in-app feed) + unread count."""
    logs = list(NotificationLog.objects.filter(user=request.user)[:100])
    unread = NotificationLog.objects.filter(user=request.user, is_read=False).count()
    return Response({
        'count': len(logs),
        'unread': unread,
        'results': NotificationLogSerializer(logs, many=True).data,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def mark_read_view(request, pk=None):
    """POST /api/notifications/read/ (all) or /api/notifications/<id>/read/ (one)."""
    qs = NotificationLog.objects.filter(user=request.user)
    if pk:
        qs = qs.filter(id=pk)
    else:
        qs = qs.filter(is_read=False)
    qs.update(is_read=True)
    return Response({'success': True})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def test_push_view(request):
    """POST /api/notifications/test/ — send a test push to the caller's devices."""
    log = send_test_push(request.user)
    return Response({'success': True, 'status': log.status})
