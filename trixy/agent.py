"""Trixy agent loop: OpenRouter chat completions with tool calling over read-only tools."""
import json
import logging
import time

import requests
from django.conf import settings
from django.utils import timezone

from . import tools as tool_registry

logger = logging.getLogger('trixy')

OPENROUTER_URL = 'https://openrouter.ai/api/v1/chat/completions'
MAX_ROUNDS = 6
REQUEST_TIMEOUT = 25
TOTAL_BUDGET = 50
MAX_CARDS = 2
MAX_TOOL_JSON = 6000   # chars of tool output handed back to the model

FAILED_TEXT = "Sorry, I couldn't answer that right now. Please try again."


class LLMError(Exception):
    pass


class NotConfigured(Exception):
    pass


def system_prompt():
    today = timezone.localdate()
    return (
        "You are Trixy, a friendly, concise personal-finance assistant inside the Traxen app for users in India.\n"
        f"Today is {today.isoformat()} ({today:%A}), timezone Asia/Kolkata (IST). Resolve 'last week', "
        "'this month', 'last month' etc. in IST using this date (weeks run Monday to Sunday).\n"
        "Rules:\n"
        "- ALWAYS use the tools to get any number. Never guess or invent amounts, dates or merchants.\n"
        "- Show amounts in rupees with Indian digit grouping, e.g. ₹1,23,456.00 -> write ₹1,23,456.\n"
        "- Be brief. Use short markdown (bold, bullet lists). Interactive cards with the raw numbers are "
        "attached automatically, so do not repeat every row; give the insight.\n"
        "- Call get_categories first if you need a valid category name.\n"
        "- For budget planning, propose a sensible plan in text based on the user's past spending "
        "(fetch it with tools). You cannot create budgets yet; tell them they can create it in Budgets.\n"
        "- You are read-only. If asked to add, edit or delete data, explain that you can't do that yet.\n"
        "- Only discuss the user's finances; politely decline unrelated requests."
    )


def _call(messages, use_tools, timeout):
    payload = {'model': settings.TRIXY_MODEL, 'messages': messages}
    if use_tools:
        payload['tools'] = tool_registry.openai_tool_defs()
        payload['tool_choice'] = 'auto'
    try:
        resp = requests.post(
            OPENROUTER_URL, json=payload, timeout=timeout,
            headers={'Authorization': f'Bearer {settings.OPENROUTER_API_KEY}',
                     'Content-Type': 'application/json',
                     'HTTP-Referer': 'https://mytraxen.com', 'X-Title': 'Traxen'})
    except requests.RequestException as e:
        raise LLMError(f'request failed: {type(e).__name__}')
    if resp.status_code != 200:
        raise LLMError(f'status {resp.status_code}: {resp.text[:300]}')
    try:
        msg = resp.json()['choices'][0]['message']
    except (ValueError, KeyError, IndexError, TypeError):
        raise LLMError('malformed response')
    return msg


def _call_with_fallback(messages, use_tools, timeout):
    try:
        return _call(messages, use_tools, timeout)
    except LLMError as e:
        if use_tools and str(e).startswith(('status 400', 'status 404')):
            logger.warning('trixy: model rejected tools, retrying without (%s)', str(e)[:200])
            return _call(messages, False, timeout)
        raise


def run_agent(user, history, user_text):
    """
    history: list of {'role','content'} (plain user/assistant turns, oldest first).
    Returns {'content', 'tool_steps', 'cards'}. Raises NotConfigured / LLMError.
    """
    if not settings.OPENROUTER_API_KEY:
        raise NotConfigured()

    messages = [{'role': 'system', 'content': system_prompt()}, *history,
                {'role': 'user', 'content': user_text}]
    steps, card_calls = [], []
    started = time.monotonic()
    final = None

    for _ in range(MAX_ROUNDS):
        remaining = TOTAL_BUDGET - (time.monotonic() - started)
        if remaining < 5:
            break
        msg = _call_with_fallback(messages, True, min(REQUEST_TIMEOUT, remaining))
        calls = msg.get('tool_calls') or []
        if not calls:
            final = (msg.get('content') or '').strip()
            break
        messages.append({'role': 'assistant', 'content': msg.get('content') or '',
                         'tool_calls': calls})
        for c in calls:
            fn = c.get('function') or {}
            name = fn.get('name', '')
            try:
                args = json.loads(fn.get('arguments') or '{}')
            except ValueError:
                args = None
            t0 = time.monotonic()
            result = tool_registry.execute_tool(user, name, args)
            ms = int((time.monotonic() - t0) * 1000)
            tool = tool_registry.TOOLS.get(name)
            label = name
            if tool:
                try:
                    label = tool.label_fn(args or {}, result)
                except Exception:
                    label = name
            steps.append({'name': name, 'label': label, 'ok': bool(result.get('ok')), 'duration_ms': ms})
            if result.get('ok') and tool and tool.card_fn:
                try:
                    card = tool.card_fn(args, result)
                except Exception:
                    logger.exception('card build failed for %s', name)
                    card = None
                if card:
                    card_calls.append(card)
            payload = json.dumps(result, default=str)
            if len(payload) > MAX_TOOL_JSON:
                payload = json.dumps({'ok': False, 'error': 'Result too large; narrow the query'})
            messages.append({'role': 'tool', 'tool_call_id': c.get('id', ''), 'content': payload})

    if not final:
        # Rounds/time exhausted (or empty reply): ask for a final answer without tools.
        messages.append({'role': 'user', 'content': 'Answer now using only the information gathered so far.'})
        remaining = max(5, TOTAL_BUDGET - (time.monotonic() - started))
        msg = _call(messages, False, min(REQUEST_TIMEOUT, remaining))
        final = (msg.get('content') or '').strip()
    if not final:
        raise LLMError('empty answer')

    # Most recent card per type, at most MAX_CARDS (the latest ones).
    latest = {}
    for i, card in enumerate(card_calls):
        latest[card['type']] = (i, card)
    picked = sorted(latest.values(), key=lambda p: p[0])[-MAX_CARDS:]
    return {'content': final, 'tool_steps': steps, 'cards': [c for _, c in picked]}
