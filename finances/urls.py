from django.urls import path
from . import views as views

app_name = "finances"

urlpatterns = [
    # Dashboard, Simulador Público e Cotações (Pessoa 4)
    path("dashboard/", views.DashboardView.as_view(), name="dashboard"),
    path("simulador/", views.SimulatorView.as_view(), name="simulator"),
    path("cotacoes/", views.CurrencyQuoteView.as_view(), name="currency_quotes"),

    # Transações, Contas e Categorias
    path("transacoes/", views.TransactionListView.as_view(), name="transaction_list"),
    path("extrato/pdf/", views.ExportStatementPDFView.as_view(), name="statement_pdf"),
    path("transacoes/nova/", views.TransactionCreateView.as_view(), name="transaction_create"),
    path("transacoes/<int:pk>/editar/", views.TransactionUpdateView.as_view(), name="transaction_update"),
    path("transacoes/<int:pk>/excluir/", views.TransactionDeleteView.as_view(), name="transaction_delete"),
    path("contas/", views.AccountListView.as_view(), name="account_list"),
    path("contas/nova/", views.AccountCreateView.as_view(), name="account_create"),
    path("contas/<int:pk>/editar/", views.AccountUpdateView.as_view(), name="account_update"),
    path("contas/<int:pk>/excluir/", views.AccountDeleteView.as_view(), name="account_delete"),
    path("categorias/", views.CategoryListView.as_view(), name="category_list"),
    path("categorias/nova/", views.CategoryCreateView.as_view(), name="category_create"),
    path("categorias/<int:pk>/editar/", views.CategoryUpdateView.as_view(), name="category_update"),
    path("categorias/<int:pk>/excluir/", views.CategoryDeleteView.as_view(), name="category_delete"),

    # Orçamentos e Recorrências
    path("orcamentos/", views.BudgetListView.as_view(), name="budget_list"),
    path("orcamentos/novo/", views.BudgetCreateView.as_view(), name="budget_create"),
    path("orcamentos/<int:pk>/excluir/", views.BudgetDeleteView.as_view(), name="budget_delete"),
    path("recorrencias/", views.RecurringListView.as_view(), name="recurring_list"),
    path("recorrencias/nova/", views.RecurringCreateView.as_view(), name="recurring_create"),
    path("recorrencias/<int:pk>/excluir/", views.RecurringDeleteView.as_view(), name="recurring_delete"),

    # Metas financeiras
    path("metas/", views.GoalListView.as_view(), name="goal_list"),
    path("metas/nova/", views.GoalCreateView.as_view(), name="goal_create"),
    path("metas/<int:pk>/aportar/", views.GoalDepositView.as_view(), name="goal_deposit"),
    path("metas/<int:pk>/excluir/", views.GoalDeleteView.as_view(), name="goal_delete"),

    # Cartões e Faturas
    path("cartoes/", views.CreditCardListView.as_view(), name="card_list"),
    path("cartoes/novo/", views.CreditCardCreateView.as_view(), name="card_create"),
    path("cartoes/<int:pk>/excluir/", views.CreditCardDeleteView.as_view(), name="card_delete"),
    path("cartoes/<int:pk>/faturas/", views.InvoiceListView.as_view(), name="invoice_list"),
    path("cartoes/<int:pk>/faturas/nova/", views.InvoiceCreateView.as_view(), name="invoice_create"),
    path("faturas/<int:pk>/pagar/", views.PayInvoiceView.as_view(), name="invoice_pay"),
]
