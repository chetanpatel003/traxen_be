"""
Account discovery from SMS senders.

Indian SMS headers are "XX-SENDERID-Y" where XX is the TELECOM OPERATOR prefix. Reading
the raw header meant one bank arrived as several accounts (one per operator that carried
the message) and non-bank senders became accounts of their own.
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from account.account_discovery import AccountDiscovery
from account.models import Account, AccountType


class SenderNormalisationTest(TestCase):
    def test_operator_prefix_and_category_suffix_are_stripped(self):
        for raw, expected in [
            ('VM-IDFCFB-S', 'IDFCFB'),
            ('AX-IDFCFB-S', 'IDFCFB'),
            ('JX-IDFCFB-P', 'IDFCFB'),
            ('VD-IDFCFB-T', 'IDFCFB'),
            ('AD-HDFCBK-S', 'HDFCBK'),
            ('HDFCBK', 'HDFCBK'),
        ]:
            self.assertEqual(AccountDiscovery.normalize_sender(raw), expected)


class BankIdentificationTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('discoverer', password='x')
        self.discovery = AccountDiscovery(self.user)

    def test_every_operator_variant_maps_to_one_bank(self):
        """The regression: this produced Vm-Idf, Ax-Idf, Jx-Idf and Vd-Idf as four
        separate accounts for a single IDFC account."""
        names = {self.discovery._identify_bank(s) for s in
                 ['VM-IDFCFB-S', 'AX-IDFCFB-S', 'JX-IDFCFB-P', 'VD-IDFCFB-T']}
        self.assertEqual(names, {'IDFC'})

    def test_known_banks_resolve(self):
        for sender, expected in [
            ('AD-HDFCBK-S', 'HDFC'), ('VM-HDFCBK-T', 'HDFC'),
            ('JD-AXISBK-S', 'Axis'), ('JX-AXISMR-P', 'Axis'),
            ('AD-ICICIB-S', 'ICICI'), ('VM-SBIINB-T', 'SBI'),
        ]:
            self.assertEqual(self.discovery._identify_bank(sender), expected)

    def test_non_bank_senders_never_become_accounts(self):
        """A telecom, a depository and a broker are not the user's bank accounts."""
        for sender in ['AD-LYCAMB-S', 'VM-CDSL-S', 'JX-GROWW-P', 'JY-JIOPAY-S',
                       'VM-NSDL-S', 'AX-ZERODH-P']:
            self.assertIsNone(self.discovery._identify_bank(sender),
                              f'{sender} should not be treated as a bank')

    def test_a_plain_phone_number_is_not_a_bank(self):
        self.assertIsNone(self.discovery._identify_bank('916261929597'))
        self.assertIsNone(self.discovery._identify_bank('+919876543210'))

    def test_an_unknown_bank_short_code_still_resolves(self):
        """Unknown banks must still work — just not under the operator's name."""
        self.assertEqual(self.discovery._identify_bank('VM-SOMEBK-S'), 'Somebk')


class DiscoveryFromBatchTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('batcher', password='x')
        AccountType.objects.create(name='Checking')
        AccountType.objects.create(name='Credit')
        self.discovery = AccountDiscovery(self.user)

    def test_one_account_not_four_across_operators(self):
        batch = [
            {'sender': 'VM-IDFCFB-S', 'message': 'Rs.100 debited from a/c XX3979'},
            {'sender': 'AX-IDFCFB-S', 'message': 'Rs.200 debited from a/c XX3979'},
            {'sender': 'JX-IDFCFB-P', 'message': 'Rs.300 debited from a/c XX3979'},
            {'sender': 'VD-IDFCFB-T', 'message': 'Rs.400 debited from a/c XX3979'},
        ]
        self.discovery.discover_accounts_from_sms_batch(batch)
        accounts = Account.objects.filter(user=self.user)
        self.assertEqual(accounts.count(), 1, [a.name for a in accounts])
        self.assertIn('3979', accounts.first().name)
        self.assertTrue(accounts.first().name.startswith('IDFC'))

    def test_non_bank_sms_creates_no_account(self):
        batch = [
            {'sender': 'AD-LYCAMB-S', 'message': 'Your number a/c XX8052 recharged'},
            {'sender': 'VM-CDSL-S', 'message': 'Holding statement for a/c XX2882'},
        ]
        self.discovery.discover_accounts_from_sms_batch(batch)
        self.assertEqual(Account.objects.filter(user=self.user).count(), 0)

    def test_a_payment_to_a_broker_is_attributed_to_the_paying_account(self):
        """A Groww debit from HDFC *5873 belongs to HDFC *5873, not a "Groww" account."""
        self.discovery.discover_accounts_from_sms_batch([
            {'sender': 'AD-HDFCBK-S', 'message': 'Rs.500 debited from a/c XX5873'},
        ])
        self.discovery.discover_accounts_from_sms_batch([
            {'sender': 'JX-GROWW-P', 'message': 'Rs.14.10 debited from a/c XX5873 to Groww'},
        ])
        accounts = Account.objects.filter(user=self.user)
        self.assertEqual(accounts.count(), 1, [a.name for a in accounts])

        matched = self.discovery.assign_account_intelligently({
            'sender': 'JX-GROWW-P',
            'message': 'Rs.14.10 debited from a/c XX5873 to Groww',
            'account_hint': '5873',
        })
        self.assertIsNotNone(matched)
        self.assertIn('5873', matched.name)

    def test_accounts_stay_scoped_to_their_owner(self):
        stranger = User.objects.create_user('stranger3', password='x')
        AccountDiscovery(stranger).discover_accounts_from_sms_batch([
            {'sender': 'AD-HDFCBK-S', 'message': 'Rs.500 debited from a/c XX9999'},
        ])
        self.assertEqual(Account.objects.filter(user=self.user).count(), 0)
        self.assertEqual(Account.objects.filter(user=stranger).count(), 1)
