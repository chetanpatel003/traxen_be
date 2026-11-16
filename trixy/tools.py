"""
Trixy's read-only tools.

Every handler takes ``(user, args)`` where ``user`` is ``request.user`` — the LLM can never
choose whose data is read. Each returns ``{"ok": True, ...}`` or ``{"ok": False, "error": ...}``.

Registry: ``TOOLS[name] = Tool(schema, handler, label_fn, card_fn)``. Adding a future tool
(including a write tool with approval) is one more ``Tool`` entry.

Money is Decimal end to end and serialised as strings like "14280.00".
"""
from collections import namedtuple
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

ZERO = Decimal('0.00')
CENTS = Decimal('0.01')
MAX_RANGE_DAYS = 366
MAX_LIMIT = 25

Tool = namedtuple('Tool', 'schema handler label_fn card_fn')


class ToolError(Exception):
    pass


# ----------------------------------------------------------------- helpers

def money(v):
    return str(Decimal(str(v or 0)).quantize(CENTS))


def _parse_date(value, field):
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        raise ToolError(f'{field} must be an ISO date (YYYY-MM-DD)')


def _parse_range(args, sk='start_date', ek='end_date', required=True):
    if not args.get(sk) and not args.get(ek) and not required:
        return None, None
    start = _parse_date(args.get(sk), sk)
    end = _parse_date(args.get(ek) or args.get(sk), ek)
    if end < start:
        raise ToolError(f'{ek} is before {sk}')
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise ToolError(f'Date range too long (max {MAX_RANGE_DAYS} days)')
    return start, end


def _bounds(start, end):
    tz = timezone.get_current_timezone()
    return (timezone.make_aware(datetime.combine(start, time.min), tz),
            timezone.make_aware(datetime.combine(end, time.max), tz))


def _dec(value, field):
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ToolError(f'{field} must be a number')
    if not d.is_finite():
        raise ToolError(f'{field} must be a number')
    return d


def fmt_range(start, end):
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    if s == e:
        return f'{s.day} {s:%b}'
    if (s.month, s.year) == (e.month, e.year):
        return f'{s.day} – {e.day} {e:%b}'
    return f'{s.day} {s:%b} – {e.day} {e:%b}'


def _merchant_name(t):
    if t.merchant_id and t.merchant:
        return t.merchant.display_name or t.merchant.name
    return (t.merchant_raw or t.description or 'Unknown')[:60]


def _period_totals(user, start, end):
    """Spend/income/by-category for a window, using the same scope as the analytics app
    (transfers + refunds + investments handled identically) and the user's SHARE of splits."""
    from analytics.services.transfers import AnalyticsScope
    s_dt, e_dt = _bounds(start, end)
    scope = AnalyticsScope(user, s_dt, e_dt)
    share = Coalesce('user_share_amount', 'amount')
    exp = scope.expense_qs
    gross = exp.aggregate(t=Sum(share))['t'] or ZERO
    refunds = scope.refund_qs.aggregate(t=Sum('amount'))['t'] or ZERO
    spent = max(ZERO, gross - refunds)
    income = scope.income_qs.aggregate(t=Sum('amount'))['t'] or ZERO
    cats = {}
    for r in exp.values('category__name').annotate(t=Sum(share)):
        cats[r['category__name'] or 'Uncategorised'] = (cats.get(r['category__name'] or 'Uncategorised', ZERO)
                                                        + (r['t'] or ZERO))
    return scope, spent, income, cats


# ----------------------------------------------------------------- handlers

def get_spending_summary(user, args):
    start, end = _parse_range(args)
    scope, spent, income, cats = _period_totals(user, start, end)
    share = Coalesce('user_share_amount', 'amount')
    count = scope.base.count()
    ranked = sorted(cats.items(), key=lambda kv: kv[1], reverse=True)
    categories = [{'name': n, 'amount': money(a),
                   'share': round(float(a / spent), 2) if spent > 0 else 0.0}
                  for n, a in ranked[:5]]
    merchants = {}
    for t in scope.expense_qs.select_related('merchant'):
        k = _merchant_name(t)
        merchants[k] = merchants.get(k, ZERO) + (t.user_share_amount if t.user_share_amount is not None else t.amount)
    top_merchants = [{'merchant': n, 'amount': money(a)}
                     for n, a in sorted(merchants.items(), key=lambda kv: kv[1], reverse=True)[:5]]
    return {
        'ok': True,
        'start_date': start.isoformat(), 'end_date': end.isoformat(),
        'total_spent': money(spent), 'total_income': money(income),
        'transaction_count': count,
        'categories': categories, 'top_merchants': top_merchants,
    }


def search_transactions(user, args):
    from transaction.models import Transaction
    from analytics.services.transfers import TRANSFER_CATEGORY_NAMES
    qs = (Transaction.objects.filter(user=user, is_transfer=False)
          .exclude(category__name__in=TRANSFER_CATEGORY_NAMES)
          .select_related('merchant', 'category'))
    start, end = _parse_range(args, required=False)
    if start:
        s_dt, e_dt = _bounds(start, end)
        qs = qs.filter(date__gte=s_dt, date__lte=e_dt)
    merchant = (args.get('merchant') or '').strip()
    if merchant:
        qs = qs.filter(Q(merchant__name__icontains=merchant) | Q(merchant__display_name__icontains=merchant)
                       | Q(merchant_raw__icontains=merchant) | Q(description__icontains=merchant))
    category = (args.get('category') or '').strip()
    if category:
        qs = qs.filter(category__name__icontains=category)
    if args.get('min_amount') not in (None, ''):
        qs = qs.filter(amount__gte=_dec(args['min_amount'], 'min_amount'))
    if args.get('max_amount') not in (None, ''):
        qs = qs.filter(amount__lte=_dec(args['max_amount'], 'max_amount'))
    ttype = args.get('type')
    if ttype:
        if ttype not in ('debit', 'credit'):
            raise ToolError("type must be 'debit' or 'credit'")
        qs = qs.filter(transaction_type='expense' if ttype == 'debit' else 'income')
    try:
        limit = int(args.get('limit') or 10)
    except (TypeError, ValueError):
        raise ToolError('limit must be an integer')
    limit = max(1, min(limit, MAX_LIMIT))
    total = qs.count()
    sum_amount = qs.aggregate(t=Sum('amount'))['t'] or ZERO
    items = [{
        'id': t.id, 'date': timezone.localtime(t.date).date().isoformat(),
        'merchant': _merchant_name(t),
        'category': t.category.name if t.category else 'Uncategorised',
        'amount': money(t.amount),
        'type': 'debit' if t.transaction_type == 'expense' else 'credit',
    } for t in qs.order_by('-date', '-id')[:limit]]
    return {'ok': True, 'total_count': total, 'total_amount': money(sum_amount), 'items': items}


def compare_periods(user, args):
    a_s, a_e = _parse_range(args, 'a_start', 'a_end')
    b_s, b_e = _parse_range(args, 'b_start', 'b_end')
    _, a_spent, a_inc, a_cats = _period_totals(user, a_s, a_e)
    _, b_spent, b_inc, b_cats = _period_totals(user, b_s, b_e)
    deltas = []
    for name in set(a_cats) | set(b_cats):
        a, b = a_cats.get(name, ZERO), b_cats.get(name, ZERO)
        deltas.append({'category': name, 'a': money(a), 'b': money(b), 'delta_b_minus_a': money(b - a)})
    deltas.sort(key=lambda d: abs(Decimal(d['delta_b_minus_a'])), reverse=True)
    return {
        'ok': True,
        'a': {'start_date': a_s.isoformat(), 'end_date': a_e.isoformat(),
              'total_spent': money(a_spent), 'total_income': money(a_inc)},
        'b': {'start_date': b_s.isoformat(), 'end_date': b_e.isoformat(),
              'total_spent': money(b_spent), 'total_income': money(b_inc)},
        'spent_delta_b_minus_a': money(b_spent - a_spent),
        'category_deltas': deltas[:8],
    }


def get_budgets(user, args):
    from transaction.models import Budget
    from transaction.budget_utils import compute_progress
    today = timezone.localdate()
    items = []
    for b in Budget.objects.filter(user=user, is_active=True).order_by('-start_date')[:10]:
        p = compute_progress(b)
        if p['is_completed'] and (today - date.fromisoformat(p['end_date'])).days > 31:
            continue
        items.append({
            'name': b.name or b.get_period_display(), 'period': b.period,
            'limit': money(p['total_planned']), 'spent': money(p['total_spent']),
            'remaining': money(p['remaining']), 'status': p['status_label'],
            'start_date': p['start_date'], 'end_date': p['end_date'],
        })
    return {'ok': True, 'items': items}


def get_accounts(user, args):
    from account.money_sources import list_money_sources, BANK_ACCOUNT, CREDIT_CARD, CASH
    items = []
    for s in list_money_sources(user):
        t = s['source_type']
        if t not in (BANK_ACCOUNT, CREDIT_CARD, CASH):
            continue  # Splitwise's stored balance is intentionally meaningless
        if t == CASH and Decimal(s['balance']) == 0:
            continue
        name = s['display_name'] + (f" {s['masked_identifier']}" if s.get('masked_identifier') else '')
        item = {'name': name, 'kind': {BANK_ACCOUNT: 'bank', CREDIT_CARD: 'card', CASH: 'cash'}[t],
                'balance': s['balance']}
        if t == CREDIT_CARD:
            item['outstanding'] = s['outstanding']
        items.append(item)
    return {'ok': True, 'items': items}


def get_categories(user, args):
    from transaction.models import Category
    names = (Category.objects.filter(Q(user=user) | Q(user__isnull=True))
             .order_by('name').values_list('name', 'is_expense'))
    seen, out = set(), []
    for n, is_exp in names:
        if n.lower() in seen:
            continue
        seen.add(n.lower())
        out.append({'name': n, 'kind': 'expense' if is_exp else 'income'})
    return {'ok': True, 'categories': out}


# ----------------------------------------------------------------- labels

def _lbl_summary(a, r):
    try:
        return f"Read spending summary · {fmt_range(a['start_date'], a['end_date'])}"
    except Exception:
        return 'Read spending summary'


def _lbl_search(a, r):
    return f"Searched transactions{' · ' + a['merchant'] if a.get('merchant') else ''}"


def _lbl_compare(a, r):
    return 'Compared two periods'


# ----------------------------------------------------------------- cards (deterministic)

def _card_summary(a, r):
    return {'type': 'spending_summary', 'title': fmt_range(r['start_date'], r['end_date']),
            'data': {k: r[k] for k in ('start_date', 'end_date', 'total_spent', 'total_income',
                                        'transaction_count', 'categories')}}


def _card_transactions(a, r):
    if not r['items']:
        return None
    return {'type': 'transactions', 'title': 'Transactions',
            'data': {'items': [{k: i[k] for k in ('id', 'date', 'merchant', 'category', 'amount', 'type')}
                               for i in r['items'][:8]],
                     'total_count': r['total_count']}}


def _card_budgets(a, r):
    if not r['items']:
        return None
    return {'type': 'budgets', 'title': 'Budgets',
            'data': {'items': [{k: i[k] for k in ('name', 'period', 'limit', 'spent', 'remaining')}
                               for i in r['items']]}}


def _card_accounts(a, r):
    if not r['items']:
        return None
    return {'type': 'accounts', 'title': 'Accounts',
            'data': {'items': [{k: i[k] for k in ('name', 'kind', 'balance')} for i in r['items']]}}


def _obj(props, required=()):
    return {'type': 'object', 'properties': props, 'required': list(required)}


_D = {'type': 'string', 'description': 'ISO date YYYY-MM-DD'}

TOOLS = {
    'get_spending_summary': Tool(
        {'description': 'Totals spent and earned, transaction count, top categories and merchants for a '
                        'date range (max 366 days). Transfers are excluded.',
         'parameters': _obj({'start_date': _D, 'end_date': _D}, ['start_date', 'end_date'])},
        get_spending_summary, _lbl_summary, _card_summary),
    'search_transactions': Tool(
        {'description': 'Find individual transactions by date range, merchant text, category, amount or '
                        'type. Newest first. Returns at most 25.',
         'parameters': _obj({
             'start_date': _D, 'end_date': _D,
             'merchant': {'type': 'string'}, 'category': {'type': 'string'},
             'min_amount': {'type': 'number'}, 'max_amount': {'type': 'number'},
             'type': {'type': 'string', 'enum': ['debit', 'credit']},
             'limit': {'type': 'integer', 'description': 'default 10, max 25'}})},
        search_transactions, _lbl_search, _card_transactions),
    'compare_periods': Tool(
        {'description': 'Compare spending and income between period A and period B, with per-category '
                        'changes (B minus A).',
         'parameters': _obj({'a_start': _D, 'a_end': _D, 'b_start': _D, 'b_end': _D},
                            ['a_start', 'a_end', 'b_start', 'b_end'])},
        compare_periods, _lbl_compare, None),
    'get_budgets': Tool(
        {'description': "The user's active budgets with limit, spent and remaining.",
         'parameters': _obj({})},
        get_budgets, lambda a, r: 'Read budgets', _card_budgets),
    'get_accounts': Tool(
        {'description': "The user's bank accounts, credit cards and cash with balances "
                        "(credit card balance is negative when money is owed).",
         'parameters': _obj({})},
        get_accounts, lambda a, r: 'Read account balances', _card_accounts),
    'get_categories': Tool(
        {'description': "The user's valid category names. Call before filtering by category.",
         'parameters': _obj({})},
        get_categories, lambda a, r: 'Read categories', None),
}


def openai_tool_defs():
    return [{'type': 'function', 'function': {'name': n, **t.schema}} for n, t in TOOLS.items()]


def execute_tool(user, name, args):
    """Run one tool safely. Returns the result dict; never raises."""
    tool = TOOLS.get(name)
    if not tool:
        return {'ok': False, 'error': f'Unknown tool {name}'}
    if not isinstance(args, dict):
        return {'ok': False, 'error': 'Arguments must be a JSON object'}
    try:
        return tool.handler(user, args)
    except ToolError as e:
        return {'ok': False, 'error': str(e)}
    except Exception:
        import logging
        logging.getLogger('trixy').exception('tool %s failed', name)
        return {'ok': False, 'error': 'Tool failed'}
