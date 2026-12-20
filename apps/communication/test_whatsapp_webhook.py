"""Webhook Meta WhatsApp : authentification obligatoire et accusés de remise."""
import hashlib
import hmac
import json

import pytest
from django.test import override_settings
from django.urls import reverse

from apps.communication.models import SMSLog

SECRET = 'secret-de-test'


def _post(client, payload, secret=SECRET, signature=None):
    body = json.dumps(payload).encode('utf-8')
    if signature is None:
        signature = 'sha256=' + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(
        reverse('whatsapp_webhook'),
        data=body,
        content_type='application/json',
        HTTP_X_HUB_SIGNATURE_256=signature,
    )


def _status_payload(message_id, status, errors=None):
    item = {'id': message_id, 'status': status}
    if errors:
        item['errors'] = errors
    return {'entry': [{'changes': [{'value': {'statuses': [item]}}]}]}


@pytest.mark.django_db
@override_settings(META_WHATSAPP_APP_SECRET='')
def test_post_is_refused_when_secret_is_missing(client):
    response = client.post(reverse('whatsapp_webhook'), data='{}', content_type='application/json')
    assert response.status_code == 403


@pytest.mark.django_db
@override_settings(META_WHATSAPP_APP_SECRET=SECRET)
def test_post_with_bad_signature_is_refused(client):
    response = _post(client, {}, signature='sha256=deadbeef')
    assert response.status_code == 403


@pytest.mark.django_db
@override_settings(META_WHATSAPP_APP_SECRET=SECRET)
def test_delivery_status_updates_log(client):
    log = SMSLog.objects.create(
        recipient_phone='+594694000000', message='Annonce', status=SMSLog.Status.SENT, external_id='wamid.A'
    )

    response = _post(client, _status_payload('wamid.A', 'delivered'))

    assert response.status_code == 200
    log.refresh_from_db()
    assert log.status == SMSLog.Status.DELIVERED
    assert log.delivered_at is not None


@pytest.mark.django_db
@override_settings(META_WHATSAPP_APP_SECRET=SECRET)
def test_late_sent_status_does_not_downgrade_delivered(client):
    log = SMSLog.objects.create(
        recipient_phone='+594694000000', message='Annonce', status=SMSLog.Status.DELIVERED, external_id='wamid.B'
    )

    _post(client, _status_payload('wamid.B', 'sent'))

    log.refresh_from_db()
    assert log.status == SMSLog.Status.DELIVERED


@pytest.mark.django_db
@override_settings(META_WHATSAPP_APP_SECRET=SECRET)
def test_failed_status_records_meta_error(client):
    log = SMSLog.objects.create(
        recipient_phone='+594694000000', message='Annonce', status=SMSLog.Status.SENT, external_id='wamid.C'
    )

    _post(client, _status_payload('wamid.C', 'failed', errors=[{'code': 131026, 'title': 'Message undeliverable'}]))

    log.refresh_from_db()
    assert log.status == SMSLog.Status.FAILED
    assert '131026' in log.error_message


@pytest.mark.django_db
@override_settings(META_WHATSAPP_VERIFY_TOKEN='')
def test_verification_refused_without_configured_token(client):
    response = client.get(
        reverse('whatsapp_webhook'),
        {'hub.mode': 'subscribe', 'hub.verify_token': '', 'hub.challenge': '42'},
    )
    assert response.status_code == 403
