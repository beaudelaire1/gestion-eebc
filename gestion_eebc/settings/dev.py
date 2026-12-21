"""
Django settings - Développement
"""

from .base import *
from .csp_policy import apply_csp4

apply_csp4(globals())

# =============================================================================
# DEBUG
# =============================================================================
DEBUG = True
ALLOWED_HOSTS = ['localhost', '127.0.0.1', '*']

# =============================================================================
# CORS - Autoriser toutes les origines en dev (Flutter web ports aléatoires)
# =============================================================================
CORS_ORIGIN_ALLOW_ALL = True
CORS_ALLOW_ALL_ORIGINS = True

# =============================================================================
# DATABASE - SQLite pour le développement
# =============================================================================
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}

# =============================================================================
# DEBUG TOOLBAR (optionnel)
# =============================================================================
try:
    import debug_toolbar
except ImportError:
    pass
else:
    INSTALLED_APPS += ['debug_toolbar']
    MIDDLEWARE.insert(0, 'debug_toolbar.middleware.DebugToolbarMiddleware')
    INTERNAL_IPS = ['127.0.0.1']

# =============================================================================
# ISOLATION - Aucun envoi réel depuis un poste de développement
# =============================================================================
# base.py charge le fichier .env du poste, qui peut contenir les valeurs de
# production (EMAIL_BACKEND=hostinger, clé Stripe live, jetons WhatsApp). Un
# test local envoyait alors de vrais e-mails à de vraies adresses. Les envois
# réels ne passent plus que sur demande explicite, variable par variable.
import os
import warnings


def _dev_opt_in(name):
    return os.environ.get(name, '').strip().lower() in {'1', 'true', 'yes', 'on'}


if _dev_opt_in('DEV_ALLOW_REAL_EMAIL'):
    _email_backend = os.environ.get('EMAIL_BACKEND', '')
    if not _email_backend or _email_backend == 'console':
        EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
else:
    EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'

# =============================================================================
# CELERY - Exécution synchrone en dev (pas besoin de Redis)
# =============================================================================
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

# =============================================================================
# STRIPE - Mode test
# =============================================================================
STRIPE_PUBLIC_KEY = os.environ.get('STRIPE_PUBLIC_KEY', '')
STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY', '')
STRIPE_WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET', '')
# Une clé live n'a rien à faire en développement : paiement désactivé.
if STRIPE_SECRET_KEY.startswith(('sk_live', 'rk_live')) or STRIPE_PUBLIC_KEY.startswith('pk_live'):
    warnings.warn(
        'Clé Stripe live ignorée en développement : utilisez les clés de test (sk_test_...).',
        stacklevel=1,
    )
    STRIPE_PUBLIC_KEY = STRIPE_SECRET_KEY = STRIPE_WEBHOOK_SECRET = ''
STRIPE_SUCCESS_URL = 'http://localhost:8000/don/succes/'
STRIPE_CANCEL_URL = 'http://localhost:8000/don/annule/'

# =============================================================================
# TWILIO - Chargé depuis .env si disponible, sinon désactivé
# =============================================================================
TWILIO_ACCOUNT_SID = os.environ.get('TWILIO_ACCOUNT_SID', '')
TWILIO_AUTH_TOKEN = os.environ.get('TWILIO_AUTH_TOKEN', '')
TWILIO_PHONE_NUMBER = os.environ.get('TWILIO_PHONE_NUMBER', '')
TWILIO_WHATSAPP_NUMBER = os.environ.get('TWILIO_WHATSAPP_NUMBER', '')
if not _dev_opt_in('DEV_ALLOW_REAL_MESSAGING'):
    TWILIO_ACCOUNT_SID = TWILIO_AUTH_TOKEN = ''

# =============================================================================
# META WHATSAPP CLOUD API - Chargé depuis .env si disponible
# =============================================================================
META_WHATSAPP_ACCESS_TOKEN = os.environ.get('META_WHATSAPP_ACCESS_TOKEN', '')
META_WHATSAPP_PHONE_NUMBER_ID = os.environ.get('META_WHATSAPP_PHONE_NUMBER_ID', '')
META_WHATSAPP_VERIFY_TOKEN = os.environ.get('META_WHATSAPP_VERIFY_TOKEN', '')
META_WHATSAPP_APP_SECRET = os.environ.get('META_WHATSAPP_APP_SECRET', '')
META_WHATSAPP_API_VERSION = os.environ.get('META_WHATSAPP_API_VERSION', 'v23.0')
if not _dev_opt_in('DEV_ALLOW_REAL_MESSAGING'):
    META_WHATSAPP_ACCESS_TOKEN = META_WHATSAPP_PHONE_NUMBER_ID = ''

# =============================================================================
# LOGGING - Verbose en développement
# =============================================================================
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'INFO',
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}

# =============================================================================
# CAPTCHA - Clés de test Cloudflare Turnstile
# =============================================================================
TURNSTILE_SITE_KEY = '1x00000000000000000000AA'
TURNSTILE_SECRET_KEY = '1x0000000000000000000000000000000AA'
RECAPTCHA_PUBLIC_KEY = ''
RECAPTCHA_PRIVATE_KEY = ''
