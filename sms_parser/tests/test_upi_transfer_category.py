from datetime import datetime, timedelta
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from account.models import Account
from analytics.services.transfers import AnalyticsScope
from sms_parser.hybrid_parser import HybridSMSParser
from sms_parser.management.commands.recategorize_upi_transfers import UPI_SENT_RE
from sms_parser.models import SMSMessage
from transaction.models import Category, MerchantCategoryMap, Merchant, Transaction

HDFC = ("Sent Rs.394.80\nFrom HDFC Bank A/C *5873\nTo Haldiram Sarojini Nagar\nOn 15/11/26\n"
        "Ref 632000000001\nNot You?\nCall 18002586161/SMS BLOCK UPI to 7308080808")


class ParserCategoryTests(TestCase):
    def setUp(self):
        self.p = HybridSMSParser(use_llm=False)

    def test_hdfc_upi_sent_not_transfer(self):
        r = self.p.parse('HDFCBK', HDFC)
        self.assertNotEqual((r.get('category') or '').lower(), 'transfer')

    def test_keyword_word_boundaries(self):
        cat = lambda d, m='': self.p._categorize_transaction({'description': d, 'merchant': m, 'type': 'expense'})
        self.assertEqual(cat('sent via upi'), 'General Expense')
        self.assertEqual(cat('bank transfer to friend'), 'Transfer')
        self.assertEqual(cat('retransferable gossip sipping'), 'General Expense')


class ScopeTests(TestCase):
    def test_transfer_category_counts_but_flag_and_pairs_do_not(self):
        u = User.objects.create_user('s', password='x')
        a1 = Account.objects.create(user=u, name='A1')
        a2 = Account.objects.create(user=u, name='A2')
        tr = Category.objects.create(name='Transfer')
        now = timezone.make_aware(datetime(2026, 11, 10, 12, 0))
        mk = lambda **k: Transaction.objects.create(user=u, date=now, **k)
        mk(account=a1, category=tr, transaction_type='expense', amount=Decimal('100.00'))          # counts
        mk(account=a1, category=tr, transaction_type='expense', amount=Decimal('200.00'), is_transfer=True)  # flag
        mk(account=a1, transaction_type='expense', amount=Decimal('777.00'))                        # pair out
        mk(account=a2, transaction_type='income', amount=Decimal('777.00'))                         # pair in
        s = AnalyticsScope(u, now - timedelta(days=1), now + timedelta(days=1))
        self.assertEqual(s.gross_expense_total(), Decimal('100.00'))


class CommandTests(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('c', password='x')
        self.acct = Account.objects.create(user=self.u, name='HDFC *5873', current_balance=Decimal('1000.00'))
        self.tr = Category.objects.create(name='Transfer')
        self.food = Category.objects.create(name='Food & Dining')
        now = timezone.now()

        def mk(body, merchant, desc=None, **kw):
            sms = SMSMessage.objects.create(user=self.u, sender='HDFCBK', message_body=body, received_at=now)
            return Transaction.objects.create(
                user=self.u, account=self.acct, category=self.tr, transaction_type='expense',
                amount=Decimal('10.00'), date=now, merchant_raw=merchant,
                description=desc or merchant, source_sms=sms, **kw)
        self.target = mk(HDFC, 'Haldiram Sarojini Nagar')
        self.udhar = mk(HDFC, 'Rahul', desc='udhar to Rahul')
        self.flagged = mk(HDFC, 'Own', is_transfer=True)
        self.not_upi = mk('Rs 50 debited via NEFT to someone', 'NEFT Person')
        self.mapped = mk(HDFC, 'Mapped Shop')
        m = Merchant.objects.create(name='Mapped Shop')
        MerchantCategoryMap.objects.create(user=self.u, merchant=m, category=self.tr, is_user_defined=True)

    def run_cmd(self, *a):
        out = StringIO()
        call_command('recategorize_upi_transfers', *a, stdout=out)
        return out.getvalue()

    def test_regex(self):
        self.assertTrue(UPI_SENT_RE.search(HDFC))
        self.assertFalse(UPI_SENT_RE.search('Rs 500 sent to you by Ravi'))

    def test_dry_run_changes_nothing(self):
        out = self.run_cmd()
        self.assertIn('DRY RUN: 1 transactions', out)
        self.target.refresh_from_db()
        self.assertEqual(self.target.category_id, self.tr.id)

    def test_apply_category_only(self):
        out = self.run_cmd('--apply', '--user', str(self.u.id))
        self.assertIn('APPLY: 1 transactions', out)
        self.target.refresh_from_db()
        self.assertNotEqual(self.target.category.name, 'Transfer')
        for t in (self.udhar, self.flagged, self.not_upi, self.mapped):
            t.refresh_from_db()
            self.assertEqual(t.category_id, self.tr.id)
        self.acct.refresh_from_db()
        self.assertEqual(self.acct.current_balance, Decimal('1000.00'))
        self.assertEqual(self.target.amount, Decimal('10.00'))
