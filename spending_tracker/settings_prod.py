"""
Production settings for Traxen Backend
"""
from .settings import *
import dj_database_url
import os

# Security Settings
DEBUG = os.environ.get('DEBUG', 'False') == 'True'
SECRET_KEY = os.environ.get('SECRET_KEY', 'change-me-in-production')

# Parse ALLOWED_HOSTS from environment variable
allowed_hosts_str = os.environ.get('ALLOWED_HOSTS', '')
if allowed_hosts_str:
    ALLOWED_HOSTS = [host.strip() for host in allowed_hosts_str.split(',')]
else:
    # Require ALLOWED_HOSTS to be set in production
    ALLOWED_HOSTS = ['localhost']

# CSRF Trusted Origins — required for Django admin and any browser-initiated POST over HTTP/HTTPS
# Populate via comma-separated env var, e.g. "http://35.154.146.91,https://traxen.in"
csrf_trusted_str = os.environ.get('CSRF_TRUSTED_ORIGINS', 'http://35.154.146.91')
CSRF_TRUSTED_ORIGINS = [origin.strip() for origin in csrf_trusted_str.split(',') if origin.strip()]

# Database - Use DATABASE_URL environment variable
if 'DATABASE_URL' in os.environ:
    DATABASES = {
        'default': dj_database_url.config(
            default=os.environ.get('DATABASE_URL'),
            conn_max_age=600,
            conn_health_checks=True,
        )
    }
else:
    # Fallback to SQLite for development
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

# Static Files
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
STATIC_URL = '/static/'
STORAGES = {
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage',
    },
}

# Media Files
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')
MEDIA_URL = '/media/'

# Security Settings (only if not in DEBUG mode)
if not DEBUG:
    # SSL redirect handled by Nginx — Django must not redirect, or health checks break
    SECURE_SSL_REDIRECT = False
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = 'DENY'
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

# CORS Settings
cors_origins_str = os.environ.get('CORS_ORIGINS', '')
if cors_origins_str:
    CORS_ALLOWED_ORIGINS = [origin.strip() for origin in cors_origins_str.split(',')]
else:
    # Allow all origins in development
    CORS_ALLOW_ALL_ORIGINS = True

# Twilio Settings (from environment)
TWILIO_ACCOUNT_SID = os.environ.get('TWILIO_ACCOUNT_SID', '')
TWILIO_AUTH_TOKEN = os.environ.get('TWILIO_AUTH_TOKEN', '')
TWILIO_PHONE_NUMBER = os.environ.get('TWILIO_PHONE_NUMBER', '')

# Logging Configuration
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'INFO',
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': os.environ.get('DJANGO_LOG_LEVEL', 'INFO'),
            'propagate': False,
        },
        # Logs every 4xx/5xx request with body + response
        'api.errors': {
            'handlers': ['console'],
            'level': 'ERROR',
            'propagate': False,
        },
        # SMS pipeline debug logs
        'sms_parser': {
            'handlers': ['console'],
            'level': 'DEBUG',
            'propagate': False,
        },
    },
}

# Cache Configuration — shared across gunicorn workers via the database.
# LocMemCache is per-process, so with multiple workers a value written on one
# worker (e.g. an OTP code, cached signup data, a rate-limit counter) is invisible
# to the worker that handles the next request. DatabaseCache uses the existing
# Postgres DB so all workers share one cache. Requires: manage.py createcachetable.
if not DEBUG:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
            'LOCATION': 'traxen_cache_table',
        }
    }


# Onboarding posts the user's whole SMS window in ONE request (up to MAX_SMS_LIMIT = 1500
# messages, client-side). Measured against real prod data: 273 B/message average, so a
# typical batch is ~0.4 MB — but the longest message on record is 1709 B, and an inbox
# skewed to long promotional SMS lands at ~2.44 MB, against Django's 2.5 MB default. That
# is 2% headroom, and exceeding it raises RequestDataTooBig -> a 400 mid-onboarding.
# 10 MB restores real margin while staying well under nginx's client_max_body_size (20 MB).
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024


# Traxen is India-first: every user, every bank SMS, every rupee. The server runs on UTC,
# and with TIME_ZONE inherited as 'UTC' every localtime() day boundary was 5h30m out — so
# the "daily" summary covered 05:30 yesterday to 05:30 today, quiet hours were evaluated
# against the wrong clock, and a late-evening transaction landed on the next day.
# USE_TZ stays on, so timestamps are still STORED in UTC; only their interpretation moves.
TIME_ZONE = 'Asia/Kolkata'

# Trixy AI assistant (from environment; same names as settings.py)
OPENROUTER_API_KEY = os.environ.get('OPENROUTER_API_KEY', '')
TRIXY_MODEL = os.environ.get('TRIXY_MODEL', 'openrouter/free')
