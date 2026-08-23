"""
Send the daily / weekly recap pushes.

Scheduled from cron rather than triggered by activity, because a summary is about a
period ending, not about anything the user just did:

    # 21:00 daily recap
    0 21 * * *  cd /path/traxen_be && venv/bin/python manage.py send_summaries --daily
    # 10:00 Monday, covering the week just finished
    0 10 * * 1  cd /path/traxen_be && venv/bin/python manage.py send_summaries --weekly

Each user is sent independently so one failure cannot stop the run.
"""
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from notifications.models import NotificationPreference
from notifications.services import send_daily_summary, send_weekly_summary


class Command(BaseCommand):
    help = 'Send daily and/or weekly summary notifications.'

    def add_arguments(self, parser):
        parser.add_argument('--daily', action='store_true', help='send the daily recap')
        parser.add_argument('--weekly', action='store_true', help='send the weekly recap')
        parser.add_argument('--user', type=int, help='limit to one user id (for testing)')
        parser.add_argument('--dry-run', action='store_true',
                            help='report who would be sent to, without sending')

    def handle(self, *args, **options):
        if not (options['daily'] or options['weekly']):
            self.stderr.write('Nothing to do: pass --daily and/or --weekly.')
            return

        users = User.objects.filter(is_active=True)
        if options['user']:
            users = users.filter(id=options['user'])

        # Only users who actually opted in — checked here as well as in the sender so a
        # dry run reports the real audience.
        wanted = 'daily_summary' if options['daily'] else 'weekly_summary'
        opted_in = set(NotificationPreference.objects
                       .filter(enabled=True, **{wanted: True})
                       .values_list('user_id', flat=True))

        sent = skipped = failed = 0
        for user in users:
            if user.id not in opted_in:
                skipped += 1
                continue
            if options['dry_run']:
                self.stdout.write(f'  would send to {user.id} ({user.username})')
                sent += 1
                continue
            try:
                if options['daily']:
                    send_daily_summary(user)
                if options['weekly']:
                    send_weekly_summary(user)
                sent += 1
            except Exception as exc:      # one user must not stop the run
                failed += 1
                self.stderr.write(f'  user {user.id} failed: {exc}')

        self.stdout.write(self.style.SUCCESS(
            f'{"Would send" if options["dry_run"] else "Sent"}: {sent}, '
            f'opted out: {skipped}, failed: {failed}'))
