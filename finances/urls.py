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
]
