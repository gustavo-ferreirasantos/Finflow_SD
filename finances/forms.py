from decimal import Decimal
from django import forms
from users.models import Profile
from .models import Account, Category, Transaction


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
        fields = ["description", "value", "type", "date", "account", "category", "responsible"]
        widgets = {
            "description": forms.TextInput(attrs={"placeholder": "Ex: Supermercado, Salário mensal..."}),
            "value": forms.NumberInput(attrs={"placeholder": "0,00", "step": "0.01"}),
            "date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = Account.objects.filter(workspace=workspace)
        self.fields["category"].queryset = Category.objects.filter(workspace=workspace)
        self.fields["responsible"].queryset = Profile.objects.filter(workspacemember__workspace=workspace).distinct()
        self._apply_bootstrap_classes()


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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()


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
