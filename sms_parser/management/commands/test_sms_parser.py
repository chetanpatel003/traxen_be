from django.core.management.base import BaseCommand
from sms_parser.parser import TransactionParser


class Command(BaseCommand):
    help = 'Test SMS parser with sample messages'

    def handle(self, *args, **options):
        # Sample SMS messages
        test_messages = [
            {
                'sender': 'SBIINB',
                'message': 'Rs 500.00 debited from A/c XX1234 on 13-Nov-24 at 10:30. Avbl Bal: Rs 15000.00'
            },
            {
                'sender': 'HDFCBK',
                'message': 'Your A/c XX5678 is credited with Rs 25000.00 on 13-Nov-24. Available balance: Rs 40000.00'
            },
            {
                'sender': 'PAYTM',
                'message': 'Rs 150 debited from Paytm Wallet for payment to Swiggy on 13-Nov-24'
            },
            {
                'sender': 'GPAY',
                'message': 'You paid Rs 299.00 to Amazon via UPI/gpay@okaxis'
            },
            {
                'sender': 'ICICIB',
                'message': 'Purchase of Rs 1250.00 at RELIANCE DIGITAL on Card XX9012 on 13-Nov-24'
            },
        ]

        self.stdout.write(self.style.SUCCESS('\n=== Testing SMS Parser ===\n'))

        for idx, test in enumerate(test_messages, 1):
            self.stdout.write(f"\n--- Test {idx} ---")
            self.stdout.write(f"Sender: {test['sender']}")
            self.stdout.write(f"Message: {test['message']}")
            
            result = TransactionParser.parse_sms(test['sender'], test['message'])
            
            if result:
                self.stdout.write(self.style.SUCCESS('\n✓ Parsed successfully:'))
                self.stdout.write(f"  Type: {result['type']}")
                self.stdout.write(f"  Amount: ₹{result['amount']}")
                if result['merchant']:
                    self.stdout.write(f"  Merchant: {result['merchant']}")
                if result['balance']:
                    self.stdout.write(f"  Balance: ₹{result['balance']}")
                if result['account_hint']:
                    self.stdout.write(f"  Account: XX{result['account_hint']}")
                if result['upi_id']:
                    self.stdout.write(f"  UPI: {result['upi_id']}")
            else:
                self.stdout.write(self.style.ERROR('\n✗ Could not parse'))

        self.stdout.write(self.style.SUCCESS('\n\n=== Test Complete ===\n'))
