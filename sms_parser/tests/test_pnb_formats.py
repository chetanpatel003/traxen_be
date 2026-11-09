"""
Punjab National Bank (sender *-PNBSMS-S) formats. Real message bodies from production.

The UPI-credit form ("credited for INR X ... by NAME thru UPI") had no matching credit
pattern, so every incoming UPI payment to a PNB account failed with "Could not parse
transaction details" and the income never reached the ledger.
"""
from django.test import TestCase

from sms_parser.parser import TransactionParser as P

SENDER = 'JX-PNBSMS-S'


class PNBUpiCreditTest(TestCase):

    def assertCredit(self, message, amount, payer, balance):
        parsed = P.parse_sms(SENDER, message)
        self.assertIsNotNone(parsed, f'should parse: {message[:70]!r}')
        self.assertEqual(parsed['type'], 'income')
        self.assertEqual(str(parsed['amount']), amount)
        self.assertEqual(parsed['merchant'], payer)
        self.assertEqual(parsed['account_hint'], '1596')
        self.assertEqual(str(parsed['balance']), balance)
        self.assertFalse(parsed['is_transfer'])

    def test_credited_for_inr_by_name_thru_upi(self):
        self.assertCredit(
            'A/c X1596 credited for INR 3050.00 on 05-11-26 16:49:12 by RAJENDRA SINGH '
            'thru UPI.AvlBal INR 32196.32(UPI:830206988970).-PNB',
            '3050.00', 'Rajendra Singh', '32196.32')

    def test_credited_for_inr_mixed_case_name(self):
        self.assertCredit(
            'A/c X1596 credited for INR 1000.00 on 31-10-26 11:01:55 by Subhash Garbe '
            'thru UPI.AvlBal INR 52257.32(UPI:559523164797).-PNB',
            '1000.00', 'Subhash Garbe', '52257.32')

    def test_credited_for_inr_double_space_name(self):
        self.assertCredit(
            'A/c X1596 credited for INR 1525.00 on 01-11-26 12:16:18 by Rakesh  Nikum '
            'thru UPI.AvlBal INR 62882.32(UPI:650354333389).-PNB',
            '1525.00', 'Rakesh Nikum', '62882.32')

    def test_upi_reference_extracted(self):
        parsed = P.parse_sms(
            SENDER,
            'A/c X1596 credited for INR 10000.00 on 11-06-26 09:15:16 by RAHUL thru '
            'UPI.AvlBal INR 30669.98(UPI:775620800463).-PNB')
        self.assertEqual(parsed['reference_no'], '775620800463')


class PNBOtherFormatsTest(TestCase):

    def test_credited_with_rs_aval_bal(self):
        parsed = P.parse_sms(
            SENDER,
            'Ac XX1596 Credited with Rs.6390.00,09-11-2026 18:38:39 . Aval Bal Rs '
            '29542.82 CR Helpline 18001802222.-PNB')
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed['type'], 'income')
        self.assertEqual(str(parsed['amount']), '6390.00')
        self.assertEqual(parsed['account_hint'], '1596')
        self.assertEqual(str(parsed['balance']), '29542.82')

    def test_upi_debit_unchanged(self):
        parsed = P.parse_sms(
            SENDER,
            'A/c X1596 debited INR 1200.00 Dt 07-11-26 14:14:29 to NAGENDRA PURI G thru '
            'UPI:430123456789.Bal INR 28346.32 Not you? Fwd this SMS to 9264092640 to '
            'block UPI-PNB')
        self.assertEqual(parsed['type'], 'expense')
        self.assertEqual(str(parsed['amount']), '1200.00')
        self.assertEqual(parsed['account_hint'], '1596')

    def test_upi_reversal_still_income(self):
        parsed = P.parse_sms(
            'VA-PNBSMS-S',
            'Ac XX1596 credited Rs. 500.00 on 08-09-26 17:46:29 for reversal of UPI txn. '
            'Bal: Rs. 7579.17 (Ref ID: 625126390157)-PNB')
        self.assertEqual(parsed['type'], 'income')
        self.assertEqual(str(parsed['amount']), '500.00')

    def test_autopay_reminder_rejected(self):
        self.assertIsNone(P.parse_sms(
            SENDER,
            'A/c XX1596 will be debited for Rs.4697.00 on 05-11-26 for UPI Autopay on '
            'Finsall STPL NB,UMN:205a05f144104cd5a75ae5c7e758d8fd@ybl.Maintain balance-PNB'))
