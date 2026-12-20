"""
Notifications push mobiles via Firebase Cloud Messaging (API HTTP v1).

L'application Flutter enregistre ses jetons FCM dans ``api.DeviceToken``. Ce
module les utilise. Il ne fait rien tant que le compte de service Firebase
n'est pas fourni, et le dit au lieu de prétendre envoyer.

Configuration (variables d'environnement, jamais dans le dépôt) :
    FIREBASE_SERVICE_ACCOUNT_JSON   contenu JSON du compte de service ;
    FIREBASE_SERVICE_ACCOUNT_FILE   ou chemin vers ce fichier.

Le jeton OAuth est obtenu par un JWT signé RS256 (PyJWT + cryptography),
puis mis en cache 50 minutes : Google le délivre pour une heure.
"""
import json
import logging
import os
import time

import jwt
import requests
from django.core.cache import cache

logger = logging.getLogger(__name__)

TOKEN_URL = 'https://oauth2.googleapis.com/token'
SCOPE = 'https://www.googleapis.com/auth/firebase.messaging'
SEND_URL = 'https://fcm.googleapis.com/v1/projects/{project_id}/messages:send'
CACHE_KEY = 'fcm:access_token'
TIMEOUT = 10

# Codes FCM qui signifient « ce jeton ne servira plus jamais ».
_DEAD_TOKEN_CODES = {'UNREGISTERED', 'INVALID_ARGUMENT'}


def _service_account():
    raw = os.environ.get('FIREBASE_SERVICE_ACCOUNT_JSON', '').strip()
    path = os.environ.get('FIREBASE_SERVICE_ACCOUNT_FILE', '').strip()
    if not raw and path:
        try:
            with open(path, encoding='utf-8') as handle:
                raw = handle.read()
        except OSError as exc:
            logger.error('FCM : compte de service illisible (%s)', exc)
            return None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        logger.error('FCM : FIREBASE_SERVICE_ACCOUNT_JSON n\'est pas un JSON valide')
        return None
    if not all(data.get(key) for key in ('project_id', 'client_email', 'private_key')):
        logger.error('FCM : compte de service incomplet (project_id, client_email, private_key)')
        return None
    return data


def is_configured():
    return _service_account() is not None


def _access_token(account):
    token = cache.get(CACHE_KEY)
    if token:
        return token
    now = int(time.time())
    assertion = jwt.encode(
        {
            'iss': account['client_email'],
            'scope': SCOPE,
            'aud': TOKEN_URL,
            'iat': now,
            'exp': now + 3600,
        },
        account['private_key'],
        algorithm='RS256',
    )
    response = requests.post(
        TOKEN_URL,
        data={'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer', 'assertion': assertion},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    token = response.json()['access_token']
    cache.set(CACHE_KEY, token, 50 * 60)
    return token


def _error_code(response):
    try:
        details = response.json().get('error', {}).get('details', [])
    except ValueError:
        return ''
    for detail in details:
        code = detail.get('errorCode')
        if code:
            return code
    return ''


def send_to_user(user, title, body, data=None):
    """Envoie une notification à tous les appareils actifs d'un utilisateur.

    Renvoie un dict ``{'success': bool, 'sent': n, 'error': ...}`` compatible
    avec les autres canaux de ``NotificationService``.
    """
    from apps.api.models import DeviceToken

    account = _service_account()
    if account is None:
        return {'success': False, 'sent': 0, 'error': 'Push non configuré (FIREBASE_SERVICE_ACCOUNT_JSON absent)'}
    if user is None:
        return {'success': False, 'sent': 0, 'error': 'Aucun compte utilisateur rattaché'}

    devices = list(DeviceToken.objects.filter(user=user, is_active=True))
    if not devices:
        return {'success': False, 'sent': 0, 'error': 'Aucun appareil enregistré'}

    try:
        token = _access_token(account)
    except Exception as exc:  # réseau, clé invalide : ne jamais casser l'appelant
        logger.error('FCM : jeton OAuth impossible à obtenir (%s)', exc)
        return {'success': False, 'sent': 0, 'error': 'Authentification Firebase impossible'}

    url = SEND_URL.format(project_id=account['project_id'])
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
    payload_data = {str(k): str(v) for k, v in (data or {}).items()}
    sent = 0
    for device in devices:
        message = {
            'message': {
                'token': device.token,
                'notification': {'title': title[:200], 'body': body[:1000]},
                'data': payload_data,
            }
        }
        try:
            response = requests.post(url, headers=headers, json=message, timeout=TIMEOUT)
        except requests.RequestException as exc:
            logger.warning('FCM : envoi impossible vers l\'appareil %s (%s)', device.pk, exc)
            continue
        if response.ok:
            sent += 1
            continue
        if response.status_code in (400, 404) and _error_code(response) in _DEAD_TOKEN_CODES:
            device.is_active = False
            device.save(update_fields=['is_active'])
            logger.info('FCM : jeton désactivé pour l\'appareil %s', device.pk)
        else:
            logger.warning('FCM : refus %s pour l\'appareil %s', response.status_code, device.pk)

    if sent:
        return {'success': True, 'sent': sent}
    return {'success': False, 'sent': 0, 'error': 'Aucun appareil n\'a accepté la notification'}
