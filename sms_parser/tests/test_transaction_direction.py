"""
Direction (income vs expense) must come from the verb, not from pattern order.

`PATTERNS['debit']` is scanned before `PATTERNS['credit']` and the first match wins, so a
debit pattern loose enough to match a *credit* sentence silently inverts the sign. These
are real message bodies taken from production.
"""
from django.test import TestCase

from sms_parser.parser import TransactionParser as P


class CreditCardPaymentReceivedTest(TestCase):
    """A bill payment landing ON the card is money arriving, not spending.

    The card's own purchases were already booked as expenses when they happened. Booking
    the bill payment as an expense too counts the same rupees twice, and it hides the
    matching bank debit from the transfer heuristic, which pairs an expense with an
    equal-amount income across two of the user's accounts.
    """

    def assertIncome(self, message, amount):
        parsed = P.parse_sms('AX-AXISBK-S', message)
        self.assertIsNotNone(parsed, f'should parse: {message[:70]!r}')
        self.assertEqual(parsed['type'], 'income',
                         f'received payment must be income: {message[:70]!r}')
        self.assertEqual(str(parsed['amount']), amount)
        # Credit on the card so the outstanding clears, but flagged so no total counts it.
        self.assertTrue(parsed['is_transfer'],
                        f'card bill payment must be a transfer: {message[:70]!r}')

    def test_payment_received_towards_credit_card(self):
        self.assertIncome(
            'Payment of INR 3179.67 has been received towards your Axis Bank Credit '
            'Card XX2449 on 04-09-26 - Axis Bank', '3179.67')

    def test_payment_received_single_decimal(self):
        self.assertIncome(
            'Payment of INR 549.4 has been received towards your Axis Bank Credit '
            'Card XX3815 on 11-07-26 - Axis Bank', '549.4')

    def test_large_payment_received(self):
        self.assertIncome(
            'Payment of INR 96347.99 has been received towards your Axis Bank Credit '
            'Card XX1015 on 31-08-26 - Axis Bank', '96347.99')


class OutgoingPaymentsStayExpenseTest(TestCase):
    """The same "payment of Rs.X" wording, but money genuinely going out."""

    def assertExpense(self, message, amount, sender='AD-CASHFR-S'):
        parsed = P.parse_sms(sender, message)
        self.assertIsNotNone(parsed, f'should parse: {message[:70]!r}')
        self.assertEqual(parsed['type'], 'expense',
                         f'outgoing payment must be expense: {message[:70]!r}')
        self.assertEqual(str(parsed['amount']), amount)
        self.assertFalse(parsed['is_transfer'],
                         f'real spending must not be a transfer: {message[:70]!r}')

    def test_payment_for_order_at_merchant(self):
        self.assertExpense(
            'Your payment of INR 4697.00 for order #877150_818_1788363743230 at MUTHOOT '
            'FINANCE LIMITED is successful. Transaction Ref: 6406686341\n'
            '-Powered by Cashfree', '4697.00')

    def test_payment_using_wallet_balance(self):
        self.assertExpense(
            'Payment of Rs 244.00 using Apay balance is successful at A.in. Updated '
            'balance is Rs 160.02. If not u? call 18001200163 - SMS via Pine Labs',
            '244.00')

    def test_thank_you_for_the_payment(self):
        self.assertExpense(
            'Dear Gagan Patel , Thank you for the payment of 5700.00. Get well soon '
            '- The Biopsy', '5700.00')

    def test_debit_wording_is_untouched(self):
        self.assertExpense(
            'Sent Rs.549.40\nFrom HDFC Bank A/C *5873\nTo AXIS BANK LIMITED\n'
            'On 11/07/26\nRef 126134245822', '549.40', sender='AD-HDFCBK-S')


class TransferExcludedFromTotalsTest(TestCase):
    """A transfer is recorded and moves the balance, but never reaches a total.

    This is the whole point of the flag: the card's purchases were already counted as
    spending, so the bill payment that settles them must not be counted again.
    """

    def setUp(self):
        from django.contrib.auth.models import User
        from decimal import Decimal
        from django.utils import timezone
        from account.models import Account, AccountType
        from transaction.models import Category, Transaction

        self.user = User.objects.create_user('transferuser', password='x')
        acct_type, _ = AccountType.objects.get_or_create(name='Credit Card')
        self.account = Account.objects.create(
            user=self.user, name='Axis *2449', type=acct_type,
            current_balance=Decimal('0.00'))
        self.category = Category.objects.create(name='General Expense', is_expense=True)
        now = timezone.now()

        # A real purchase on the card, and the bill payment that settles it.
        self.purchase = Transaction.objects.create(
            user=self.user, account=self.account, category=self.category,
            transaction_type='expense', amount=Decimal('3179.67'), date=now)
        self.settlement = Transaction.objects.create(
            user=self.user, account=self.account, category=self.category,
            transaction_type='income', amount=Decimal('3179.67'), date=now,
            is_transfer=True)

    def test_transfer_is_excluded_from_both_totals(self):
        from datetime import timedelta
        from decimal import Decimal
        from django.utils import timezone
        from analytics.services.transfers import AnalyticsScope

        now = timezone.now()
        scope = AnalyticsScope(self.user, now - timedelta(days=1), now + timedelta(days=1))
        self.assertEqual(scope.expense_total(), Decimal('3179.67'),
                         'the purchase is counted exactly once')
        self.assertEqual(scope.income_total(), Decimal('0.00'),
                         'the bill payment is not income')

    def test_transfer_row_still_exists(self):
        from transaction.models import Transaction
        self.assertTrue(
            Transaction.objects.filter(pk=self.settlement.pk).exists(),
            'the transfer is excluded from totals, not from the ledger')
