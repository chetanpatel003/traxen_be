import logging
import re

from django.conf import settings
from django.db.models import OuterRef, Subquery
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.authentication import SimpleTokenAuthentication
from . import agent
from .models import TrixyChat, TrixyMessage

logger = logging.getLogger('trixy')
HISTORY_TURNS = 12


class TokenOnlyAuthentication(SimpleTokenAuthentication):
    """Real Authorization header only. The parent's DEBUG `?user_id=` fallback is disabled
    here: Trixy exposes a user's financial data, so identity must come from a signed token."""

    def authenticate(self, request):
        if not request.META.get('HTTP_AUTHORIZATION'):
            return None
        return super().authenticate(request)


class TrixyBase(APIView):
    authentication_classes = [TokenOnlyAuthentication]
    permission_classes = [IsAuthenticated]


def message_json(m):
    return {'id': m.id, 'role': m.role, 'content': m.content, 'tool_steps': m.tool_steps or [],
            'cards': m.cards or [], 'status': m.status, 'created_at': m.created_at.isoformat()}


def strip_markdown(text):
    text = text or ''
    text = re.sub(r'(?m)^\s{0,3}#{1,6}\s+', '', text)            # headings
    text = re.sub(r'(?m)^\s*(?:[-*+]|\d+[.)])\s+', '', text)      # list bullets
    text = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', text)          # links -> label
    text = re.sub(r'(\*\*|__)(.+?)\1', r'\2', text, flags=re.S)  # bold
    text = re.sub(r'(?<![\w*])[*_](?=\S)(.+?)(?<=\S)[*_](?![\w*])', r'\1', text, flags=re.S)  # italic
    text = text.replace('`', '')
    text = text.replace('**', '').replace('__', '')
    return text


def _preview(text, n=80):
    text = ' '.join(strip_markdown(text).split())
    return text if len(text) <= n else text[:n - 1].rstrip() + '…'


def _title(text, n=40):
    text = ' '.join((text or '').split())
    return text if len(text) <= n else text[:n - 1].rstrip() + '…'


class ChatListView(TrixyBase):
    def get(self, request):
        last = TrixyMessage.objects.filter(chat=OuterRef('pk')).order_by('-created_at', '-id')
        chats = (TrixyChat.objects.filter(user=request.user)
                 .annotate(_last=Subquery(last.values('content')[:1]))
                 .order_by('-updated_at')[:50])
        return Response([{'id': c.id, 'title': c.title, 'updated_at': c.updated_at.isoformat(),
                          'last_message_preview': _preview(c._last)} for c in chats])


class ChatDetailView(TrixyBase):
    def _chat(self, request, pk):
        return TrixyChat.objects.filter(user=request.user, pk=pk).first()

    def get(self, request, pk):
        chat = self._chat(request, pk)
        if not chat:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response({'id': chat.id, 'title': chat.title,
                         'messages': [message_json(m) for m in chat.messages.all()]})

    def delete(self, request, pk):
        chat = self._chat(request, pk)
        if not chat:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        chat.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class SendSerializer(serializers.Serializer):
    chat_id = serializers.IntegerField(required=False, allow_null=True)
    content = serializers.CharField(min_length=1, max_length=2000, trim_whitespace=True)


class SendMessageView(TrixyBase):
    def post(self, request):
        ser = SendSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        content = ser.validated_data['content']
        chat_id = ser.validated_data.get('chat_id')

        if not settings.OPENROUTER_API_KEY:
            return Response({'detail': 'Trixy is not configured'},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)

        if chat_id is None:
            chat = TrixyChat.objects.create(user=request.user, title=_title(content))
            history = []
        else:
            chat = TrixyChat.objects.filter(user=request.user, pk=chat_id).first()
            if not chat:
                return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
            prior = list(chat.messages.filter(status='completed').order_by('-created_at', '-id')[:HISTORY_TURNS])
            history = [{'role': m.role, 'content': m.content} for m in reversed(prior)]

        user_msg = TrixyMessage.objects.create(chat=chat, role='user', content=content)
        try:
            out = agent.run_agent(request.user, history, content)
            ai_msg = TrixyMessage.objects.create(
                chat=chat, role='assistant', content=out['content'],
                tool_steps=out['tool_steps'], cards=out['cards'], status='completed')
        except Exception as e:  # provider/tool errors are logged, never leaked to the client
            logger.error('trixy answer failed: %s: %s', type(e).__name__, str(e)[:300])
            ai_msg = TrixyMessage.objects.create(
                chat=chat, role='assistant', content=agent.FAILED_TEXT, status='failed')
        chat.save(update_fields=['updated_at'])
        return Response({'chat': {'id': chat.id, 'title': chat.title},
                         'user_message': message_json(user_msg),
                         'assistant_message': message_json(ai_msg)})
