"""
Management command to re-process SMS messages that previously failed to parse.
Run: python manage.py reprocess_failed_sms
"""
import logging
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from sms_parser.models import SMSMessage
from sms_parser.hybrid_parser import HybridSMSParser
from sms_parser.transaction_creator import create_transaction_from_sms

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Re-process previously failed SMS messages using the latest parser'

    def add_arguments(self, parser):
        parser.add_argument('--user-id', type=int, help='Only reprocess for this user ID')
        parser.add_argument('--dry-run', action='store_true', help='Show what would be created without creating')
        parser.add_argument('--limit', type=int, default=500, help='Max SMS to process (default 500)')

    def handle(self, *args, **options):
        user_id = options.get('user_id')
        dry_run = options.get('dry_run')
        limit = options.get('limit')

        # Get failed SMS
        qs = SMSMessage.objects.filter(
            processed=True,
            transaction_created=False,
            error_message='Could not parse transaction details'
        ).order_by('-received_at')

        if user_id:
            qs = qs.filter(user_id=user_id)

        total = qs.count()
        self.stdout.write(f'Found {total} failed SMS to reprocess (limit: {limit})')

        parser = HybridSMSParser()
        created = 0
        still_failed = 0

        for sms in qs[:limit]:
            try:
                parsed_data = parser.parse(sms.sender, sms.message_body, user=sms.user)

                if parsed_data.get('parsed') and parsed_data.get('amount'):
                    if dry_run:
                        self.stdout.write(
                            f'  [DRY RUN] Would create: {parsed_data["type"]} '
                            f'{parsed_data["amount"]} from {sms.sender}'
                        )
                        created += 1
                    else:
                        transaction = create_transaction_from_sms(sms.user, sms, parsed_data)
                        if transaction:
                            sms.transaction_created = True
                            sms.error_message = None
                            sms.save()
                            created += 1
                            self.stdout.write(
                                f'  Created: {transaction.transaction_type} '
                                f'₹{transaction.amount} - {transaction.description}'
                            )
                else:
                    still_failed += 1
            except Exception as e:
                self.stdout.write(self.style.ERROR(f'  Error processing SMS {sms.id}: {e}'))
                still_failed += 1

        self.stdout.write(self.style.SUCCESS(
            f'\nDone! Created: {created}, Still failed: {still_failed}'
        ))
