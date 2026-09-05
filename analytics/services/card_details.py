"""
The extra data the four card DETAIL screens need, on top of the summary the v2 cards
engine already returns.

Only two things were genuinely missing: a balance-over-time series for the Money Forecast
chart, and the needs/wants/savings split for Budget Performance. Everything else (health
components, budget totals, the safe-to-spend comfort zone) already exists and is reused
rather than recomputed, so a detail screen can never disagree with its own card.
"""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import TruncDate

from account.models import Account
from transaction.models import Transaction

CENTS = Decimal('0.01')
ZERO = Decimal('0.00')


def _current_balance(user) -> Decimal:
    """Same basis the forecast engine uses, so the chart starts where the forecast does."""
    total = Account.objects.filter(user=user).aggregate(t=Sum('current_balance'))['t']
    return Decimal(str(total or 0))


def _daily_net(user, start_date, end_date):
    """{date: net movement} — income positive, expense negative."""
    rows = (Transaction.objects
            # Transfers are excluded: the balance line must not step for money that only
            # moved between the user's own accounts.
            .filter(user=user, is_transfer=False,
                    date__date__gte=start_date, date__date__lte=end_date)
            .annotate(d=TruncDate('date'))
            .values('d', 'transaction_type')
            .annotate(t=Sum('amount')))
    net = {}
    for r in rows:
        if not r['d']:
            continue
        amount = Decimal(str(r['t'] or 0))
        signed = amount if r['transaction_type'] == 'income' else -amount
        net[r['d']] = net.get(r['d'], ZERO) + signed
    return net


def forecast_series(user, today, horizon_days, projected_balance, history_days=30):
    """
    Balance over time: what actually happened, then where it is heading.

    History is reconstructed BACKWARDS from today's real balance by undoing each day's
    movements, so the line meets the present at the true figure rather than at an
    accumulated estimate. The projection is a straight walk to the forecast engine's own
    endpoint — the chart never invents a different destination from the number beside it.
    """
    current = _current_balance(user)
    start = today - timedelta(days=history_days)
    net = _daily_net(user, start, today)

    # Walk back from today so the join between actual and projected is exact.
    points = []
    running = current
    for offset in range(history_days + 1):
        day = today - timedelta(days=offset)
        points.append({'date': day.isoformat(),
                       'balance': str(running.quantize(CENTS)),
                       'projected': False})
        running -= net.get(day, ZERO)
    points.reverse()

    if horizon_days and projected_balance is not None:
        target = Decimal(str(projected_balance))
        step = (target - current) / Decimal(horizon_days)
        for day_index in range(1, horizon_days + 1):
            day = today + timedelta(days=day_index)
            points.append({
                'date': day.isoformat(),
                'balance': str((current + step * day_index).quantize(CENTS)),
                'projected': True,
            })

    return points


def budget_split(user, start_date, end_date):
    """
    Needs / Wants / Savings for the period.

    Needs and Wants come from the flag the user sets on a transaction. "Savings" is what
    was actually put aside — income minus expense — and is reported as zero rather than a
    negative, because a shortfall is already stated by the other two figures.
    """
    expenses = (Transaction.objects
                .filter(user=user, transaction_type='expense', is_transfer=False,
                        date__date__gte=start_date, date__date__lte=end_date)
                .values('need_or_want')
                .annotate(t=Sum('amount')))
    by_flag = {r['need_or_want']: Decimal(str(r['t'] or 0)) for r in expenses}
    needs = by_flag.get('need', ZERO)
    wants = by_flag.get('want', ZERO)

    income = Transaction.objects.filter(
        user=user, transaction_type='income', is_refund=False, is_transfer=False,
        date__date__gte=start_date, date__date__lte=end_date,
    ).aggregate(t=Sum('amount'))['t'] or ZERO
    income = Decimal(str(income))
    saved = income - (needs + wants)
    savings = saved if saved > 0 else ZERO

    total = needs + wants + savings
    def pct(v):
        return round(float(v / total * 100), 1) if total > 0 else 0.0

    return {
        'needs': str(needs.quantize(CENTS)),
        'wants': str(wants.quantize(CENTS)),
        'savings': str(savings.quantize(CENTS)),
        'needsPct': pct(needs),
        'wantsPct': pct(wants),
        'savingsPct': pct(savings),
        'total': str(total.quantize(CENTS)),
        'hasData': total > 0,
    }
