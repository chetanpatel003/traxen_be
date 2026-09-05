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
