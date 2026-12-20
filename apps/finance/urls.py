"""URLs pour le module Finance."""

from django.urls import path
from . import views
from . import budget_views
from . import security_views as sv

app_name = 'finance'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('dashboard/chart-data/', views.dashboard_chart_data, name='dashboard_chart_data'),
    path('comparison/', views.yearly_comparison, name='yearly_comparison'),
    path('transactions/', views.transaction_list, name='transaction_list'),
    path('transactions/create/', views.transaction_create, name='transaction_create'),
    path('transactions/<int:pk>/', views.transaction_detail, name='transaction_detail'),
    path('transactions/<int:pk>/receipt-pdf/', views.transaction_receipt_pdf, name='transaction_receipt_pdf'),
    path('transactions/<int:pk>/validate/', sv.transaction_validate, name='transaction_validate'),
    path('proofs/<int:pk>/upload/', sv.proof_upload, name='proof_upload'),
    path('budget/', views.budget_overview, name='budget_overview'),
    path('reports/', views.reports, name='reports'),
    path('import/excel/', sv.finance_import_excel, name='import_excel'),
    path('import/excel/template/', views.finance_import_excel_template, name='import_excel_template'),

    # Reçus fiscaux
    path('tax-receipts/', views.tax_receipt_list, name='tax_receipt_list'),
    path('tax-receipts/create/', views.tax_receipt_create, name='tax_receipt_create'),
    path('tax-receipts/<int:pk>/', views.tax_receipt_detail, name='tax_receipt_detail'),
    path('tax-receipts/<int:pk>/pdf/', sv.tax_receipt_pdf, name='tax_receipt_pdf'),
    path('tax-receipts/<int:pk>/send/', sv.tax_receipt_send, name='tax_receipt_send'),
    path('tax-receipts/bulk-generate/', sv.tax_receipt_bulk_generate, name='tax_receipt_bulk_generate'),
    path('tax-receipts/bulk-send/', sv.tax_receipt_bulk_send, name='tax_receipt_bulk_send'),

    # Reçus de don (formulaire libre)
    path('donation-receipts/create/', views.donation_receipt_create, name='donation_receipt_create'),
    path('donation-receipts/member-info/<int:pk>/', views.member_info_api, name='member_info_api'),

    # Système de budget
    path('budgets/', budget_views.budget_dashboard, name='budget_dashboard'),
    path('budgets/list/', budget_views.budget_list, name='budget_list'),
    path('budgets/create/', budget_views.budget_create, name='budget_create'),
    path('budgets/<int:budget_id>/', budget_views.budget_detail, name='budget_detail'),
    path('budgets/<int:budget_id>/approve-detailed/', sv.budget_approve_detailed, name='budget_approve_detailed'),
    path('budgets/<int:budget_id>/submit/', sv.budget_submit, name='budget_submit'),
    path('budgets/<int:budget_id>/edit/', budget_views.budget_edit, name='budget_edit'),
    path('budgets/<int:budget_id>/delete/', budget_views.budget_delete, name='budget_delete'),

    # Catégories de budget
    path('budget-categories/', views.budget_category_list, name='budget_category_list'),
    path('budget-categories/create/', views.budget_category_create, name='budget_category_create'),
    path('budget-categories/<int:pk>/edit/', views.budget_category_update, name='budget_category_update'),
    path('budget-categories/<int:pk>/delete/', views.budget_category_delete, name='budget_category_delete'),

    # Catégories financières
    path('categories/', views.finance_category_list, name='finance_category_list'),
    path('categories/create/', views.finance_category_create, name='finance_category_create'),
    path('categories/<int:pk>/edit/', views.finance_category_update, name='finance_category_update'),
    path('categories/<int:pk>/delete/', views.finance_category_delete, name='finance_category_delete'),

    # Export et impression des budgets
    path('budgets/<int:budget_id>/export-excel/', budget_views.budget_export_excel, name='budget_export_excel'),
    path('budgets/<int:budget_id>/print/', budget_views.budget_print_view, name='budget_print'),
    path('budgets/export-list/', budget_views.budget_list_export_excel, name='budget_list_export_excel'),

    # Export des transactions
    path('transactions/export-excel/', budget_views.transactions_export_excel, name='transactions_export_excel'),

    # Demandes de budget
    path('budget-requests/', budget_views.budget_request_list, name='budget_request_list'),
    path('budget-requests/create/', budget_views.budget_request_create, name='budget_request_create'),
    path('budget-requests/<int:request_id>/', budget_views.budget_request_detail, name='budget_request_detail'),
    path('budget-requests/<int:request_id>/review/', budget_views.budget_request_review, name='budget_request_review'),

    # Justificatifs avec OCR
    path('receipts/', views.receipt_proof_list, name='receipt_proof_list'),
    path('receipts/upload/', views.receipt_proof_upload, name='receipt_proof_upload'),
    path('receipts/<int:pk>/process-ocr/', sv.receipt_process_ocr, name='receipt_process_ocr'),
    path('receipts/batch-retry-ocr/', sv.batch_retry_ocr, name='batch_retry_ocr'),

    # API endpoints pour OCR
    path('api/receipts/<int:pk>/ocr-status/', views.receipt_ocr_status_api, name='receipt_ocr_status_api'),
    path('api/receipts/batch-ocr-status/', views.batch_ocr_status_api, name='batch_ocr_status_api'),

    # Prévisionnel budgétaire
    path('forecasts/', budget_views.forecast_list, name='forecast_list'),

    # Dons en ligne
    path('online-donations/', views.online_donation_list, name='online_donation_list'),

    # Récapitulatif annuel par membre
    path('member-summary/', views.member_annual_summary, name='member_annual_summary'),
    path('member-summary/<int:member_id>/', views.member_donation_detail, name='member_donation_detail'),
    path('member-summary/<int:member_id>/pdf/', views.member_donation_detail_pdf, name='member_donation_detail_pdf'),

    path('forecasts/create/', budget_views.forecast_create, name='forecast_create'),
    path('forecasts/<int:forecast_id>/', budget_views.forecast_detail, name='forecast_detail'),
    path('forecasts/<int:forecast_id>/edit/', budget_views.forecast_edit, name='forecast_edit'),
    path('forecasts/<int:forecast_id>/delete/', budget_views.forecast_delete, name='forecast_delete'),
    path('forecasts/<int:forecast_id>/export-excel/', budget_views.forecast_export_excel, name='forecast_export_excel'),
    path('forecasts/<int:forecast_id>/summary/income/', budget_views.forecast_summary_income, name='forecast_summary_income'),
    path('forecasts/<int:forecast_id>/summary/expense/', budget_views.forecast_summary_expense, name='forecast_summary_expense'),
    path('forecasts/<int:forecast_id>/summary/result/', budget_views.forecast_summary_result, name='forecast_summary_result'),
]
