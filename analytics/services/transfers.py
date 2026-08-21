"""Heuristic transfer detection + refund-aware transaction partitioning.

The Transaction model has no ``is_transfer`` field (by design decision), so
internal transfers are inferred: an expense and an income of equal amount, in
different accounts of the same user, within a 24h window. Both sides are then
excluded from spending and income totals (Master Spec §10).

Refunds ARE explicit (``Transaction.is_refund``). A refund reduces expense and
is never counted as income.

Known limitations (documented for callers):
- False positives are possible on two genuinely independent same-amount txns in
  different accounts within 24h.
- Only pairwise matches are made; a 1-to-many split transfer is not detected.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from django.db.models import Sum

from transaction.models import Transaction
from .util import ZERO

TRANSFER_WINDOW = timedelta(hours=24)


def detect_transfer_ids(transactions) -> set:
    """Return the set of Transaction ids that look like internal transfers.

    ``transactions`` may be a queryset or an iterable of dicts carrying at least
    id, account_id, amount, date and transaction_type.
    """
    if hasattr(transactions, 'values'):
        rows = list(transactions.values('id', 'account_id', 'amount', 'date', 'transaction_type'))
    else:
        rows = list(transactions)

    expenses = [r for r in rows if r['transaction_type'] == 'expense']
    incomes_by_amount = defaultdict(list)
    for r in rows:
        if r['transaction_type'] == 'income':
            incomes_by_amount[r['amount']].append(r)

    transfer_ids = set()
    matched_income_ids = set()

    for exp in expenses:
        for inc in incomes_by_amount.get(exp['amount'], []):
            if inc['id'] in matched_income_ids:
                continue
            if inc['account_id'] is None or exp['account_id'] is None:
                continue
            if inc['account_id'] == exp['account_id']:
                continue
            if abs(inc['date'] - exp['date']) <= TRANSFER_WINDOW:
                transfer_ids.add(exp['id'])
                transfer_ids.add(inc['id'])
                matched_income_ids.add(inc['id'])
                break

    return transfer_ids


class AnalyticsScope:
    """Transfer-cleaned, refund-aware transaction sets for a user over a window.

    Construct once per (user, window) and reuse the querysets/totals. Every
    money figure in analytics is built from these sets so transfers are excluded
    consistently and refunds net against expense everywhere.
    """

    def __init__(self, user, start, end):
        self.user = user
        self.start = start
        self.end = end
        base_all = Transaction.objects.filter(user=user, date__gte=start, date__lte=end)
        # Explicit user-marked transfers are authoritative; the heuristic catches the rest
        # (among non-transfer, non-refund rows). Both are excluded from every total.
        # Splitwise-imported rows are never internal transfers — they're booked to the
        # dedicated Splitwise account, so without this they could be paired with an
        # equal-amount income in a real account and wrongly dropped from spending.
        candidates = base_all.filter(
            is_transfer=False, is_refund=False, splitwise_expense_id__isnull=True
        )
        self.transfer_ids = detect_transfer_ids(candidates)
        self.base = base_all.exclude(is_transfer=True).exclude(id__in=self.transfer_ids)

    @property
    def income_qs(self):
        return self.base.filter(transaction_type='income', is_refund=False)

    @property
    def expense_qs(self):
        """Gross expenses (excludes transfers and refund rows)."""
        return self.base.filter(transaction_type='expense', is_refund=False)

    @property
    def refund_qs(self):
        return self.base.filter(is_refund=True)

    def income_total(self):
        return self.income_qs.aggregate(t=Sum('amount'))['t'] or ZERO

    def gross_expense_total(self):
        return self.expense_qs.aggregate(t=Sum('amount'))['t'] or ZERO

    def refund_total(self):
        return self.refund_qs.aggregate(t=Sum('amount'))['t'] or ZERO

    def expense_total(self):
        """Net expense = gross expense - refunds, floored at 0."""
        net = self.gross_expense_total() - self.refund_total()
        return net if net > 0 else ZERO
