"""
Vues pour le système de budget.
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from django.db.models import Count, DecimalField, ExpressionWrapper, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.views.decorators.http import require_POST
from decimal import InvalidOperation
from datetime import date, datetime
from decimal import Decimal

from .models import Budget, BudgetItem, BudgetCategory, BudgetRequest, FinancialTransaction, BudgetForecast, ForecastLine
from .services import BudgetService, TransactionService
from apps.groups.models import Group
from apps.departments.models import Department
from apps.core.permissions import role_required


@login_required
@role_required('admin', 'finance')
def budget_dashboard(request):
    """
    Tableau de bord des budgets.
    
    Utilise BudgetService pour récupérer les statistiques.
    """
    current_year = date.today().year
    
    # Déléguer la logique métier au service
    stats = BudgetService.get_budget_stats(year=current_year)
    
    # Demandes urgentes
    urgent_requests = BudgetRequest.objects.filter(
        status=BudgetRequest.Status.PENDING,
        urgency__in=[BudgetRequest.Urgency.HIGH, BudgetRequest.Urgency.URGENT]
    ).order_by('-created_at')[:5]
    
    # Lignes de budget avec faible reste (utilisation > 80%)
    low_budget_items = BudgetService.get_low_budget_items(threshold_percent=80.0)[:5]
    
    context = {
        'current_year': current_year,
        'total_approved': stats['total_approved'],
        'total_spent': stats['total_spent'],
        'remaining_budget': stats['remaining_budget'],
        'utilization_percentage': stats['utilization_percentage'],
        'pending_requests': stats['pending_requests'],
        'budget_stats': stats['budget_stats'],
        'urgent_requests': urgent_requests,
        'low_budget_items': low_budget_items,
    }
    
    return render(request, 'finance/budget/dashboard.html', context)


@login_required
@role_required('admin', 'finance')
def budget_list(request):
    """Liste des budgets."""
    year = request.GET.get('year', date.today().year)
    status = request.GET.get('status', '')
    
    budgets = Budget.objects.filter(year=year)
    
    if status:
        budgets = budgets.filter(status=status)
    
    # Calculer les statistiques pour chaque budget
    budget_data = []
    for budget in budgets:
        budget_data.append({
            'budget': budget,
            'spent_amount': budget.spent_amount,
            'remaining_amount': budget.remaining_amount,
            'utilization_percentage': budget.utilization_percentage,
        })
    
    # Années disponibles
    available_years = Budget.objects.values_list('year', flat=True).distinct().order_by('-year')
    
    context = {
        'budget_data': budget_data,
        'current_year': int(year),
        'current_status': status,
        'available_years': available_years,
        'status_choices': Budget.Status.choices,
    }
    
    return render(request, 'finance/budget/list.html', context)


@login_required
@role_required('admin', 'finance')
def budget_detail(request, budget_id):
    """Détail d'un budget."""
    budget = get_object_or_404(Budget, id=budget_id)
    
    # Vérifier les permissions
    user_can_edit = (
        request.user.is_admin or
        request.user.has_any_role('admin', 'finance') or
        budget.created_by == request.user
    )
    
    # Statistiques par catégorie
    items_data = []
    for item in budget.items.all():
        items_data.append({
            'item': item,
            'spent_amount': item.spent_amount,
            'remaining_amount': item.remaining_amount,
            'utilization_percentage': item.utilization_percentage,
        })
    
    # Transactions liées
    from apps.finance.models import FinancialTransaction
    transactions = FinancialTransaction.objects.filter(
        budget_item__budget=budget
    ).order_by('-transaction_date')[:10]
    
    context = {
        'budget': budget,
        'items_data': items_data,
        'transactions': transactions,
        'user_can_edit': user_can_edit,
    }
    
    return render(request, 'finance/budget/detail.html', context)


@login_required
@role_required('admin', 'finance')
def budget_create(request):
    """Créer un nouveau budget."""
    if not (request.user.is_admin or request.user.has_any_role('admin', 'finance')):
        messages.error(request, 'Vous n\'avez pas les permissions pour créer un budget.')
        return redirect('finance:budget_list')
    
    if request.method == 'POST':
        # Récupérer les données du formulaire
        name = request.POST.get('name')
        year = int(request.POST.get('year'))
        description = request.POST.get('description', '')
        
        # Entité (groupe ou département)
        group_id = request.POST.get('group')
        department_id = request.POST.get('department')
        
        if not (group_id or department_id):
            messages.error(request, 'Vous devez sélectionner un groupe ou un département.')
            return render(request, 'finance/budget/create.html', {
                'groups': Group.objects.filter(is_active=True),
                'departments': Department.objects.filter(is_active=True),
                'categories': BudgetCategory.objects.filter(is_active=True),
            })
        
        # Vérifier l'unicité groupe/année ou département/année
        dup_filter = Q(year=year)
        if group_id:
            dup_filter &= Q(group_id=group_id)
        else:
            dup_filter &= Q(department_id=department_id)
        if Budget.objects.filter(dup_filter).exists():
            messages.error(request, f'Un budget existe déjà pour cette entité en {year}.')
            return render(request, 'finance/budget/create.html', {
                'groups': Group.objects.filter(is_active=True),
                'departments': Department.objects.filter(is_active=True),
                'categories': BudgetCategory.objects.filter(is_active=True),
            })
        
        # Créer le budget
        budget = Budget.objects.create(
            name=name,
            year=year,
            description=description,
            group_id=group_id if group_id else None,
            department_id=department_id if department_id else None,
            created_by=request.user,
            total_requested=Decimal('0.00')
        )
        
        # Créer les lignes de budget à partir du tableau libre
        total_requested = Decimal('0.00')
        
        # Traiter les lignes du tableau libre
        line_names = {}
        line_descriptions = {}
        line_amounts = {}
        line_priorities = {}
        
        # Regrouper les données par ligne
        for key, value in request.POST.items():
            if key.startswith('line_'):
                parts = key.split('_')
                if len(parts) >= 3:
                    field_type = parts[1]  # name, description, amount, priority
                    line_id = parts[2]
                    
                    if field_type == 'name':
                        line_names[line_id] = value
                    elif field_type == 'description':
                        line_descriptions[line_id] = value
                    elif field_type == 'amount' and value:
                        line_amounts[line_id] = Decimal(value)
                    elif field_type == 'priority':
                        line_priorities[line_id] = int(value)
        
        # Créer les lignes de budget
        for line_id in line_names.keys():
            if line_id in line_amounts and line_amounts[line_id] > 0:
                # Créer une catégorie personnalisée pour cette ligne
                category_name = f"Libre - {line_names[line_id]}"
                custom_category, created = BudgetCategory.objects.get_or_create(
                    name=category_name,
                    defaults={
                        'description': f"Ligne libre: {line_names[line_id]}",
                        'color': '#28A745',  # Vert pour les lignes libres
                        'is_active': True
                    }
                )
                
                BudgetItem.objects.create(
                    budget=budget,
                    category=custom_category,
                    requested_amount=line_amounts[line_id],
                    description=line_descriptions.get(line_id, ''),
                    justification=f"Ligne libre: {line_names[line_id]}",
                    priority=line_priorities.get(line_id, 3)
                )
                
                total_requested += line_amounts[line_id]
        
        # Mettre à jour le total
        budget.total_requested = total_requested
        budget.save()
        
        messages.success(request, f'Budget "{budget.name}" créé avec succès.')
        return redirect('finance:budget_detail', budget_id=budget.id)
    
    context = {
        'groups': Group.objects.filter(is_active=True),
        'departments': Department.objects.filter(is_active=True),
        'categories': BudgetCategory.objects.filter(is_active=True),
        'current_year': date.today().year,
    }
    
    return render(request, 'finance/budget/create_simple.html', context)


@login_required
@role_required('admin', 'finance')
def budget_request_list(request):
    """Liste des demandes de budget."""
    status = request.GET.get('status', '')
    urgency = request.GET.get('urgency', '')
    
    requests = BudgetRequest.objects.all()
    
    if status:
        requests = requests.filter(status=status)
    
    if urgency:
        requests = requests.filter(urgency=urgency)
    
    requests = requests.order_by('-created_at')
    
    context = {
        'requests': requests,
        'current_status': status,
        'current_urgency': urgency,
        'status_choices': BudgetRequest.Status.choices,
        'urgency_choices': BudgetRequest.Urgency.choices,
    }
    
    return render(request, 'finance/budget/request_list.html', context)


@login_required
@role_required('admin', 'finance')
def budget_request_create(request):
    """Créer une demande de budget."""
    if request.method == 'POST':
        # Récupérer les données
        title = request.POST.get('title')
        description = request.POST.get('description')
        justification = request.POST.get('justification')
        try:
            requested_amount = Decimal((request.POST.get('requested_amount') or '').replace(',', '.'))
        except InvalidOperation:
            requested_amount = None
        if requested_amount is None or requested_amount <= 0:
            messages.error(request, 'Le montant demandé doit être un nombre supérieur à 0.')
            return redirect('finance:budget_request_create')
        category_id = request.POST.get('category')
        urgency = request.POST.get('urgency')
        needed_by = request.POST.get('needed_by')
        
        # Entité
        group_id = request.POST.get('group')
        department_id = request.POST.get('department')
        
        # Créer la demande
        budget_request = BudgetRequest.objects.create(
            title=title,
            description=description,
            justification=justification,
            requested_amount=requested_amount,
            category_id=category_id,
            urgency=urgency,
            needed_by=datetime.strptime(needed_by, '%Y-%m-%d').date() if needed_by else None,
            group_id=group_id if group_id else None,
            department_id=department_id if department_id else None,
            requested_by=request.user
        )
        
        messages.success(request, 'Demande de budget créée avec succès.')
        return redirect('finance:budget_request_detail', request_id=budget_request.id)
    
    context = {
        'groups': Group.objects.filter(is_active=True),
        'departments': Department.objects.filter(is_active=True),
        'categories': BudgetCategory.objects.filter(is_active=True),
        'urgency_choices': BudgetRequest.Urgency.choices,
    }
    
    return render(request, 'finance/budget/request_create.html', context)


@login_required
@role_required('admin', 'finance')
def budget_request_detail(request, request_id):
    """Détail d'une demande de budget."""
    budget_request = get_object_or_404(BudgetRequest, id=request_id)
    
    # Vérifier les permissions
    user_can_review = (
        request.user.is_admin or
        request.user.has_any_role('admin', 'finance')
    )
    
    context = {
        'budget_request': budget_request,
        'user_can_review': user_can_review,
    }
    
    return render(request, 'finance/budget/request_detail.html', context)


def _notify_requester(budget_request, title, message, level):
    """Prévient le demandeur dans l'application ; sans compte, rien à prévenir."""
    from apps.communication.models import Notification

    if not budget_request.requested_by_id:
        return
    Notification.objects.create(
        user=budget_request.requested_by,
        title=title,
        message=message,
        notification_type=level,
        action_url=reverse('finance:budget_request_detail', args=[budget_request.id]),
    )


@login_required
@role_required('admin', 'finance')
@require_POST
def budget_request_review(request, request_id):
    """Décision sur une demande de budget : approuver, rejeter ou demander des précisions."""
    budget_request = get_object_or_404(BudgetRequest, id=request_id)
    detail = redirect('finance:budget_request_detail', request_id=budget_request.id)

    if budget_request.status != BudgetRequest.Status.PENDING:
        messages.error(request, 'Cette demande a déjà été traitée.')
        return detail

    action = request.POST.get('action')
    notes = (request.POST.get('notes') or '').strip()

    if action == 'approve':
        try:
            amount = Decimal((request.POST.get('approved_amount') or '').replace(',', '.'))
        except InvalidOperation:
            amount = None
        if amount is None or amount <= 0 or amount > budget_request.requested_amount:
            messages.error(
                request,
                f'Montant approuvé invalide : il doit être compris entre 0,01 et {budget_request.requested_amount} €.',
            )
            return detail
        budget_request.status = BudgetRequest.Status.APPROVED
        budget_request.approved_amount = amount
        budget_request.reviewed_by = request.user
        budget_request.reviewed_at = timezone.now()
        budget_request.review_notes = notes
        budget_request.save()
        _notify_requester(
            budget_request,
            'Demande de budget approuvée',
            f'« {budget_request.title} » est approuvée pour {amount} €.',
            'success',
        )
        messages.success(request, f'Demande approuvée pour {amount} €.')
        return detail

    if action == 'reject':
        if not notes:
            messages.error(request, 'Indiquez le motif du rejet.')
            return detail
        budget_request.status = BudgetRequest.Status.REJECTED
        budget_request.approved_amount = Decimal('0')
        budget_request.reviewed_by = request.user
        budget_request.reviewed_at = timezone.now()
        budget_request.review_notes = notes
        budget_request.save()
        _notify_requester(
            budget_request,
            'Demande de budget rejetée',
            f'« {budget_request.title} » est rejetée : {notes}',
            'error',
        )
        messages.warning(request, 'Demande rejetée.')
        return detail

    if action == 'request_info':
        if not notes:
            messages.error(request, 'Saisissez la question à poser au demandeur.')
            return detail
        stamp = timezone.localtime().strftime('%d/%m/%Y %H:%M')
        author = request.user.get_full_name() or request.user.username
        entry = f'[{stamp}] {author} : {notes}'
        budget_request.review_notes = (
            f'{budget_request.review_notes}\n{entry}' if budget_request.review_notes else entry
        )
        budget_request.save(update_fields=['review_notes', 'updated_at'])
        _notify_requester(
            budget_request,
            'Précisions demandées sur votre demande de budget',
            f'« {budget_request.title} » : {notes}',
            'warning',
        )
        messages.info(request, 'Question envoyée au demandeur.')
        return detail

    messages.error(request, 'Action inconnue.')
    return detail


@login_required
@role_required('admin', 'finance')
def budget_approve_detailed(request, budget_id):
    """Approbation détaillée ligne par ligne."""
    if not (request.user.is_admin or request.user.has_any_role('admin', 'finance')):
        messages.error(request, 'Vous n\'avez pas les permissions pour approuver un budget.')
        return redirect('finance:budget_detail', budget_id=budget_id)
    
    budget = get_object_or_404(Budget, id=budget_id)
    
    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'approve_item':
            # Approuver une ligne spécifique
            item_id = request.POST.get('item_id')
            item = get_object_or_404(BudgetItem, id=item_id, budget=budget)
            
            approved_amount = Decimal(request.POST.get('approved_amount', '0'))
            comments = request.POST.get('comments', '')
            
            item.approved_amount = approved_amount
            item.approval_status = BudgetItem.ApprovalStatus.APPROVED if approved_amount > 0 else BudgetItem.ApprovalStatus.REJECTED
            item.approved_by = request.user
            item.approved_at = timezone.now()
            item.approval_comments = comments
            item.save()
            
            messages.success(request, f'Ligne "{item.category.name}" approuvée.')
            
        elif action == 'reject_item':
            # Rejeter une ligne spécifique
            item_id = request.POST.get('item_id')
            item = get_object_or_404(BudgetItem, id=item_id, budget=budget)
            
            rejection_reason = request.POST.get('rejection_reason', '')
            
            item.approved_amount = Decimal('0')
            item.approval_status = BudgetItem.ApprovalStatus.REJECTED
            item.approved_by = request.user
            item.approved_at = timezone.now()
            item.rejection_reason = rejection_reason
            item.save()
            
            messages.warning(request, f'Ligne "{item.category.name}" rejetée.')
            
        elif action in ('finalize_budget', 'reject_budget') and budget.status != Budget.Status.SUBMITTED:
            messages.error(request, 'Seul un budget soumis peut être approuvé ou rejeté.')
            return redirect('finance:budget_detail', budget_id=budget.id)

        elif action == 'reject_budget':
            reason = (request.POST.get('budget_comments') or '').strip()
            if not reason:
                messages.error(request, 'Indiquez le motif du rejet du budget.')
                return redirect('finance:budget_approve_detailed', budget_id=budget.id)
            budget.status = Budget.Status.REJECTED
            budget.total_approved = Decimal('0')
            budget.approved_by = request.user
            budget.approved_at = timezone.now()
            budget.approval_notes = reason
            budget.save()
            messages.warning(request, f'Budget "{budget.name}" rejeté.')
            return redirect('finance:budget_detail', budget_id=budget.id)

        elif action == 'finalize_budget':
            # Finaliser l'approbation du budget
            budget_comments = request.POST.get('budget_comments', '')
            
            # Calculer le total approuvé
            total_approved = sum(item.approved_amount for item in budget.items.all())
            
            budget.total_approved = total_approved
            budget.status = Budget.Status.APPROVED
            budget.approved_by = request.user
            budget.approved_at = timezone.now()
            budget.approval_notes = budget_comments
            budget.save()
            
            messages.success(request, f'Budget "{budget.name}" finalisé et approuvé.')
            return redirect('finance:budget_detail', budget_id=budget.id)
        
        return redirect('finance:budget_approve_detailed', budget_id=budget.id)
    
    # Statistiques d'approbation
    items_stats = {
        'total': budget.items.count(),
        'pending': budget.items.filter(approval_status=BudgetItem.ApprovalStatus.PENDING).count(),
        'approved': budget.items.filter(approval_status=BudgetItem.ApprovalStatus.APPROVED).count(),
        'rejected': budget.items.filter(approval_status=BudgetItem.ApprovalStatus.REJECTED).count(),
    }
    
    context = {
        'budget': budget,
        'items_stats': items_stats,
    }
    
    return render(request, 'finance/budget/approve_detailed.html', context)

@login_required
@role_required('admin', 'finance')
def budget_submit(request, budget_id):
    """Soumettre un budget pour approbation."""
    budget = get_object_or_404(Budget, id=budget_id)
    
    # Vérifier les permissions
    if not (request.user == budget.created_by or request.user.is_admin or request.user.has_any_role('admin', 'finance')):
        messages.error(request, 'Vous n\'avez pas les permissions pour soumettre ce budget.')
        return redirect('finance:budget_detail', budget_id=budget_id)
    
    if budget.status != Budget.Status.DRAFT:
        messages.error(request, 'Seuls les budgets en brouillon peuvent être soumis.')
        return redirect('finance:budget_detail', budget_id=budget_id)
    
    if request.method == 'POST':
        # Vérifier qu'il y a au moins une ligne
        if not budget.items.exists():
            messages.error(request, 'Le budget doit contenir au moins une ligne.')
            return redirect('finance:budget_detail', budget_id=budget_id)
        
        budget.status = Budget.Status.SUBMITTED
        budget.submitted_at = timezone.now()
        budget.save()
        
        messages.success(request, f'Budget "{budget.name}" soumis pour approbation.')
        return redirect('finance:budget_detail', budget_id=budget.id)
    
    return render(request, 'finance/budget/submit_confirm.html', {'budget': budget})


@login_required
@role_required('admin', 'finance')
def budget_edit(request, budget_id):
    """Éditer un budget en brouillon."""
    budget = get_object_or_404(Budget, id=budget_id)
    
    # Vérifier les permissions
    if not (request.user == budget.created_by or request.user.is_admin or request.user.has_any_role('admin', 'finance')):
        messages.error(request, 'Vous n\'avez pas les permissions pour éditer ce budget.')
        return redirect('finance:budget_detail', budget_id=budget_id)
    
    if budget.status != Budget.Status.DRAFT:
        messages.error(request, 'Seuls les budgets en brouillon peuvent être édités.')
        return redirect('finance:budget_detail', budget_id=budget_id)
    
    if request.method == 'POST':
        # Traitement en mode édition - CONSERVER les lignes existantes
        # Ne PAS supprimer les anciennes lignes, les mettre à jour
        
        # Traiter les lignes du tableau libre
        total_requested = Decimal('0.00')
        
        line_names = {}
        line_descriptions = {}
        line_amounts = {}
        line_priorities = {}
        line_ids = {}  # Pour mapper les IDs existants
        
        # Regrouper les données par ligne
        for key, value in request.POST.items():
            if key.startswith('line_'):
                parts = key.split('_')
                if len(parts) >= 3:
                    field_type = parts[1]
                    line_id = parts[2]
                    
                    if field_type == 'name':
                        line_names[line_id] = value
                    elif field_type == 'description':
                        line_descriptions[line_id] = value
                    elif field_type == 'amount' and value:
                        line_amounts[line_id] = Decimal(value)
                    elif field_type == 'priority':
                        line_priorities[line_id] = int(value)
                    elif field_type == 'id' and value:  # ID de ligne existante
                        line_ids[line_id] = int(value)
        
        # Supprimer seulement les lignes qui ne sont plus dans le formulaire
        existing_item_ids = set(budget.items.values_list('id', flat=True))
        submitted_item_ids = set(line_ids.values())
        items_to_delete = existing_item_ids - submitted_item_ids
        
        if items_to_delete:
            BudgetItem.objects.filter(id__in=items_to_delete).delete()
        
        # Traiter chaque ligne (mise à jour ou création)
        for line_id in line_names.keys():
            if line_id in line_amounts and line_amounts[line_id] > 0:
                category_name = f"Libre - {line_names[line_id]}"
                custom_category, created = BudgetCategory.objects.get_or_create(
                    name=category_name,
                    defaults={
                        'description': f"Ligne libre: {line_names[line_id]}",
                        'color': '#28A745',
                        'is_active': True
                    }
                )
                
                # Vérifier si c'est une ligne existante ou nouvelle
                if line_id in line_ids:
                    # Mettre à jour la ligne existante
                    try:
                        item = BudgetItem.objects.get(id=line_ids[line_id], budget=budget)
                        item.category = custom_category
                        item.requested_amount = line_amounts[line_id]
                        item.description = line_descriptions.get(line_id, '')
                        item.justification = f"Ligne libre: {line_names[line_id]}"
                        item.priority = line_priorities.get(line_id, 3)
                        item.save()
                    except BudgetItem.DoesNotExist:
                        # Créer une nouvelle ligne si l'ID n'existe pas
                        BudgetItem.objects.create(
                            budget=budget,
                            category=custom_category,
                            requested_amount=line_amounts[line_id],
                            description=line_descriptions.get(line_id, ''),
                            justification=f"Ligne libre: {line_names[line_id]}",
                            priority=line_priorities.get(line_id, 3)
                        )
                else:
                    # Créer une nouvelle ligne
                    BudgetItem.objects.create(
                        budget=budget,
                        category=custom_category,
                        requested_amount=line_amounts[line_id],
                        description=line_descriptions.get(line_id, ''),
                        justification=f"Ligne libre: {line_names[line_id]}",
                        priority=line_priorities.get(line_id, 3)
                    )
                
                total_requested += line_amounts[line_id]
        
        # Mettre à jour le budget
        budget.name = request.POST.get('name', budget.name)
        budget.description = request.POST.get('description', budget.description)
        budget.total_requested = total_requested
        budget.save()
        
        messages.success(request, f'Budget "{budget.name}" mis à jour avec succès.')
        return redirect('finance:budget_detail', budget_id=budget.id)
    
    # Préparer les données pour l'édition
    context = {
        'budget': budget,
        'groups': Group.objects.filter(is_active=True),
        'departments': Department.objects.filter(is_active=True),
        'current_year': date.today().year,
        'edit_mode': True,
    }
    
    return render(request, 'finance/budget/edit.html', context)


@login_required
@role_required('admin', 'finance')
def budget_delete(request, budget_id):
    """Supprimer un budget en brouillon sans transactions liées."""
    budget = get_object_or_404(Budget, id=budget_id)

    if not (request.user == budget.created_by or request.user.is_admin or request.user.has_any_role('admin', 'finance')):
        messages.error(request, 'Vous n\'avez pas les permissions pour supprimer ce budget.')
        return redirect('finance:budget_detail', budget_id=budget_id)

    linked_transactions_count = FinancialTransaction.objects.filter(budget_item__budget=budget).count()

    if request.method == 'POST':
        if budget.status != Budget.Status.DRAFT:
            messages.error(request, 'Seuls les budgets en brouillon peuvent être supprimés.')
            return redirect('finance:budget_detail', budget_id=budget_id)

        if linked_transactions_count:
            messages.error(
                request,
                'Ce budget ne peut pas être supprimé car des transactions sont encore rattachées à ses lignes.',
            )
            return redirect('finance:budget_detail', budget_id=budget_id)

        budget_name = budget.name
        budget.delete()
        messages.success(request, f'Budget "{budget_name}" supprimé.')
        return redirect('finance:budget_list')

    context = {
        'budget': budget,
        'linked_transactions_count': linked_transactions_count,
    }
    return render(request, 'finance/budget/delete_confirm.html', context)

# =============================================================================
# FONCTIONNALITÉS D'EXPORT ET D'IMPRESSION
# =============================================================================

from django.http import HttpResponse
from django.template.loader import render_to_string
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
import io
from datetime import datetime


@login_required
@role_required('admin', 'finance')
def budget_export_excel(request, budget_id):
    """Exporter un budget en Excel."""
    budget = get_object_or_404(Budget, id=budget_id)
    
    # Créer un nouveau classeur Excel
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Budget {budget.year}"
    
    # Styles
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    title_font = Font(bold=True, size=16)
    border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )
    
    # En-tête du document
    ws.merge_cells('A1:G1')
    ws['A1'] = f"BUDGET {budget.year} - {budget.entity}"
    ws['A1'].font = title_font
    ws['A1'].alignment = Alignment(horizontal='center')
    
    # Informations générales
    row = 3
    ws[f'A{row}'] = "Nom du budget:"
    ws[f'B{row}'] = budget.name
    ws[f'B{row}'].font = Font(bold=True)
    
    row += 1
    ws[f'A{row}'] = "Année:"
    ws[f'B{row}'] = budget.year
    
    row += 1
    ws[f'A{row}'] = "Entité:"
    ws[f'B{row}'] = str(budget.entity)
    
    row += 1
    ws[f'A{row}'] = "Statut:"
    ws[f'B{row}'] = budget.get_status_display()
    
    row += 1
    ws[f'A{row}'] = "Créé par:"
    ws[f'B{row}'] = str(budget.created_by)
    
    row += 1
    ws[f'A{row}'] = "Date de création:"
    ws[f'B{row}'] = budget.created_at.strftime('%d/%m/%Y')
    
    # Résumé financier
    row += 2
    ws[f'A{row}'] = "RÉSUMÉ FINANCIER"
    ws[f'A{row}'].font = Font(bold=True, size=14)
    
    row += 1
    ws[f'A{row}'] = "Montant demandé:"
    ws[f'B{row}'] = f"{budget.total_requested} €"
    ws[f'B{row}'].font = Font(bold=True)
    
    row += 1
    ws[f'A{row}'] = "Montant approuvé:"
    ws[f'B{row}'] = f"{budget.total_approved} €"
    ws[f'B{row}'].font = Font(bold=True, color="008000")
    
    row += 1
    ws[f'A{row}'] = "Montant dépensé:"
    ws[f'B{row}'] = f"{budget.spent_amount} €"
    
    row += 1
    ws[f'A{row}'] = "Montant restant:"
    ws[f'B{row}'] = f"{budget.remaining_amount} €"
    
    # En-têtes du tableau des lignes
    row += 3
    headers = ['Catégorie', 'Description', 'Priorité', 'Montant Demandé', 'Montant Approuvé', 'Montant Dépensé', 'Restant']
    
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=row, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = border
        cell.alignment = Alignment(horizontal='center')
    
    # Données des lignes de budget
    for item in budget.items.all():
        row += 1
        data = [
            item.category.name,
            item.description,
            f"Priorité {item.priority}",
            f"{item.requested_amount} €",
            f"{item.approved_amount} €",
            f"{item.spent_amount} €",
            f"{item.remaining_amount} €"
        ]
        
        for col, value in enumerate(data, 1):
            cell = ws.cell(row=row, column=col, value=value)
            cell.border = border
            if col >= 4:  # Colonnes de montants
                cell.alignment = Alignment(horizontal='right')
    
    # Ligne de total
    row += 1
    ws.cell(row=row, column=1, value="TOTAL").font = Font(bold=True)
    ws.cell(row=row, column=4, value=f"{budget.total_requested} €").font = Font(bold=True)
    ws.cell(row=row, column=5, value=f"{budget.total_approved} €").font = Font(bold=True)
    ws.cell(row=row, column=6, value=f"{budget.spent_amount} €").font = Font(bold=True)
    ws.cell(row=row, column=7, value=f"{budget.remaining_amount} €").font = Font(bold=True)
    
    # Ajuster la largeur des colonnes
    for col in range(1, 8):
        ws.column_dimensions[get_column_letter(col)].width = 20
    
    # Préparer la réponse HTTP
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="budget_{budget.year}_{budget.entity}_{datetime.now().strftime("%Y%m%d")}.xlsx"'
    
    # Sauvegarder le fichier Excel dans la réponse
    wb.save(response)
    return response


@login_required
@role_required('admin', 'finance')
def budget_print_view(request, budget_id):
    """Vue d'impression pour un budget."""
    budget = get_object_or_404(Budget, id=budget_id)
    
    # Calculer les statistiques pour l'impression
    items_data = []
    for item in budget.items.all():
        items_data.append({
            'item': item,
            'spent_amount': item.spent_amount,
            'remaining_amount': item.remaining_amount,
            'utilization_percentage': item.utilization_percentage,
        })
    
    context = {
        'budget': budget,
        'items_data': items_data,
        'print_date': datetime.now(),
        'total_spent': budget.spent_amount,
        'total_remaining': budget.remaining_amount,
        'utilization_percentage': budget.utilization_percentage,
    }
    
    return render(request, 'finance/budget/print.html', context)


@login_required
@role_required('admin', 'finance')
def budget_list_export_excel(request):
    """Exporter la liste des budgets en Excel."""
    year = request.GET.get('year', date.today().year)
    status = request.GET.get('status', '')
    
    budgets = Budget.objects.filter(year=year)
    if status:
        budgets = budgets.filter(status=status)
    
    # Créer un nouveau classeur Excel
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Budgets {year}"
    
    # Styles
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    title_font = Font(bold=True, size=16)
    border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )
    
    # Titre
    ws.merge_cells('A1:I1')
    ws['A1'] = f"LISTE DES BUDGETS {year}"
    ws['A1'].font = title_font
    ws['A1'].alignment = Alignment(horizontal='center')
    
    # En-têtes
    row = 3
    headers = ['Nom', 'Entité', 'Statut', 'Montant Demandé', 'Montant Approuvé', 'Montant Dépensé', 'Restant', 'Utilisation %', 'Créé le']
    
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=row, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = border
        cell.alignment = Alignment(horizontal='center')
    
    # Données
    for budget in budgets:
        row += 1
        data = [
            budget.name,
            str(budget.entity),
            budget.get_status_display(),
            f"{budget.total_requested} €",
            f"{budget.total_approved} €",
            f"{budget.spent_amount} €",
            f"{budget.remaining_amount} €",
            f"{budget.utilization_percentage:.1f}%",
            budget.created_at.strftime('%d/%m/%Y')
        ]
        
        for col, value in enumerate(data, 1):
            cell = ws.cell(row=row, column=col, value=value)
            cell.border = border
            if col in [4, 5, 6, 7]:  # Colonnes de montants
                cell.alignment = Alignment(horizontal='right')
    
    # Ajuster la largeur des colonnes
    for col in range(1, 10):
        ws.column_dimensions[get_column_letter(col)].width = 15
    
    # Préparer la réponse HTTP
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="budgets_{year}_{datetime.now().strftime("%Y%m%d")}.xlsx"'
    
    wb.save(response)
    return response


@login_required
@role_required('admin', 'finance')
def transactions_export_excel(request):
    """Exporter les transactions financières en Excel."""
    # Filtres
    start_date = request.GET.get('start_date')
    end_date = request.GET.get('end_date')
    transaction_type = request.GET.get('type')
    status = request.GET.get('status')
    
    transactions = FinancialTransaction.objects.all()
    
    if start_date:
        transactions = transactions.filter(transaction_date__gte=start_date)
    if end_date:
        transactions = transactions.filter(transaction_date__lte=end_date)
    if transaction_type:
        transactions = transactions.filter(transaction_type=transaction_type)
    if status:
        transactions = transactions.filter(status=status)
    
    transactions = transactions.order_by('-transaction_date')
    
    # Créer le classeur Excel
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Transactions"
    
    # Styles
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
    title_font = Font(bold=True, size=16)
    border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )
    
    # Titre
    ws.merge_cells('A1:J1')
    ws['A1'] = "TRANSACTIONS FINANCIÈRES"
    ws['A1'].font = title_font
    ws['A1'].alignment = Alignment(horizontal='center')
    
    # Filtres appliqués
    row = 2
    if start_date or end_date:
        period = f"Période: {start_date or 'début'} - {end_date or 'fin'}"
        ws[f'A{row}'] = period
        row += 1
    
    # En-têtes
    row += 1
    headers = ['Référence', 'Date', 'Type', 'Montant', 'Méthode', 'Statut', 'Description', 'Catégorie', 'Membre', 'Enregistré par']
    
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=row, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = border
        cell.alignment = Alignment(horizontal='center')
    
    # Données
    total_income = Decimal('0.00')
    total_expense = Decimal('0.00')
    
    for transaction in transactions:
        row += 1
        data = [
            transaction.reference,
            transaction.transaction_date.strftime('%d/%m/%Y'),
            transaction.get_transaction_type_display(),
            f"{transaction.amount} €",
            transaction.get_payment_method_display(),
            transaction.get_status_display(),
            transaction.description,
            str(transaction.category) if transaction.category else '',
            str(transaction.member) if transaction.member else '',
            str(transaction.recorded_by) if transaction.recorded_by else ''
        ]
        
        for col, value in enumerate(data, 1):
            cell = ws.cell(row=row, column=col, value=value)
            cell.border = border
            if col == 4:  # Colonne montant
                cell.alignment = Alignment(horizontal='right')
        
        # Calculer les totaux
        if transaction.is_income:
            total_income += transaction.amount
        else:
            total_expense += transaction.amount
    
    # Totaux
    row += 2
    ws[f'A{row}'] = "TOTAUX"
    ws[f'A{row}'].font = Font(bold=True)
    
    row += 1
    ws[f'A{row}'] = "Total Entrées:"
    ws[f'B{row}'] = f"{total_income} €"
    ws[f'B{row}'].font = Font(bold=True, color="008000")
    
    row += 1
    ws[f'A{row}'] = "Total Sorties:"
    ws[f'B{row}'] = f"{total_expense} €"
    ws[f'B{row}'].font = Font(bold=True, color="FF0000")
    
    row += 1
    ws[f'A{row}'] = "Solde:"
    ws[f'B{row}'] = f"{total_income - total_expense} €"
    ws[f'B{row}'].font = Font(bold=True)
    
    # Ajuster la largeur des colonnes
    for col in range(1, 11):
        ws.column_dimensions[get_column_letter(col)].width = 15
    
    # Préparer la réponse HTTP
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="transactions_{datetime.now().strftime("%Y%m%d")}.xlsx"'
    
    wb.save(response)
    return response


# =============================================================================
# PRÉVISIONNEL BUDGÉTAIRE
# =============================================================================

MONTH_FIELDS = ForecastLine.MONTH_FIELDS
MONTH_LABELS = ['Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin',
                'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre']


def build_forecast_total_annotation(line_type):
    zero_total = Value(
        Decimal('0.00'),
        output_field=DecimalField(max_digits=14, decimal_places=2),
    )
    return ExpressionWrapper(
        Coalesce(Sum('lines__jan', filter=Q(lines__line_type=line_type)), zero_total) +
        Coalesce(Sum('lines__feb', filter=Q(lines__line_type=line_type)), zero_total) +
        Coalesce(Sum('lines__mar', filter=Q(lines__line_type=line_type)), zero_total) +
        Coalesce(Sum('lines__apr', filter=Q(lines__line_type=line_type)), zero_total) +
        Coalesce(Sum('lines__may', filter=Q(lines__line_type=line_type)), zero_total) +
        Coalesce(Sum('lines__jun', filter=Q(lines__line_type=line_type)), zero_total) +
        Coalesce(Sum('lines__jul', filter=Q(lines__line_type=line_type)), zero_total) +
        Coalesce(Sum('lines__aug', filter=Q(lines__line_type=line_type)), zero_total) +
        Coalesce(Sum('lines__sep', filter=Q(lines__line_type=line_type)), zero_total) +
        Coalesce(Sum('lines__oct', filter=Q(lines__line_type=line_type)), zero_total) +
        Coalesce(Sum('lines__nov', filter=Q(lines__line_type=line_type)), zero_total) +
        Coalesce(Sum('lines__dec', filter=Q(lines__line_type=line_type)), zero_total),
        output_field=DecimalField(max_digits=14, decimal_places=2),
    )


@login_required
@role_required('admin', 'finance')
def forecast_list(request):
    """Liste des prévisionnels."""
    income_total = build_forecast_total_annotation(ForecastLine.LineType.INCOME)
    expense_total = build_forecast_total_annotation(ForecastLine.LineType.EXPENSE)

    forecasts = BudgetForecast.objects.select_related('created_by').annotate(
        annotated_total_income=income_total,
        annotated_total_expense=expense_total,
        annotated_lines_count=Count('lines', distinct=True),
    ).annotate(
        annotated_net_forecast=ExpressionWrapper(
            F('annotated_total_income') - F('annotated_total_expense'),
            output_field=DecimalField(max_digits=14, decimal_places=2),
        )
    )
    
    year_filter = request.GET.get('year', '')
    if year_filter:
        forecasts = forecasts.filter(year=year_filter)
    
    forecasts = list(forecasts)
    years = list(BudgetForecast.objects.values_list('year', flat=True).distinct().order_by('-year'))
    latest_update = max((forecast.updated_at for forecast in forecasts), default=None)
    
    context = {
        'forecasts': forecasts,
        'years': years,
        'current_year': date.today().year,
        'year_filter': year_filter,
        'forecast_count': len(forecasts),
        'year_count': len(years),
        'latest_update': latest_update,
    }
    return render(request, 'finance/forecast/list.html', context)


@login_required
@role_required('admin', 'finance')
def forecast_create(request):
    """Créer un nouveau prévisionnel."""
    from .models import FinanceCategory
    
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        year = request.POST.get('year')
        scenario = request.POST.get('scenario', 'realiste')
        description = request.POST.get('description', '').strip()
        
        if not name or not year:
            messages.error(request, "Le nom et l'année sont obligatoires.")
            return redirect('finance:forecast_create')
        
        year = int(year)
        
        if BudgetForecast.objects.filter(year=year, scenario=scenario).exists():
            messages.error(request, f"Un prévisionnel {BudgetForecast.Scenario(scenario).label} existe déjà pour {year}.")
            return redirect('finance:forecast_create')
        
        forecast = BudgetForecast.objects.create(
            name=name,
            year=year,
            scenario=scenario,
            description=description,
            created_by=request.user,
        )
        
        # Créer les lignes à partir du POST (lignes dynamiques)
        line_index = 0
        while True:
            label = request.POST.get(f'line_{line_index}_label', '').strip()
            if not label:
                break
            
            line_type = request.POST.get(f'line_{line_index}_type', 'expense')
            cat_id = request.POST.get(f'line_{line_index}_category', '')
            
            line_data = {
                'forecast': forecast,
                'label': label,
                'line_type': line_type,
                'category_id': int(cat_id) if cat_id else None,
            }
            for i, mf in enumerate(MONTH_FIELDS):
                val = request.POST.get(f'line_{line_index}_{mf}', '0')
                try:
                    line_data[mf] = Decimal(val.replace(',', '.') or '0')
                except Exception:
                    line_data[mf] = Decimal('0')
            
            ForecastLine.objects.create(**line_data)
            line_index += 1
        
        messages.success(request, f"Prévisionnel « {name} » créé avec {line_index} lignes.")
        return redirect('finance:forecast_detail', forecast_id=forecast.pk)
    
    categories = FinanceCategory.objects.filter(is_active=True).order_by('name')
    
    context = {
        'current_year': date.today().year,
        'scenarios': BudgetForecast.Scenario.choices,
        'categories': categories,
        'month_labels': MONTH_LABELS,
        'month_fields': MONTH_FIELDS,
    }
    return render(request, 'finance/forecast/create.html', context)


@login_required
@role_required('admin', 'finance')
def forecast_detail(request, forecast_id):
    """Détail d'un prévisionnel avec comparaison au réalisé."""
    forecast = get_object_or_404(BudgetForecast, pk=forecast_id)
    actual_account_balance = TransactionService.get_dashboard_stats(year=forecast.year)['closing_balance']
    
    income_lines = forecast.lines.filter(line_type='income')
    expense_lines = forecast.lines.filter(line_type='expense')
    
    # Calcul réalisé par mois
    actuals_by_month = {}
    for month_num in range(1, 13):
        income_actual = FinancialTransaction.objects.filter(
            transaction_date__year=forecast.year,
            transaction_date__month=month_num,
            status='valide',
            transaction_type__in=['don', 'dime', 'offrande'],
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
        
        expense_actual = FinancialTransaction.objects.filter(
            transaction_date__year=forecast.year,
            transaction_date__month=month_num,
            status='valide',
            transaction_type='depense',
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
        
        actuals_by_month[month_num] = {
            'income': income_actual,
            'expense': expense_actual,
            'net': income_actual - expense_actual,
        }
    
    # Totaux prévisionnels par mois
    forecast_by_month = []
    for i, (mf, label) in enumerate(zip(MONTH_FIELDS, MONTH_LABELS), 1):
        inc_prev = sum(getattr(l, mf) for l in income_lines)
        exp_prev = sum(getattr(l, mf) for l in expense_lines)
        actual = actuals_by_month.get(i, {})
        inc_real = actual.get('income', Decimal('0.00'))
        exp_real = actual.get('expense', Decimal('0.00'))
        
        forecast_by_month.append({
            'month': label,
            'month_short': label[:3],
            'income_forecast': inc_prev,
            'expense_forecast': exp_prev,
            'net_forecast': inc_prev - exp_prev,
            'income_actual': inc_real,
            'expense_actual': exp_real,
            'net_actual': inc_real - exp_real,
            'income_variance': inc_real - inc_prev,
            'expense_variance': exp_real - exp_prev,
        })
    
    # Totaux annuels
    total_income_forecast = sum(m['income_forecast'] for m in forecast_by_month)
    total_expense_forecast = sum(m['expense_forecast'] for m in forecast_by_month)
    total_income_actual = sum(m['income_actual'] for m in forecast_by_month)
    total_expense_actual = sum(m['expense_actual'] for m in forecast_by_month)
    
    # Données pour graphique Chart.js
    import json
    chart_data = json.dumps({
        'labels': [m['month_short'] for m in forecast_by_month],
        'income_forecast': [float(m['income_forecast']) for m in forecast_by_month],
        'expense_forecast': [float(m['expense_forecast']) for m in forecast_by_month],
        'income_actual': [float(m['income_actual']) for m in forecast_by_month],
        'expense_actual': [float(m['expense_actual']) for m in forecast_by_month],
    })
    
    context = {
        'forecast': forecast,
        'income_lines': income_lines,
        'expense_lines': expense_lines,
        'forecast_by_month': forecast_by_month,
        'month_labels': MONTH_LABELS,
        'month_fields': MONTH_FIELDS,
        'total_income_forecast': total_income_forecast,
        'total_expense_forecast': total_expense_forecast,
        'total_income_actual': total_income_actual,
        'total_expense_actual': total_expense_actual,
        'net_forecast': total_income_forecast - total_expense_forecast,
        'net_actual': total_income_actual - total_expense_actual,
        'actual_account_balance': actual_account_balance,
        'chart_data': chart_data,
    }
    return render(request, 'finance/forecast/detail.html', context)


@login_required
@role_required('admin', 'finance')
def forecast_edit(request, forecast_id):
    """Modifier un prévisionnel existant."""
    from .models import FinanceCategory
    
    forecast = get_object_or_404(BudgetForecast, pk=forecast_id)
    
    if request.method == 'POST':
        name = request.POST.get('name', forecast.name).strip()
        year_raw = request.POST.get('year', '').strip()
        description = request.POST.get('description', '').strip()

        if not name or not year_raw:
            messages.error(request, "Le nom et l'année sont obligatoires.")
            return redirect('finance:forecast_edit', forecast_id=forecast.pk)

        try:
            year = int(year_raw)
        except (TypeError, ValueError):
            messages.error(request, "L'année doit etre un nombre valide.")
            return redirect('finance:forecast_edit', forecast_id=forecast.pk)

        duplicate_exists = BudgetForecast.objects.filter(
            year=year,
            scenario=forecast.scenario,
        ).exclude(pk=forecast.pk).exists()
        if duplicate_exists:
            messages.error(
                request,
                f"Un prévisionnel {forecast.get_scenario_display()} existe déjà pour {year}.",
            )
            return redirect('finance:forecast_edit', forecast_id=forecast.pk)

        forecast.name = name
        forecast.year = year
        forecast.description = description
        forecast.save()
        
        # Supprimer les anciennes lignes et recréer
        forecast.lines.all().delete()
        
        line_index = 0
        while True:
            label = request.POST.get(f'line_{line_index}_label', '').strip()
            if not label:
                break
            
            line_type = request.POST.get(f'line_{line_index}_type', 'expense')
            cat_id = request.POST.get(f'line_{line_index}_category', '')
            
            line_data = {
                'forecast': forecast,
                'label': label,
                'line_type': line_type,
                'category_id': int(cat_id) if cat_id else None,
            }
            for mf in MONTH_FIELDS:
                val = request.POST.get(f'line_{line_index}_{mf}', '0')
                try:
                    line_data[mf] = Decimal(val.replace(',', '.') or '0')
                except Exception:
                    line_data[mf] = Decimal('0')
            
            ForecastLine.objects.create(**line_data)
            line_index += 1
        
        messages.success(request, "Prévisionnel mis à jour.")
        return redirect('finance:forecast_detail', forecast_id=forecast.pk)
    
    categories = FinanceCategory.objects.filter(is_active=True).order_by('name')
    existing_lines = list(forecast.lines.all().values())
    
    # Préparer les lignes pour le JS
    import json
    lines_json = json.dumps([
        {
            'label': line['label'],
            'line_type': line['line_type'],
            'category_id': line['category_id'] or '',
            **{mf: str(line[mf]) for mf in MONTH_FIELDS},
        }
        for line in existing_lines
    ])
    
    context = {
        'forecast': forecast,
        'categories': categories,
        'month_labels': MONTH_LABELS,
        'month_fields': MONTH_FIELDS,
        'lines_json': lines_json,
    }
    return render(request, 'finance/forecast/edit.html', context)


@login_required
@role_required('admin', 'finance')
def forecast_delete(request, forecast_id):
    """Supprimer un prévisionnel."""
    forecast = get_object_or_404(BudgetForecast, pk=forecast_id)
    
    if request.method == 'POST':
        name = forecast.name
        forecast.delete()
        messages.success(request, f"Prévisionnel « {name} » supprimé.")
        return redirect('finance:forecast_list')
    
    return render(request, 'finance/forecast/delete_confirm.html', {'forecast': forecast})


@login_required
@role_required('admin', 'finance')
def forecast_export_excel(request, forecast_id):
    """Export Excel du prévisionnel avec comparaison réalisé."""
    from django.http import HttpResponse
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter
    
    forecast = get_object_or_404(BudgetForecast, pk=forecast_id)
    
    wb = Workbook()
    ws = wb.active
    ws.title = f"Prévisionnel {forecast.year}"
    
    # Styles
    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_fill = PatternFill(start_color="0F2557", end_color="0F2557", fill_type="solid")
    income_fill = PatternFill(start_color="E8F5E9", end_color="E8F5E9", fill_type="solid")
    expense_fill = PatternFill(start_color="FFEBEE", end_color="FFEBEE", fill_type="solid")
    total_font = Font(bold=True, size=11)
    border = Border(
        left=Side(style='thin'), right=Side(style='thin'),
        top=Side(style='thin'), bottom=Side(style='thin')
    )
    
    # Titre
    ws.merge_cells('A1:N1')
    ws['A1'] = f"PRÉVISIONNEL {forecast.year} — {forecast.get_scenario_display()}"
    ws['A1'].font = Font(bold=True, size=14, color="0F2557")
    ws['A1'].alignment = Alignment(horizontal='center')
    
    ws.merge_cells('A2:N2')
    ws['A2'] = forecast.name
    ws['A2'].font = Font(size=11, italic=True)
    ws['A2'].alignment = Alignment(horizontal='center')
    
    # En-têtes
    row = 4
    headers = ['Libellé', 'Type'] + MONTH_LABELS + ['TOTAL']
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=row, column=col, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = border
        cell.alignment = Alignment(horizontal='center')
    
    # Lignes de recettes
    row += 1
    ws.cell(row=row, column=1, value="═══ RECETTES ═══").font = Font(bold=True, color="2E7D32")
    row += 1
    
    for line in forecast.lines.filter(line_type='income'):
        ws.cell(row=row, column=1, value=line.label).border = border
        ws.cell(row=row, column=2, value='Recette').border = border
        total = Decimal('0')
        for i, mf in enumerate(MONTH_FIELDS):
            val = getattr(line, mf)
            cell = ws.cell(row=row, column=3 + i, value=float(val))
            cell.number_format = '#,##0.00'
            cell.fill = income_fill
            cell.border = border
            total += val
        cell = ws.cell(row=row, column=15, value=float(total))
        cell.font = total_font
        cell.number_format = '#,##0.00'
        cell.border = border
        row += 1
    
    # Lignes de dépenses
    ws.cell(row=row, column=1, value="═══ DÉPENSES ═══").font = Font(bold=True, color="C62828")
    row += 1
    
    for line in forecast.lines.filter(line_type='expense'):
        ws.cell(row=row, column=1, value=line.label).border = border
        ws.cell(row=row, column=2, value='Dépense').border = border
        total = Decimal('0')
        for i, mf in enumerate(MONTH_FIELDS):
            val = getattr(line, mf)
            cell = ws.cell(row=row, column=3 + i, value=float(val))
            cell.number_format = '#,##0.00'
            cell.fill = expense_fill
            cell.border = border
            total += val
        cell = ws.cell(row=row, column=15, value=float(total))
        cell.font = total_font
        cell.number_format = '#,##0.00'
        cell.border = border
        row += 1
    
    # Totaux
    row += 1
    ws.cell(row=row, column=1, value="TOTAL RECETTES").font = Font(bold=True, color="2E7D32", size=11)
    for i in range(12):
        val = sum(
            getattr(l, MONTH_FIELDS[i])
            for l in forecast.lines.filter(line_type='income')
        )
        cell = ws.cell(row=row, column=3 + i, value=float(val))
        cell.font = Font(bold=True, color="2E7D32")
        cell.number_format = '#,##0.00'
    ws.cell(row=row, column=15, value=float(forecast.total_income_forecast)).font = Font(bold=True, color="2E7D32", size=12)
    
    row += 1
    ws.cell(row=row, column=1, value="TOTAL DÉPENSES").font = Font(bold=True, color="C62828", size=11)
    for i in range(12):
        val = sum(
            getattr(l, MONTH_FIELDS[i])
            for l in forecast.lines.filter(line_type='expense')
        )
        cell = ws.cell(row=row, column=3 + i, value=float(val))
        cell.font = Font(bold=True, color="C62828")
        cell.number_format = '#,##0.00'
    ws.cell(row=row, column=15, value=float(forecast.total_expense_forecast)).font = Font(bold=True, color="C62828", size=12)
    
    row += 1
    ws.cell(row=row, column=1, value="SOLDE NET").font = Font(bold=True, size=12)
    ws.cell(row=row, column=15, value=float(forecast.net_forecast)).font = Font(bold=True, size=12)
    
    # Largeurs colonnes
    ws.column_dimensions['A'].width = 30
    ws.column_dimensions['B'].width = 10
    for col in range(3, 16):
        ws.column_dimensions[get_column_letter(col)].width = 13
    
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="previsionnel_{forecast.year}_{forecast.scenario}.xlsx"'
    wb.save(response)
    return response


# ============================================================================
# VUES DE SYNTHÈSE (présentation AG / petit écran)
# ============================================================================

def _build_forecast_summary(forecast):
    """Calcule les données de synthèse pour un prévisionnel donné."""
    actual_account_balance = TransactionService.get_dashboard_stats(year=forecast.year)['closing_balance']
    income_lines = list(forecast.lines.filter(line_type='income'))
    expense_lines = list(forecast.lines.filter(line_type='expense'))

    def _row(line):
        months = [getattr(line, mf) for mf in MONTH_FIELDS]
        return {'label': line.label, 'total': line.amount, 'months': months}

    income_rows = sorted(
        [_row(l) for l in income_lines],
        key=lambda r: r['total'], reverse=True,
    )
    expense_rows = sorted(
        [_row(l) for l in expense_lines],
        key=lambda r: r['total'], reverse=True,
    )

    total_income = sum(r['total'] for r in income_rows)
    total_expense = sum(r['total'] for r in expense_rows)

    actuals_income = FinancialTransaction.objects.filter(
        transaction_date__year=forecast.year,
        status='valide',
        transaction_type__in=['don', 'dime', 'offrande'],
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
    actuals_expense = FinancialTransaction.objects.filter(
        transaction_date__year=forecast.year,
        status='valide',
        transaction_type='depense',
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')

    monthly = []
    for mf, label in zip(MONTH_FIELDS, MONTH_LABELS):
        inc = sum(getattr(l, mf) for l in income_lines)
        exp = sum(getattr(l, mf) for l in expense_lines)
        monthly.append({
            'label': label,
            'short': label[:3],
            'income': inc,
            'expense': exp,
            'net': inc - exp,
        })

    return {
        'forecast': forecast,
        'income_rows': income_rows,
        'expense_rows': expense_rows,
        'total_income': total_income,
        'total_expense': total_expense,
        'net': total_income - total_expense,
        'actuals_income': actuals_income,
        'actuals_expense': actuals_expense,
        'actuals_net': actuals_income - actuals_expense,
        'actual_account_balance': actual_account_balance,
        'monthly': monthly,
        'month_labels_short': [l[:3] for l in MONTH_LABELS],
        'income_month_totals': [m['income'] for m in monthly],
        'expense_month_totals': [m['expense'] for m in monthly],
    }


@login_required
@role_required('admin', 'finance')
def forecast_summary_income(request, forecast_id):
    """Page de synthèse des recettes (présentation AG)."""
    forecast = get_object_or_404(BudgetForecast, pk=forecast_id)
    context = _build_forecast_summary(forecast)
    return render(request, 'finance/forecast/summary_income.html', context)


@login_required
@role_required('admin', 'finance')
def forecast_summary_expense(request, forecast_id):
    """Page de synthèse des dépenses (présentation AG)."""
    forecast = get_object_or_404(BudgetForecast, pk=forecast_id)
    context = _build_forecast_summary(forecast)
    return render(request, 'finance/forecast/summary_expense.html', context)


@login_required
@role_required('admin', 'finance')
def forecast_summary_result(request, forecast_id):
    """Page de synthèse du résultat (présentation AG)."""
    forecast = get_object_or_404(BudgetForecast, pk=forecast_id)
    context = _build_forecast_summary(forecast)
    return render(request, 'finance/forecast/summary_result.html', context)