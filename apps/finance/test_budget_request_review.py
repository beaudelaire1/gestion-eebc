"""Décision sur une demande de budget : les boutons font enfin ce qu'ils annoncent."""
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.communication.models import Notification
from apps.finance.models import Budget, BudgetCategory, BudgetRequest
from test_factories import UserFactory


@pytest.fixture
def treasurer(db):
    return UserFactory(role='finance')


@pytest.fixture
def budget_request(db):
    requester = UserFactory(role='finance')
    category = BudgetCategory.objects.create(name='Sono')
    return BudgetRequest.objects.create(
        title='Micros HF',
        description='Remplacer deux micros',
        justification='Pannes répétées',
        requested_amount=Decimal('400.00'),
        category=category,
        requested_by=requester,
    )


def _review(client, user, budget_request, **data):
    client.force_login(user)
    return client.post(reverse('finance:budget_request_review', args=[budget_request.pk]), data)


@pytest.mark.django_db
def test_approve_sets_amount_reviewer_and_notifies(client, treasurer, budget_request):
    response = _review(client, treasurer, budget_request, action='approve', approved_amount='350,00')

    assert response.status_code == 302
    budget_request.refresh_from_db()
    assert budget_request.status == BudgetRequest.Status.APPROVED
    assert budget_request.approved_amount == Decimal('350.00')
    assert budget_request.reviewed_by == treasurer
    assert budget_request.reviewed_at is not None
    assert Notification.objects.filter(user=budget_request.requested_by, notification_type='success').exists()


@pytest.mark.django_db
def test_approve_above_requested_amount_is_refused(client, treasurer, budget_request):
    _review(client, treasurer, budget_request, action='approve', approved_amount='9999')

    budget_request.refresh_from_db()
    assert budget_request.status == BudgetRequest.Status.PENDING


@pytest.mark.django_db
def test_reject_requires_a_reason(client, treasurer, budget_request):
    _review(client, treasurer, budget_request, action='reject', notes='  ')
    budget_request.refresh_from_db()
    assert budget_request.status == BudgetRequest.Status.PENDING

    _review(client, treasurer, budget_request, action='reject', notes='Hors budget annuel')
    budget_request.refresh_from_db()
    assert budget_request.status == BudgetRequest.Status.REJECTED
    assert budget_request.review_notes == 'Hors budget annuel'


@pytest.mark.django_db
def test_request_info_keeps_pending_and_appends_question(client, treasurer, budget_request):
    _review(client, treasurer, budget_request, action='request_info', notes='Quel modèle ?')
    _review(client, treasurer, budget_request, action='request_info', notes='Un devis ?')

    budget_request.refresh_from_db()
    assert budget_request.status == BudgetRequest.Status.PENDING
    assert 'Quel modèle ?' in budget_request.review_notes
    assert 'Un devis ?' in budget_request.review_notes
    assert budget_request.reviewed_at is None


@pytest.mark.django_db
def test_already_decided_request_cannot_be_reviewed_again(client, treasurer, budget_request):
    _review(client, treasurer, budget_request, action='reject', notes='Non')
    _review(client, treasurer, budget_request, action='approve', approved_amount='100')

    budget_request.refresh_from_db()
    assert budget_request.status == BudgetRequest.Status.REJECTED


@pytest.mark.django_db
def test_member_cannot_review(client, member_user, budget_request):
    _review(client, member_user, budget_request, action='approve', approved_amount='100')

    budget_request.refresh_from_db()
    assert budget_request.status == BudgetRequest.Status.PENDING


@pytest.mark.django_db
def test_get_is_not_allowed(client, treasurer, budget_request):
    client.force_login(treasurer)
    response = client.get(reverse('finance:budget_request_review', args=[budget_request.pk]))
    assert response.status_code == 405


@pytest.mark.django_db
def test_detail_page_has_no_placeholder_actions(client, treasurer, budget_request):
    client.force_login(treasurer)
    response = client.get(reverse('finance:budget_request_detail', args=[budget_request.pk]))

    body = response.content.decode()
    assert response.status_code == 200
    assert 'à implémenter' not in body
    assert reverse('finance:budget_request_review', args=[budget_request.pk]) in body


@pytest.mark.django_db
def test_budget_reject_requires_submitted_status(client, treasurer):
    budget = Budget.objects.create(
        name='Jeunesse 2027', year=2027, created_by=treasurer,
        total_requested=Decimal('0'), total_approved=Decimal('0'),
    )
    client.force_login(treasurer)

    client.post(
        reverse('finance:budget_approve_detailed', args=[budget.pk]),
        {'action': 'reject_budget', 'budget_comments': 'Incomplet'},
    )
    budget.refresh_from_db()
    assert budget.status == Budget.Status.DRAFT

    budget.status = Budget.Status.SUBMITTED
    budget.save()
    client.post(
        reverse('finance:budget_approve_detailed', args=[budget.pk]),
        {'action': 'reject_budget', 'budget_comments': 'Incomplet'},
    )
    budget.refresh_from_db()
    assert budget.status == Budget.Status.REJECTED
    assert budget.approval_notes == 'Incomplet'
