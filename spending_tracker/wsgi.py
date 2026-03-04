"""
WSGI config for spending_tracker project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.0/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

# Use production settings if DJANGO_ENV is set to 'production'
if os.environ.get('DJANGO_ENV') == 'production':
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings_prod')
else:
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'spending_tracker.settings')

application = get_wsgi_application()
