from datetime import date
from decimal import Decimal

from django import forms
from django.db.models import Sum

from users.models import Profile
from .models import (
    Account, Budget, Category, CreditCard, FinancialGoal, Invoice, RecurringTransaction, Transaction,
)


class BootstrapFormMixin:
    def _apply_bootstrap_classes(self):
        for name, field in self.fields.items():
            widget = field.widget
            if isinstance(widget, (forms.Select, forms.SelectMultiple)):
                widget.attrs.setdefault("class", "form-select")
            elif isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "form-check-input")
            else:
                widget.attrs.setdefault("class", "form-control")


class TransactionForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Transaction
        fields = ["description", "value", "date", "account", "category", "responsible"]
        widgets = {
            "description": forms.TextInput(attrs={"placeholder": "Ex: Supermercado, Salário mensal..."}),
            "value": forms.NumberInput(attrs={"placeholder": "0,00", "step": "0.01"}),
            "date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = Account.objects.filter(workspace=workspace)
        self.fields["category"].queryset = Category.objects.filter(workspace=workspace).order_by("name")
        self.fields["responsible"].queryset = Profile.objects.filter(memberships__workspace=workspace).distinct()
        self._apply_bootstrap_classes()

    def clean(self):
        cleaned = super().clean()
        categoria = cleaned.get("category")
        if categoria:
            self.instance.type = categoria.type
        return cleaned


class TransactionFilterForm(BootstrapFormMixin, forms.Form):
    """Filtros do extrato (enviados via GET, todos opcionais)."""
    TYPE_CHOICES = [("", "Todos os tipos"), ("R", "Receita"), ("D", "Despesa")]

    start_date = forms.DateField(
        label="De", required=False,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    end_date = forms.DateField(
        label="Até", required=False,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    account = forms.ModelChoiceField(label="Conta", required=False, queryset=Account.objects.none(), empty_label="Todas as contas")
    category = forms.ModelChoiceField(label="Categoria", required=False, queryset=Category.objects.none(), empty_label="Todas as categorias")
    type = forms.ChoiceField(label="Tipo", required=False, choices=TYPE_CHOICES)

    def __init__(self, *args, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Isolamento multi-tenant: só oferece contas/categorias do workspace ativo
        self.fields["account"].queryset = Account.objects.filter(workspace=workspace)
        self.fields["category"].queryset = Category.objects.filter(workspace=workspace)
        self._apply_bootstrap_classes()

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        if start and end and start > end:
            raise forms.ValidationError("A data inicial não pode ser posterior à data final.")
        return cleaned


class AccountForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Account
        fields = ["name", "type", "initial_balance"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Ex: Nubank, Itaú, Carteira..."}),
            "initial_balance": forms.NumberInput(attrs={"placeholder": "0,00", "step": "0.01"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()


class CategoryForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Category
        fields = ["name", "type"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Ex: Alimentação, Moradia, Freelance..."}),
        }

    def __init__(self, *args, with_budget=False, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._workspace = workspace
        self._gasto_mes = None
        if with_budget:
            self.fields["budget_limit"] = forms.DecimalField(
                label="Orçamento do mês (R$)",
                required=False,
                max_digits=12,
                decimal_places=2,
                min_value=Decimal("0.01"),
                error_messages={"min_value": "O valor deve ser maior que zero."},
                help_text="Opcional. Deixe em branco para não criar orçamento.",
                widget=forms.NumberInput(attrs={"placeholder": "Ex: 500.00", "step": "0.01"}),
            )
            self.fields["budget_month"] = forms.DateField(
                label="Mês de referência do orçamento",
                required=False,
                input_formats=["%Y-%m"],
                widget=forms.DateInput(attrs={"type": "month"}, format="%Y-%m"),
                error_messages={"invalid": "Informe o mês no formato AAAA-MM."},
                help_text="Mês ao qual o orçamento se aplica.",
            )
            hoje = date.today().replace(day=1)
            self.fields["budget_month"].initial = hoje
            if self.instance and self.instance.pk and workspace is not None:
                orcamento = Budget.objects.filter(
                    workspace=workspace,
                    category=self.instance,
                    reference_month__year=hoje.year,
                    reference_month__month=hoje.month,
                ).first()
                self._gasto_mes = (
                    Transaction.objects.filter(
                        account__workspace=workspace,
                        category=self.instance,
                        type="D",
                        date__year=hoje.year,
                        date__month=hoje.month,
                    ).aggregate(total=Sum("value"))["total"]
                    or Decimal("0.00")
                )
                if orcamento:
                    self.initial["budget_limit"] = orcamento.limit_value
                    self.initial["budget_month"] = orcamento.reference_month
                if self._gasto_mes > 0:
                    self.fields["budget_limit"].help_text = (
                        f"Opcional. Já gasto neste mês: R$ {self._gasto_mes:.2f}."
                    )
        self._apply_bootstrap_classes()

    def clean(self):
        cleaned = super().clean()
        nome = (cleaned.get("name") or "").strip()
        if nome:
            cleaned["name"] = nome
            if self._workspace is not None:
                duplicada = Category.objects.filter(
                    workspace=self._workspace,
                    name__iexact=nome,
                ).exclude(pk=self.instance.pk).exists()
                if duplicada:
                    self.add_error("name", "Já existe uma categoria com este nome neste espaço.")

        limite = cleaned.get("budget_limit")
        mes = cleaned.get("budget_month")
        if "budget_limit" in self.fields:
            if cleaned.get("type") != "D":
                # Categoria de receita não usa orçamento; ignora o valor para
                # permitir alternar tipo na tela sem perder o preenchimento.
                cleaned["budget_limit"] = None
                cleaned["budget_month"] = None
            else:
                if limite is not None and not mes:
                    self.add_error("budget_month", "Informe o mês de referência do orçamento.")
                if mes:
                    mes = mes.replace(day=1)
                    cleaned["budget_month"] = mes
                if limite is not None and mes and self.instance and self.instance.pk and self._gasto_mes is not None:
                    hoje = date.today()
                    if mes.year == hoje.year and mes.month == hoje.month and limite < self._gasto_mes:
                        raise forms.ValidationError(
                            f"O orçamento não pode ser menor do que já foi gasto neste mês (R$ {self._gasto_mes:.2f})."
                        )
        return cleaned


# Formulário do Simulador Público (Regra 50/30/20)
class SimulatorForm(forms.Form):
    monthly_income = forms.DecimalField(
        label="Renda Mensal Líquida (R$)",
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "Ex: 5000.00", "step": "0.01"}),
    )
    housing_expense = forms.DecimalField(
        label="Moradia (Aluguel, luz, água, internet)",
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.00"),
        required=False,
        initial=Decimal("0.00"),
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "0.00", "step": "0.01"}),
    )
    food_expense = forms.DecimalField(
        label="Alimentação (Mercado, feira)",
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.00"),
        required=False,
        initial=Decimal("0.00"),
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "0.00", "step": "0.01"}),
    )
    transport_expense = forms.DecimalField(
        label="Transporte (Combustível, ônibus, Uber)",
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.00"),
        required=False,
        initial=Decimal("0.00"),
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "0.00", "step": "0.01"}),
    )
    leisure_expense = forms.DecimalField(
        label="Lazer (Restaurantes, passeios, streaming)",
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.00"),
        required=False,
        initial=Decimal("0.00"),
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "0.00", "step": "0.01"}),
    )
    other_expenses = forms.DecimalField(
        label="Outros gastos (Compras, assinaturas diversas)",
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.00"),
        required=False,
        initial=Decimal("0.00"),
        widget=forms.NumberInput(attrs={"class": "form-control", "placeholder": "0.00", "step": "0.01"}),
    )

    def clean(self):
        cleaned_data = super().clean()
        campos_despesa = [
            "housing_expense",
            "food_expense",
            "transport_expense",
            "leisure_expense",
            "other_expenses",
        ]
        for campo in campos_despesa:
            if cleaned_data.get(campo) is None:
                cleaned_data[campo] = Decimal("0.00")
        return cleaned_data


class BudgetForm(BootstrapFormMixin, forms.ModelForm):
    """Orçamento mensal por categoria de despesa do workspace ativo."""
    reference_month = forms.DateField(
        label="Mês de referência",
        input_formats=["%Y-%m"],
        widget=forms.DateInput(attrs={"type": "month"}, format="%Y-%m"),
        error_messages={"invalid": "Informe o mês no formato AAAA-MM."},
    )

    class Meta:
        model = Budget
        fields = ["category", "limit_value", "reference_month"]
        widgets = {
            "limit_value": forms.NumberInput(attrs={"placeholder": "0,00", "step": "0.01"}),
        }

    def __init__(self, *args, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.workspace = workspace
        self.instance.workspace = workspace
        # Isolamento: só categorias de despesa do workspace ativo
        self.fields["category"].queryset = Category.objects.filter(workspace=workspace, type="D")
        self._apply_bootstrap_classes()

    def clean(self):
        cleaned = super().clean()
        category, month = cleaned.get("category"), cleaned.get("reference_month")
        if category and month:
            month = month.replace(day=1)
            cleaned["reference_month"] = month
            exists = Budget.objects.filter(
                workspace=self.workspace, category=category,
                reference_month__year=month.year, reference_month__month=month.month,
            ).exclude(pk=self.instance.pk).exists()
            if exists:
                raise forms.ValidationError("Já existe um orçamento para esta categoria neste mês.")
        return cleaned


class RecurringTransactionForm(BootstrapFormMixin, forms.ModelForm):
    """Transação recorrente (lançamento mensal fixo) do workspace ativo."""

    class Meta:
        model = RecurringTransaction
        fields = ["description", "type", "value", "due_day", "account", "category"]
        widgets = {
            "description": forms.TextInput(attrs={"placeholder": "Ex: Aluguel, Internet, Salário..."}),
            "value": forms.NumberInput(attrs={"placeholder": "0,00", "step": "0.01"}),
            "due_day": forms.NumberInput(attrs={"min": 1, "max": 31, "placeholder": "1 a 31"}),
        }

    def __init__(self, *args, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.workspace = workspace
        self.fields["account"].queryset = Account.objects.filter(workspace=workspace)
        self.fields["category"].queryset = Category.objects.filter(workspace=workspace)
        self._apply_bootstrap_classes()

    def clean(self):
        cleaned = super().clean()
        category, type_ = cleaned.get("category"), cleaned.get("type")
        if category and type_ and category.type != type_:
            self.add_error("category", "O tipo da categoria não corresponde ao tipo da transação.")
        return cleaned


class FinancialGoalForm(BootstrapFormMixin, forms.ModelForm):
    """Meta financeira do workspace ativo (o valor atual começa em zero)."""

    class Meta:
        model = FinancialGoal
        fields = ["name", "target_value", "deadline"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Ex: Viagem, Reserva de emergência..."}),
            "target_value": forms.NumberInput(attrs={"placeholder": "0,00", "step": "0.01"}),
            "deadline": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.workspace = workspace
        self._apply_bootstrap_classes()

    def clean_deadline(self):
        deadline = self.cleaned_data["deadline"]
        if deadline < date.today():
            raise forms.ValidationError("O prazo não pode estar no passado.")
        return deadline


class GoalDepositForm(BootstrapFormMixin, forms.Form):
    """Aporte em uma meta financeira."""
    amount = forms.DecimalField(
        label="Valor do aporte (R$)",
        max_digits=12, decimal_places=2, min_value=Decimal("0.01"),
        error_messages={"min_value": "O valor deve ser maior que zero."},
        widget=forms.NumberInput(attrs={"placeholder": "0,00", "step": "0.01"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()


class CreditCardForm(BootstrapFormMixin, forms.ModelForm):
    """Cartão de crédito vinculado a uma conta do workspace ativo."""

    class Meta:
        model = CreditCard
        fields = ["name", "account", "limit", "closing_day", "due_day"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "Ex: Nubank Platinum, Itaú Visa..."}),
            "limit": forms.NumberInput(attrs={"placeholder": "0,00", "step": "0.01"}),
            "closing_day": forms.NumberInput(attrs={"min": 1, "max": 31, "placeholder": "1 a 31"}),
            "due_day": forms.NumberInput(attrs={"min": 1, "max": 31, "placeholder": "1 a 31"}),
        }

    def __init__(self, *args, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = Account.objects.filter(workspace=workspace)
        self._apply_bootstrap_classes()


class InvoiceForm(BootstrapFormMixin, forms.ModelForm):
    """Fatura (mês de referência e valor) de um cartão."""
    reference_month = forms.DateField(
        label="Mês de referência",
        input_formats=["%Y-%m"],
        widget=forms.DateInput(attrs={"type": "month"}, format="%Y-%m"),
        error_messages={"invalid": "Informe o mês no formato AAAA-MM."},
    )

    class Meta:
        model = Invoice
        fields = ["reference_month", "total_value"]
        widgets = {
            "total_value": forms.NumberInput(attrs={"placeholder": "0,00", "step": "0.01"}),
        }

    def __init__(self, *args, credit_card=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.credit_card = credit_card
        self.instance.credit_card = credit_card
        self._apply_bootstrap_classes()

    def clean(self):
        cleaned = super().clean()
        month = cleaned.get("reference_month")
        if month:
            month = month.replace(day=1)
            cleaned["reference_month"] = month
            exists = Invoice.objects.filter(
                credit_card=self.credit_card,
                reference_month__year=month.year, reference_month__month=month.month,
            ).exists()
            if exists:
                raise forms.ValidationError("Já existe uma fatura deste cartão para este mês.")
        return cleaned


class PayInvoiceForm(BootstrapFormMixin, forms.Form):
    """Pagamento de fatura: categoria e data do débito lançado na conta."""
    category = forms.ModelChoiceField(label="Categoria da despesa", queryset=Category.objects.none())
    date = forms.DateField(
        label="Data do pagamento",
        initial=date.today,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )

    def __init__(self, *args, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Isolamento: só categorias de despesa do workspace ativo
        self.fields["category"].queryset = Category.objects.filter(workspace=workspace, type="D")
        self._apply_bootstrap_classes()
