"""
Non-transaction bank SMS must never become transactions.

A credit-card bill reminder carries the FULL outstanding amount, so treating one as spend
distorts the balance and the month's totals far more than an ordinary mis-parse. These are
real message bodies taken from production.
"""
from django.test import TestCase

from sms_parser.parser import TransactionParser as P


class RejectsRemindersTest(TestCase):
    """Announcements about money that has not moved."""

    def assertRejected(self, message):
        self.assertTrue(P.is_rejected_pattern(message),
                        f'should be rejected: {message[:70]!r}')
        self.assertFalse(P.is_financial_sms('AD-AXISBK-S', message),
                         f'should not be treated as financial: {message[:70]!r}')

    def test_credit_card_bill_due(self):
        self.assertRejected(
            'Payment of INR 2770.69 for Axis Bank Credit Card no. XX3815 is due on '
            '30-08-26 with minimum amount due of INR 100. Ignore if paid.')

    def test_large_bill_due_is_not_spend(self):
        self.assertRejected(
            'Payment of INR 61334.57 for Axis Bank Credit Card no. XX1015 is due on '
            '04-08-26 with minimum amount due of INR 1307.61. Ignore if paid.')

    def test_upcoming_mandate_is_a_future_debit(self):
        self.assertRejected(
            'For the upcoming mandate set for 23-08-26, your account will be debited '
            'with INR 199.00 towards NETFLIX.')

    def test_emi_reminder(self):
        self.assertRejected(
            'EMI Alert! Rs 13282 EMI for your TWO WHEELER LOANS a/c XXXXX3979 is due on '
            '03/08/2026 & will be debited from a/c XXXXX3979.')

    def test_statement_generated(self):
        self.assertRejected('Your statement for Axis Bank Credit Card no. XX1015 is ready.')

    def test_generic_due_date_language(self):
        for message in [
            'Your bill of Rs.1500 is due on 12-09-26.',
            'Total amount due Rs.4,300. Due date 15-09-26.',
            'Kindly pay Rs.900 to avoid late charges.',
        ]:
            self.assertRejected(message)

    # ---- Offers and statements that are not money moving -------------------

    def test_emi_conversion_offer_is_rejected(self):
        """An invitation to convert an EXISTING purchase into instalments.

        Nothing moves, and the purchase it names was often already captured from its own
        SMS — so booking this as well double-counts the same rupees. Real case from prod:
        it created a phantom Rs.10,313 expense.
        """
        self.assertRejected(
            'Convert transaction of INR 10313 used for digital wallet top-up into FLEXI '
            'EMI on your Axis Bank Credit Card. *T&Cs. Convert Now https://Axbk.in/x')

    def test_loyalty_points_are_not_income(self):
        """Points are not rupees, however the SMS phrases the equivalence."""
        self.assertRejected(
            'Rakhi Special @Vishal Mega Mart 400 Bonus Points = Rs200 credited to your '
            'Loyalty account Valid only Today! Redeemable on minimum shopping Rs2000 T&C')

    def test_nps_unit_allotment_is_not_income(self):
        """A unit-allotment statement, not a cash movement in the user's account."""
        self.assertRejected(
            'PRAN XX2548: Units for Arrear contribution of Rs.9356.00 credited with '
            'NAV of 17/08/26 -Protean')



class KeepsRealTransactionsTest(TestCase):
    """The reminder patterns must not swallow actual debits and credits.

    Production bodies: 298 real transaction SMS still parse after these patterns were
    added, and these are the shapes they take.
    """

    def assertAccepted(self, sender, message):
        self.assertFalse(P.is_rejected_pattern(message),
                         f'should NOT be rejected: {message[:70]!r}')
        self.assertTrue(P.is_financial_sms(sender, message),
                        f'should be financial: {message[:70]!r}')

    def test_upi_debit(self):
        self.assertAccepted('AD-HDFCBK-S',
                            'Sent Rs.2.00\nFrom HDFC Bank A/C *6944\nTo CHETAN PATEL\n'
                            'On 22/08/26\nRef 123456789')

    def test_credit_alert(self):
        self.assertAccepted('VM-HDFCBK-T',
                            'Credit Alert!\nRs.2.00 credited to HDFC Bank A/c XX5873 on '
                            '22-08-26 from VPA chetan@upi')

    def test_card_spend(self):
        self.assertAccepted('AX-AXISBK-S',
                            'Spent INR 119\nAxis Bank Card no. XX1015\n30-03-26 21:28:00 IST\n'
                            'BLINK COMME\nAvl Limit: INR 65388.88')

    def test_atm_withdrawal(self):
        self.assertAccepted('AD-HDFCBK-S',
                            'Rs.5000 withdrawn from HDFC Bank A/c XX5873 on 12-08-26 at ATM.')

    def test_a_debit_that_merely_mentions_a_due_balance_still_parses(self):
        """"debited" in the past tense is a real event even beside outstanding wording."""
        message = ('Rs.500.00 debited from A/c XX5873 on 12-08-26 to VPA merchant@upi. '
                   'Avl Bal Rs.1200.00')
        self.assertAccepted('AD-HDFCBK-S', message)

    # ---- Guards against the new offer patterns over-reaching ---------------

    def test_an_emi_that_actually_debited_still_parses(self):
        """A real EMI debit must survive the 'convert ... into EMI' offer patterns."""
        self.assertAccepted(
            'AD-HDFCBK-S',
            'Rs.4500.00 debited from HDFC Bank A/c XX5873 on 05-09-26 towards EMI for '
            'Loan 12345. Avl Bal Rs.20000.00')

    def test_a_genuine_credit_mentioning_rewards_elsewhere_still_parses(self):
        """'reward' near a real credit is not enough on its own — the pattern needs
        the word 'points'."""
        self.assertAccepted(
            'VM-HDFCBK-T',
            'Rs.750.00 credited to HDFC Bank A/c XX5873 on 22-08-26 from VPA rewards@upi')
