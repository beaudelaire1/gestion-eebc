"""Notifications push FCM : envoi réel quand configuré, refus explicite sinon."""
import json
from unittest.mock import MagicMock, patch

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.core.cache import cache

from apps.api.models import DeviceToken
from apps.communication import push
from apps.communication.notification_service import NotificationService
from test_factories import UserFactory


@pytest.fixture
def service_account(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    monkeypatch.setenv('FIREBASE_SERVICE_ACCOUNT_JSON', json.dumps({
        'project_id': 'eebc-test', 'client_email': 'push@eebc-test.iam.gserviceaccount.com', 'private_key': pem,
    }))
    cache.delete(push.CACHE_KEY)
    yield
    cache.delete(push.CACHE_KEY)


def _response(status=200, payload=None):
    response = MagicMock()
    response.ok = 200 <= status < 300
    response.status_code = status
    response.json.return_value = payload or {}
    response.raise_for_status.return_value = None
    return response


@pytest.mark.django_db
def test_not_configured_says_so(monkeypatch):
    monkeypatch.delenv('FIREBASE_SERVICE_ACCOUNT_JSON', raising=False)
    monkeypatch.delenv('FIREBASE_SERVICE_ACCOUNT_FILE', raising=False)
    result = push.send_to_user(UserFactory(), 'Titre', 'Corps')
    assert result['success'] is False
    assert 'non configuré' in result['error']


@pytest.mark.django_db
def test_sends_to_each_active_device(service_account):
    user = UserFactory()
    DeviceToken.objects.create(user=user, token='tok-a', platform='android')
    DeviceToken.objects.create(user=user, token='tok-b', platform='ios')
    DeviceToken.objects.create(user=user, token='tok-off', platform='ios', is_active=False)

    with patch('apps.communication.push.requests.post') as post:
        post.side_effect = [_response(payload={'access_token': 'ya29'}), _response(), _response()]
        result = push.send_to_user(user, 'Culte', 'Dimanche 9 h')

    assert result == {'success': True, 'sent': 2}
    sent_tokens = [c.kwargs['json']['message']['token'] for c in post.call_args_list[1:]]
    assert sorted(sent_tokens) == ['tok-a', 'tok-b']
    assert post.call_args_list[1].kwargs['headers']['Authorization'] == 'Bearer ya29'


@pytest.mark.django_db
def test_unregistered_token_is_deactivated(service_account):
    user = UserFactory()
    device = DeviceToken.objects.create(user=user, token='tok-dead', platform='android')
    dead = _response(404, {'error': {'details': [{'errorCode': 'UNREGISTERED'}]}})

    with patch('apps.communication.push.requests.post') as post:
        post.side_effect = [_response(payload={'access_token': 'ya29'}), dead]
        result = push.send_to_user(user, 'Titre', 'Corps')

    device.refresh_from_db()
    assert result['success'] is False
    assert device.is_active is False


@pytest.mark.django_db
def test_push_channel_added_only_with_device_and_config(service_account):
    user = UserFactory(email='a@example.com')
    service = NotificationService()
    assert 'push' not in service._get_preferred_channels(user)

    DeviceToken.objects.create(user=user, token='tok', platform='android')
    channels = service._get_preferred_channels(user)
    assert 'push' in channels
    assert 'email' in channels
