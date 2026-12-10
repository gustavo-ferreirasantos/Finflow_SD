import logging
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.core.mail import EmailMultiAlternatives
from django.db import transaction as db_transaction
from django.db.models import F, OuterRef, ProtectedError, Subquery, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils.html import escape
from django.views.generic import CreateView, DeleteView, FormView, ListView, TemplateView, UpdateView, View

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from users.models import Profile, Workspace, WorkspaceMember
from .forms import (
    TransactionForm, TransactionFilterForm, AccountForm, CategoryForm, SimulatorForm,
    BudgetForm, RecurringTransactionForm, FinancialGoalForm, GoalDepositForm,
    CreditCardForm, InvoiceForm, PayInvoiceForm,
)
from .models import (
    Transaction,
    Account,
    Category,
    Budget,
    FinancialGoal,
    RecurringTransaction,
    CreditCard,
    Invoice,
)
from users.utils import get_active_workspace
from .services import get_exchange_rates, converter_de_brl

logger = logging.getLogger(__name__)


def _sincronizar_alertas_orcamento(orcamento):
    gasto = (
        Transaction.objects.filter(
            account__workspace=orcamento.workspace,
            category=orcamento.category,
            type="D",
            date__year=orcamento.reference_month.year,
            date__month=orcamento.reference_month.month,
        ).aggregate(total=Sum("value"))["total"]
        or Decimal("0.00")
    )
    limite = orcamento.limit_value
    alterados = []
    if orcamento.alert_100_sent and gasto < limite:
        orcamento.alert_100_sent = False
        alterados.append("alert_100_sent")
    if orcamento.alert_80_sent and gasto < (limite * Decimal("0.8")):
        orcamento.alert_80_sent = False
        alterados.append("alert_80_sent")
    alert_sent = orcamento.alert_80_sent or orcamento.alert_100_sent
    if alterados or orcamento.alert_sent != alert_sent:
        orcamento.alert_sent = alert_sent
        if "alert_sent" not in alterados:
            alterados.append("alert_sent")
        orcamento.save(update_fields=alterados)
    return gasto


def _rearmar_orcamento(workspace, category, ref_date):
    if category is None or getattr(category, "type", None) != "D" or ref_date is None:
        return
    orcamento = Budget.objects.filter(
        workspace=workspace,
        category=category,
        reference_month__year=ref_date.year,
        reference_month__month=ref_date.month,
    ).first()
    if orcamento:
        _sincronizar_alertas_orcamento(orcamento)


# # TEMPORÁRIO: trocar pelo get_active_workspace do users/utils.py
# def get_active_workspace(request):
#     workspaces = Workspace.objects.filter(workspacemember__profile__user=request.user)
#     workspace_id = request.session.get("active_workspace_id")
#     workspace = workspaces.filter(pk=workspace_id).first() if workspace_id else None
#     if workspace is None:
#         workspace = workspaces.first()
#         if workspace:
#             request.session["active_workspace_id"] = workspace.pk
#     return workspace


#Mixin para verificar se o usuário está autenticado e se possui um workspace ativo
class WorkspaceMixin(LoginRequiredMixin):
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            self.workspace = get_active_workspace(request)
            if self.workspace is None:
                messages.warning(request, "Você ainda não participa de nenhum espaço financeiro.")
                return redirect("users:workspace_list")
                # return redirect("admin:index")
        return super().dispatch(request, *args, **kwargs)


#Mixin com a lógica de filtros do extrato, reaproveitada pela listagem e pelo PDF
class StatementFilterMixin:
    def get_filter_form(self):
        if not hasattr(self, "_filter_form"):
            self._filter_form = TransactionFilterForm(self.request.GET or None, workspace=self.workspace)
        return self._filter_form

    def get_filtered_queryset(self):
        qs = (
            Transaction.objects.filter(account__workspace=self.workspace)
            .select_related("account", "category")
            .order_by("-date", "-id")
        )
        form = self.get_filter_form()
        if form.is_bound and form.is_valid():
            data = form.cleaned_data
            if data["start_date"]:
                qs = qs.filter(date__gte=data["start_date"])
            if data["end_date"]:
                qs = qs.filter(date__lte=data["end_date"])
            if data["account"]:
                qs = qs.filter(account=data["account"])
            if data["category"]:
                qs = qs.filter(category=data["category"])
            if data["type"]:
                qs = qs.filter(type=data["type"])
        return qs

    def get_filter_errors(self):
        form = self.get_filter_form()
        if form.is_bound and not form.is_valid():
            return list(form.non_field_errors()) or ["Filtros inválidos: o extrato está sendo exibido sem filtragem."]
        return []


#ListView exibe o extrato de transações do workspace ativo, com filtros GET e totais do período
class TransactionListView(WorkspaceMixin, StatementFilterMixin, ListView):
    model = Transaction
    template_name = "finances/transaction_list.html"
    context_object_name = "transactions"
    paginate_by = 20

    def get_queryset(self):
        # filtros inválidos (data inicial > final, conta de outro espaço...): não filtra e avisa
        for erro in self.get_filter_errors():
            messages.error(self.request, erro)
        return self.get_filtered_queryset()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Totais calculados sobre TODO o resultado filtrado (não apenas a página atual)
        qs = self.object_list
        receitas = qs.filter(type="R").aggregate(t=Sum("value"))["t"] or Decimal("0")
        despesas = qs.filter(type="D").aggregate(t=Sum("value"))["t"] or Decimal("0")
        context["total_receitas"] = receitas
        context["total_despesas"] = despesas
        context["saldo_periodo"] = receitas - despesas
        context["filter_form"] = self.get_filter_form()

        # Querystring sem "page": mantém os filtros ao paginar
        params = self.request.GET.copy()
        params.pop("page", None)
        context["querystring"] = params.urlencode()
        context["has_filters"] = bool(context["querystring"])
        return context



#CreateView cria uma nova transação
class TransactionCreateView(WorkspaceMixin, SuccessMessageMixin, CreateView):
    model = Transaction
    form_class = TransactionForm
    template_name = "finances/transaction_form.html"
    success_url = reverse_lazy("finances:transaction_list")
    success_message = "Transação “%(description)s” cadastrada com sucesso."

    def get(self, request, *args, **kwargs):
        if not Account.objects.filter(workspace=self.workspace).exists():
            return redirect("finances:account_create")
        if not Category.objects.filter(workspace=self.workspace).exists():
            return redirect("finances:category_create")
        return super().get(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["workspace"] = self.workspace
        return kwargs

    def form_valid(self, form):
        aviso = self._aviso_orcamento(form)
        if aviso and self.request.POST.get("confirm_budget") != "1":
            context = self.get_context_data(form=form)
            context["budget_warning"] = aviso
            return self.render_to_response(context, status=200)

        response = super().form_valid(form)
        if aviso:
            self._enviar_alerta_orcamento(self.object, aviso)
        return response

    def _aviso_orcamento(self, form):
        categoria = form.cleaned_data.get("category")
        data = form.cleaned_data.get("date")
        valor = form.cleaned_data.get("value")
        if not categoria or not data or not valor or categoria.type != "D":
            return None

        orcamento = Budget.objects.filter(
            workspace=self.workspace,
            category=categoria,
            reference_month__year=data.year,
            reference_month__month=data.month,
        ).first()
        if orcamento is None:
            return None

        gasto_antes = (
            Transaction.objects.filter(
                account__workspace=self.workspace,
                category=categoria,
                type="D",
                date__year=data.year,
                date__month=data.month,
            ).aggregate(total=Sum("value"))["total"]
            or Decimal("0.00")
        )
        gasto_depois = gasto_antes + valor
        limite = orcamento.limit_value
        percentual = (gasto_depois / limite * Decimal("100")) if limite else Decimal("0")

        if gasto_depois >= limite and not orcamento.alert_100_sent:
            nivel = 100
        elif gasto_depois >= (limite * Decimal("0.8")) and not orcamento.alert_80_sent:
            nivel = 80
        else:
            return None

        ja_estava = gasto_antes >= (limite if nivel == 100 else limite * Decimal("0.8"))
        return {
            "orcamento": orcamento,
            "nivel": nivel,
            "percentual": percentual,
            "limite": limite,
            "gasto_antes": gasto_antes,
            "gasto_depois": gasto_depois,
            "categoria": categoria.name,
            "mes": orcamento.reference_month,
            "ja_estava": ja_estava,
        }

    def _enviar_alerta_orcamento(self, transaction, aviso):
        orcamento = aviso["orcamento"]
        destinatarios = list(
            WorkspaceMember.objects.filter(workspace=self.workspace)
            .exclude(profile__user__email="")
            .values_list("profile__user__email", flat=True)
            .distinct()
        )
        if not destinatarios:
            return

        context = {
            "categoria": aviso["categoria"],
            "mes": aviso["mes"],
            "workspace_name": self.workspace.name,
            "limite": aviso["limite"],
            "gasto": aviso["gasto_depois"],
            "percentual": aviso["percentual"],
            "nivel": aviso["nivel"],
            "dashboard_url": f"{settings.SITE_BASE_URL}{reverse('finances:dashboard')}",
            "site_base_url": settings.SITE_BASE_URL,
        }

        try:
            email = EmailMultiAlternatives(
                f"Alerta de orçamento ({aviso['nivel']}%): {aviso['categoria']} ({aviso['mes']:%m/%Y})",
                render_to_string("finances/budget_alert_email.txt", context),
                None,
                destinatarios,
            )
            email.attach_alternative(
                render_to_string("finances/budget_alert_email.html", context), "text/html"
            )
            email.send()
        except Exception:
            logger.exception(
                "Falha ao enviar alerta de orçamento (budget=%s, espaco=%s)",
                orcamento.pk,
                self.workspace.pk,
            )
            return

        campos = {"alert_sent": True}
        if aviso["nivel"] >= 80:
            campos["alert_80_sent"] = True
        if aviso["nivel"] >= 100:
            campos["alert_100_sent"] = True
        Budget.objects.filter(pk=orcamento.pk).update(**campos)

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível salvar a transação. Corrija os campos destacados.")
        return super().form_invalid(form)



#View gera o PDF do extrato respeitando os mesmos filtros GET da listagem
class ExportStatementPDFView(WorkspaceMixin, StatementFilterMixin, View):
    def get(self, request, *args, **kwargs):
        erros = self.get_filter_errors()
        if erros:
            for erro in erros:
                messages.error(request, erro)
            return redirect("finances:transaction_list")

        qs = self.get_filtered_queryset()
        receitas = qs.filter(type="R").aggregate(t=Sum("value"))["t"] or Decimal("0")
        despesas = qs.filter(type="D").aggregate(t=Sum("value"))["t"] or Decimal("0")

        def brl(valor):
            return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

        response = HttpResponse(content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="extrato-{date.today():%Y%m%d}.pdf"'

        doc = SimpleDocTemplate(
            response, pagesize=A4, title="Extrato FinFlow",
            leftMargin=1.5 * cm, rightMargin=1.5 * cm, topMargin=1.5 * cm, bottomMargin=1.5 * cm,
        )
        styles = getSampleStyleSheet()
        elementos = [
            Paragraph("Extrato de transações", styles["Title"]),
            Paragraph(f"Espaço: {escape(self.workspace.name)} — gerado em {date.today():%d/%m/%Y}", styles["Normal"]),
        ]
        form = self.get_filter_form()
        if form.is_bound and form.has_changed():
            data = form.cleaned_data
            filtros = []
            if data.get("start_date"):
                filtros.append(f"de {data['start_date']:%d/%m/%Y}")
            if data.get("end_date"):
                filtros.append(f"até {data['end_date']:%d/%m/%Y}")
            if data.get("account"):
                filtros.append(f"conta {escape(data['account'].name)}")
            if data.get("category"):
                filtros.append(f"categoria {escape(data['category'].name)}")
            if data.get("type"):
                filtros.append("receitas" if data["type"] == "R" else "despesas")
            elementos.append(Paragraph("Filtros: " + ", ".join(filtros), styles["Normal"]))
        elementos.append(Spacer(1, 0.5 * cm))

        linhas = [["Data", "Descrição", "Categoria", "Conta", "Valor"]]
        for t in qs:
            sinal = "+" if t.type == "R" else "-"
            linhas.append([
                f"{t.date:%d/%m/%Y}",
                Paragraph(escape(t.description), styles["BodyText"]),
                Paragraph(escape(t.category.name), styles["BodyText"]),
                Paragraph(escape(t.account.name), styles["BodyText"]),
                f"{sinal} {brl(t.value)}",
            ])
        tabela = Table(linhas, colWidths=[2.3 * cm, 6 * cm, 3.5 * cm, 3.2 * cm, 3 * cm], repeatRows=1)
        tabela.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("ALIGN", (4, 0), (4, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f4f6")]),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d1d5db")),
        ]))
        elementos.append(tabela)
        if len(linhas) == 1:
            elementos.append(Spacer(1, 0.3 * cm))
            elementos.append(Paragraph("Nenhuma transação encontrada para os filtros informados.", styles["Italic"]))

        elementos.append(Spacer(1, 0.6 * cm))
        elementos.append(Paragraph(f"Total de receitas: {brl(receitas)}", styles["Normal"]))
        elementos.append(Paragraph(f"Total de despesas: {brl(despesas)}", styles["Normal"]))
        elementos.append(Paragraph(f"<b>Saldo do período: {brl(receitas - despesas)}</b>", styles["Normal"]))

        doc.build(elementos)
        return response


#UpdateView edita uma transação existente do workspace ativo
class TransactionUpdateView(WorkspaceMixin, SuccessMessageMixin, UpdateView):
    model = Transaction
    form_class = TransactionForm
    template_name = "finances/transaction_form.html"
    success_url = reverse_lazy("finances:transaction_list")
    success_message = "Transação “%(description)s” atualizada com sucesso."

    def get_queryset(self):
        # Isolamento: só encontra transações de contas do workspace ativo (senão, 404)
        return Transaction.objects.filter(account__workspace=self.workspace)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["workspace"] = self.workspace
        return kwargs

    def form_valid(self, form):
        antes = Transaction.objects.select_related("category").get(pk=self.get_object().pk)
        response = super().form_valid(form)
        depois = self.object
        _rearmar_orcamento(self.workspace, antes.category, antes.date)
        if not (antes.category_id == depois.category_id and antes.date.year == depois.date.year and antes.date.month == depois.date.month):
            _rearmar_orcamento(self.workspace, depois.category, depois.date)
        return response

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível salvar a transação. Corrija os campos destacados.")
        return super().form_invalid(form)


#DeleteView exclui uma transação do workspace ativo
class TransactionDeleteView(WorkspaceMixin, DeleteView):
    model = Transaction
    template_name = "finances/transaction_confirm_delete.html"
    success_url = reverse_lazy("finances:transaction_list")

    def get_queryset(self):
        return Transaction.objects.filter(account__workspace=self.workspace)

    def form_valid(self, form):
        transacao = self.get_object()
        categoria = transacao.category
        data = transacao.date
        messages.success(self.request, f"Transação “{transacao.description}” excluída.")
        response = super().form_valid(form)
        _rearmar_orcamento(self.workspace, categoria, data)
        return response


#UpdateView atualiza uma contas existente
class AccountListView(WorkspaceMixin, ListView):
    model = Account
    template_name = "finances/account_list.html"
    context_object_name = "accounts"
    paginate_by = 10

    def get_queryset(self):
        return Account.objects.filter(workspace=self.workspace)
    


#CreateView cria uma nova conta
class AccountCreateView(WorkspaceMixin, SuccessMessageMixin, CreateView):
    model = Account
    form_class = AccountForm
    template_name = "finances/account_form.html"
    success_url = reverse_lazy("finances:account_list")
    success_message = "Conta “%(name)s” criada com sucesso."


    def form_valid(self, form):
        form.instance.workspace = self.workspace
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível salvar a conta. Corrija os campos destacados.")
        return super().form_invalid(form)



#UpdateView atualiza uma conta existente
class AccountUpdateView(WorkspaceMixin, SuccessMessageMixin, UpdateView):
    model = Account
    form_class = AccountForm
    template_name = "finances/account_form.html"
    success_url = reverse_lazy("finances:account_list")
    success_message = "Conta “%(name)s” atualizada com sucesso."

    def get_queryset(self):
        return Account.objects.filter(workspace=self.workspace)

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível salvar a conta. Corrija os campos destacados.")
        return super().form_invalid(form)



#DeleteView exclui uma conta existente
class AccountDeleteView(WorkspaceMixin, DeleteView):
    model = Account
    template_name = "finances/account_confirm_delete.html"
    success_url = reverse_lazy("finances:account_list")

    def get_queryset(self):
        return Account.objects.filter(workspace=self.workspace)

    def form_valid(self, form):
        messages.success(self.request, f"Conta “{self.object.name}” excluída.")
        return super().form_valid(form)    


#ListView exibe a lista de categorias do workspace ativo
class CategoryListView(WorkspaceMixin, ListView):
    model = Category
    template_name = "finances/category_list.html"
    context_object_name = "categories"
    paginate_by = 10

    def get_queryset(self):
        hoje = date.today()
        budget_mes = Budget.objects.filter(
            workspace=self.workspace,
            category=OuterRef("pk"),
            reference_month__year=hoje.year,
            reference_month__month=hoje.month,
        ).values("limit_value")[:1]
        # "-type" coloca Receita "R" antes de Despesa "D"
        return (
            Category.objects.filter(workspace=self.workspace)
            .annotate(budget_mes=Subquery(budget_mes))
            .order_by("-type", "name")
        )



#CreateView cria uma nova categoria
class CategoryCreateView(WorkspaceMixin, SuccessMessageMixin, CreateView):
    model = Category
    form_class = CategoryForm
    template_name = "finances/category_form.html"
    success_url = reverse_lazy("finances:category_list")
    success_message = "Categoria “%(name)s” criada com sucesso."

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["with_budget"] = True
        kwargs["workspace"] = self.workspace
        return kwargs

    def form_valid(self, form):
        form.instance.workspace = self.workspace
        response = super().form_valid(form)
        limite = form.cleaned_data.get("budget_limit")
        mes = form.cleaned_data.get("budget_month")
        if limite and mes:
            Budget.objects.create(
                workspace=self.workspace,
                category=self.object,
                limit_value=limite,
                reference_month=mes,
                alert_sent=False,
            )
            messages.success(
                self.request,
                f"Orçamento de R$ {limite:,.2f} criado para “{self.object.name}” em {mes:%m/%Y}.",
            )
        return response

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível salvar a categoria. Corrija os campos destacados.")
        return super().form_invalid(form)



#UpdateView atualiza uma categoria existente
class CategoryUpdateView(WorkspaceMixin, SuccessMessageMixin, UpdateView):
    model = Category
    form_class = CategoryForm
    template_name = "finances/category_form.html"
    success_url = reverse_lazy("finances:category_list")
    success_message = "Categoria “%(name)s” atualizada com sucesso."

    def get_queryset(self):
        return Category.objects.filter(workspace=self.workspace)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["with_budget"] = True
        kwargs["workspace"] = self.workspace
        return kwargs

    def form_valid(self, form):
        response = super().form_valid(form)
        if "budget_limit" not in form.cleaned_data:
            return response
        limite = form.cleaned_data.get("budget_limit")
        mes = form.cleaned_data.get("budget_month")
        if limite is None or mes is None:
            return response
        orcamento = Budget.objects.filter(
            workspace=self.workspace,
            category=self.object,
            reference_month__year=mes.year,
            reference_month__month=mes.month,
        ).first()
        if orcamento:
            if orcamento.limit_value != limite:
                orcamento.limit_value = limite
                orcamento.save(update_fields=["limit_value"])
                _sincronizar_alertas_orcamento(orcamento)
        else:
            Budget.objects.create(
                workspace=self.workspace,
                category=self.object,
                limit_value=limite,
                reference_month=mes,
                alert_sent=False,
            )
            messages.success(
                self.request,
                f"Orçamento de R$ {limite:,.2f} criado para “{self.object.name}” em {mes:%m/%Y}.",
            )
        return response

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível salvar a categoria. Corrija os campos destacados.")
        return super().form_invalid(form)



#DeleteView exclui uma categoria existente
class CategoryDeleteView(WorkspaceMixin, DeleteView):
    model = Category
    template_name = "finances/category_confirm_delete.html"
    success_url = reverse_lazy("finances:category_list")

    def get_queryset(self):
        return Category.objects.filter(workspace=self.workspace)

    def form_valid(self, form):
        try:
            response = super().form_valid(form)
        except ProtectedError:
            messages.error(self.request, f"A categoria “{self.object.name}” não pode ser excluída porque há transações ou recorrências que a usam.",)
            return redirect("finances:category_list")
        messages.success(self.request, f"Categoria “{self.object.name}” excluída.")
        return response


# Dashboard principal do espaço financeiro ativo
class DashboardView(WorkspaceMixin, TemplateView):
    template_name = "finances/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        ws = self.workspace
        hoje = date.today()

        saldo_inicial_contas = (
            Account.objects.filter(workspace=ws).aggregate(total=Sum("initial_balance"))["total"]
            or Decimal("0.00")
        )
        total_receitas_geral = (
            Transaction.objects.filter(account__workspace=ws, type="R").aggregate(total=Sum("value"))["total"]
            or Decimal("0.00")
        )
        total_despesas_geral = (
            Transaction.objects.filter(account__workspace=ws, type="D").aggregate(total=Sum("value"))["total"]
            or Decimal("0.00")
        )
        patrimonio_liquido = saldo_inicial_contas + total_receitas_geral - total_despesas_geral

        transacoes_mes = Transaction.objects.filter(
            account__workspace=ws,
            date__year=hoje.year,
            date__month=hoje.month,
        )
        receitas_mes = (
            transacoes_mes.filter(type="R").aggregate(total=Sum("value"))["total"]
            or Decimal("0.00")
        )
        despesas_mes = (
            transacoes_mes.filter(type="D").aggregate(total=Sum("value"))["total"]
            or Decimal("0.00")
        )
        saldo_mes = receitas_mes - despesas_mes

        ultimas_transacoes = (
            Transaction.objects.filter(account__workspace=ws)
            .select_related("account", "category")
            .order_by("-date", "-id")[:6]
        )

        orcamentos_qs = Budget.objects.filter(workspace=ws).select_related("category")[:6]
        orcamentos_resumo = []
        for orc in orcamentos_qs:
            gasto_cat = (
                Transaction.objects.filter(
                    account__workspace=ws,
                    category=orc.category,
                    type="D",
                    date__year=orc.reference_month.year,
                    date__month=orc.reference_month.month,
                ).aggregate(total=Sum("value"))["total"]
                or Decimal("0.00")
            )
            percentual = (gasto_cat / orc.limit_value * Decimal("100")) if orc.limit_value > 0 else Decimal("0.00")

            if percentual > 100:
                status_label = "Estourado"
                cor_badge = "danger"
            elif percentual >= 80:
                status_label = "Atenção"
                cor_badge = "warning"
            else:
                status_label = "Normal"
                cor_badge = "success"

            orcamentos_resumo.append({
                "categoria": orc.category.name,
                "mes": orc.reference_month,
                "limite": orc.limit_value,
                "gasto": gasto_cat,
                "percentual": round(percentual, 1),
                "largura_barra": min(int(percentual), 100),
                "status_label": status_label,
                "cor": cor_badge,
            })

        recorrentes = (
            RecurringTransaction.objects.filter(workspace=ws)
            .select_related("account", "category")
            .order_by("due_day")[:6]
        )

        metas_qs = FinancialGoal.objects.filter(workspace=ws).order_by("deadline")[:5]
        metas_resumo = []
        for meta in metas_qs:
            perc_meta = (
                (meta.current_value / meta.target_value * Decimal("100"))
                if meta.target_value > 0
                else Decimal("0.00")
            )
            metas_resumo.append({
                "nome": meta.name,
                "atual": meta.current_value,
                "alvo": meta.target_value,
                "prazo": meta.deadline,
                "percentual": round(perc_meta, 1),
                "largura_barra": min(int(perc_meta), 100),
            })

        # Patrimônio convertido para Dólar, Euro e Bitcoin (cotações vêm do cache, sem bater na API toda hora)
        fx = get_exchange_rates()
        cot = fx["cotacoes"]
        patrimonio_convertido = {
            "usd": converter_de_brl(patrimonio_liquido, cot["USDBRL"]["bid"]),
            "eur": converter_de_brl(patrimonio_liquido, cot["EURBRL"]["bid"]),
            "btc": converter_de_brl(patrimonio_liquido, cot["BTCBRL"]["bid"], casas=6),
        }

        context.update({
            "patrimonio_liquido": patrimonio_liquido,
            "patrimonio_convertido": patrimonio_convertido,
            "fonte_cotacao": fx["fonte"],
            "cotacao_obtida_em": fx["obtida_em"],
            "saldo_inicial_contas": saldo_inicial_contas,
            "receitas_mes": receitas_mes,
            "despesas_mes": despesas_mes,
            "saldo_mes": saldo_mes,
            "mes_atual": hoje,
            "ultimas_transacoes": ultimas_transacoes,
            "orcamentos_resumo": orcamentos_resumo,
            "recorrentes": recorrentes,
            "metas_resumo": metas_resumo,
        })
        return context


# Simulador Público 50/30/20
class SimulatorView(TemplateView):
    template_name = "finances/simulator.html"

    def get(self, request, *args, **kwargs):
        form = SimulatorForm()
        return render(request, self.template_name, {"form": form})

    def post(self, request, *args, **kwargs):
        form = SimulatorForm(request.POST)
        resultado = None

        if form.is_valid():
            renda = form.cleaned_data["monthly_income"]
            moradia = form.cleaned_data["housing_expense"]
            alimentacao = form.cleaned_data["food_expense"]
            transporte = form.cleaned_data["transport_expense"]
            lazer = form.cleaned_data["leisure_expense"]
            outros = form.cleaned_data["other_expenses"]

            necessidades = moradia + alimentacao + transporte
            desejos = lazer + outros
            total_gastos = necessidades + desejos
            poupanca_restante = renda - total_gastos

            ideal_necessidades = renda * Decimal("0.50")
            ideal_desejos = renda * Decimal("0.30")
            ideal_poupanca = renda * Decimal("0.20")

            perc_necessidades = round((necessidades / renda) * Decimal("100"), 1)
            perc_desejos = round((desejos / renda) * Decimal("100"), 1)
            perc_poupanca = round((poupanca_restante / renda) * Decimal("100"), 1)

            alertas = []
            superendividado = total_gastos > renda

            if superendividado:
                deficit = total_gastos - renda
                alertas.append({
                    "tipo": "danger",
                    "titulo": "Alerta de Superendividamento!",
                    "texto": f"Seus gastos totais superam sua renda líquida em R$ {deficit:.2f}. É urgente cortar despesas não essenciais para evitar dívidas com juros altos.",
                })

            if perc_necessidades > 50:
                alertas.append({
                    "tipo": "warning",
                    "titulo": "Gastos Essenciais Acima de 50%",
                    "texto": f"Suas necessidades básicas consomem {perc_necessidades}% da renda (o ideal é até 50%). Avalie renegociar contas fixas ou otimizar compras de supermercado e transporte.",
                })
            else:
                alertas.append({
                    "tipo": "success",
                    "titulo": "Necessidades Sob Controle",
                    "texto": f"Muito bem! Seus gastos essenciais representam {perc_necessidades}% da renda, dentro do limite recomendado de 50%.",
                })

            if perc_desejos > 30:
                alertas.append({
                    "tipo": "warning",
                    "titulo": "Estilo de Vida e Lazer Acima de 30%",
                    "texto": f"Seus gastos com desejos e estilo de vida estão em {perc_desejos}% da renda (o recomendado é até 30%). Reduzir assinaturas pouco usadas e pedidos de delivery pode liberar margem no orçamento.",
                })
            else:
                alertas.append({
                    "tipo": "success",
                    "titulo": "Gastos com Estilo de Vida Equilibrados",
                    "texto": f"Seus desejos consomem {perc_desejos}% da renda, respeitando o teto saudável de 30%.",
                })

            if perc_poupanca < 20:
                alertas.append({
                    "tipo": "info",
                    "titulo": "Meta de Poupança Abaixo de 20%",
                    "texto": f"Atualmente sobram {perc_poupanca}% para investir (meta recomendada: pelo menos 20%, ou R$ {ideal_poupanca:.2f}). Tente separar o valor de investimento assim que receber o salário.",
                })
            else:
                alertas.append({
                    "tipo": "success",
                    "titulo": "Excelente Capacidade de Poupança!",
                    "texto": f"Você consegue reservar {perc_poupanca}% da sua renda (R$ {poupanca_restante:.2f}) para investimentos e metas futuras.",
                })

            resultado = {
                "renda": renda,
                "total_gastos": total_gastos,
                "necessidades": necessidades,
                "desejos": desejos,
                "poupanca": poupanca_restante,
                "ideal_necessidades": ideal_necessidades,
                "ideal_desejos": ideal_desejos,
                "ideal_poupanca": ideal_poupanca,
                "perc_necessidades": perc_necessidades,
                "perc_desejos": perc_desejos,
                "perc_poupanca": perc_poupanca,
                "barra_necessidades": min(max(int(perc_necessidades), 0), 100),
                "barra_desejos": min(max(int(perc_desejos), 0), 100),
                "barra_poupanca": min(max(int(perc_poupanca), 0), 100),
                "superendividado": superendividado,
                "alertas": alertas,
            }

        return render(request, self.template_name, {"form": form, "resultado": resultado})


# Consulta de Cotações (Dólar, Euro, Bitcoin). A busca/cache fica em finances/services.py
class CurrencyQuoteView(TemplateView):
    template_name = "finances/currency_quotes.html"

    MOEDAS_CONFIG = [
        ("USDBRL", "Dólar Comercial (USD)", "bi-currency-dollar", "success"),
        ("EURBRL", "Euro (EUR)", "bi-currency-euro", "primary"),
        ("BTCBRL", "Bitcoin (BTC)", "bi-currency-bitcoin", "warning"),
    ]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Botão "Atualizar Cotações" passa ?atualizar=1 para buscar direto na API
        forcar = self.request.GET.get("atualizar") == "1"
        fx = get_exchange_rates(forcar_atualizacao=forcar)

        cotacoes = []
        for chave, titulo, icone, cor in self.MOEDAS_CONFIG:
            item = fx["cotacoes"][chave]
            variacao = Decimal(str(item.get("pctChange") or "0"))
            cotacoes.append({
                "codigo": item.get("code", chave[:3]),
                "titulo": titulo,
                "icone": icone,
                "cor": cor,
                "compra": Decimal(str(item.get("bid") or "0")),
                "maxima": Decimal(str(item.get("high") or "0")),
                "minima": Decimal(str(item.get("low") or "0")),
                "variacao": variacao,
                "em_alta": variacao >= 0,
            })

        context["cotacoes"] = cotacoes
        context["fonte_cotacao"] = fx["fonte"]
        context["cotacao_obtida_em"] = fx["obtida_em"]
        return context


#ListView exibe os orçamentos do workspace ativo, com o quanto já foi gasto no mês
class BudgetListView(WorkspaceMixin, ListView):
    model = Budget
    template_name = "finances/budget_list.html"
    context_object_name = "budgets"
    paginate_by = 10

    def get_queryset(self):
        return Budget.objects.filter(workspace=self.workspace).select_related("category")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        for budget in context["budgets"]:
            spent = Transaction.objects.filter(
                account__workspace=self.workspace,
                category=budget.category,
                type="D",
                date__year=budget.reference_month.year,
                date__month=budget.reference_month.month,
            ).aggregate(t=Sum("value"))["t"] or Decimal("0")
            budget.spent = spent
            budget.percent = int(spent / budget.limit_value * 100) if budget.limit_value else 0
            budget.bar_percent = min(budget.percent, 100)
        return context


#CreateView cria um orçamento no workspace ativo
class BudgetCreateView(WorkspaceMixin, SuccessMessageMixin, CreateView):
    model = Budget
    form_class = BudgetForm
    template_name = "finances/budget_form.html"
    success_url = reverse_lazy("finances:budget_list")
    success_message = "Orçamento de “%(category)s” cadastrado com sucesso."

    def get(self, request, *args, **kwargs):
        if not Category.objects.filter(workspace=self.workspace, type="D").exists():
            messages.warning(request, "Cadastre antes uma categoria de despesa para criar orçamentos.")
            return redirect("finances:category_create")
        return super().get(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["workspace"] = self.workspace
        return kwargs

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível salvar o orçamento. Corrija os campos destacados.")
        return super().form_invalid(form)


#DeleteView exclui um orçamento do workspace ativo
class BudgetDeleteView(WorkspaceMixin, DeleteView):
    model = Budget
    template_name = "finances/budget_confirm_delete.html"
    success_url = reverse_lazy("finances:budget_list")

    def get_queryset(self):
        return Budget.objects.filter(workspace=self.workspace).select_related("category")

    def form_valid(self, form):
        messages.success(self.request, f"Orçamento de “{self.object.category.name}” excluído.")
        return super().form_valid(form)


#ListView exibe as transações recorrentes do workspace ativo
class RecurringListView(WorkspaceMixin, ListView):
    model = RecurringTransaction
    template_name = "finances/recurring_list.html"
    context_object_name = "recurrings"
    paginate_by = 10

    def get_queryset(self):
        return RecurringTransaction.objects.filter(workspace=self.workspace).select_related("account", "category")


#CreateView cria uma transação recorrente no workspace ativo
class RecurringCreateView(WorkspaceMixin, SuccessMessageMixin, CreateView):
    model = RecurringTransaction
    form_class = RecurringTransactionForm
    template_name = "finances/recurring_form.html"
    success_url = reverse_lazy("finances:recurring_list")
    success_message = "Recorrência “%(description)s” cadastrada com sucesso."

    def get(self, request, *args, **kwargs):
        if not Account.objects.filter(workspace=self.workspace).exists():
            return redirect("finances:account_create")
        if not Category.objects.filter(workspace=self.workspace).exists():
            return redirect("finances:category_create")
        return super().get(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["workspace"] = self.workspace
        return kwargs

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível salvar a recorrência. Corrija os campos destacados.")
        return super().form_invalid(form)


#DeleteView exclui uma transação recorrente do workspace ativo
class RecurringDeleteView(WorkspaceMixin, DeleteView):
    model = RecurringTransaction
    template_name = "finances/recurring_confirm_delete.html"
    success_url = reverse_lazy("finances:recurring_list")

    def get_queryset(self):
        return RecurringTransaction.objects.filter(workspace=self.workspace)

    def form_valid(self, form):
        messages.success(self.request, f"Recorrência “{self.object.description}” excluída.")
        return super().form_valid(form)


#ListView exibe as metas financeiras do workspace ativo, com o progresso de cada uma
class GoalListView(WorkspaceMixin, ListView):
    model = FinancialGoal
    template_name = "finances/goal_list.html"
    context_object_name = "goals"
    paginate_by = 10

    def get_queryset(self):
        return FinancialGoal.objects.filter(workspace=self.workspace)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        for goal in context["goals"]:
            goal.percent = int(goal.current_value / goal.target_value * 100) if goal.target_value else 0
            goal.bar_percent = min(goal.percent, 100)
        return context


#CreateView cria uma meta financeira no workspace ativo
class GoalCreateView(WorkspaceMixin, SuccessMessageMixin, CreateView):
    model = FinancialGoal
    form_class = FinancialGoalForm
    template_name = "finances/goal_form.html"
    success_url = reverse_lazy("finances:goal_list")
    success_message = "Meta “%(name)s” cadastrada com sucesso."

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["workspace"] = self.workspace
        return kwargs

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível salvar a meta. Corrija os campos destacados.")
        return super().form_invalid(form)


#DeleteView exclui uma meta financeira do workspace ativo
class GoalDeleteView(WorkspaceMixin, DeleteView):
    model = FinancialGoal
    template_name = "finances/goal_confirm_delete.html"
    success_url = reverse_lazy("finances:goal_list")

    def get_queryset(self):
        return FinancialGoal.objects.filter(workspace=self.workspace)

    def form_valid(self, form):
        messages.success(self.request, f"Meta “{self.object.name}” excluída.")
        return super().form_valid(form)


#FormView registra um aporte, somando o valor ao current_value da meta
class GoalDepositView(WorkspaceMixin, FormView):
    form_class = GoalDepositForm
    template_name = "finances/goal_deposit_form.html"
    success_url = reverse_lazy("finances:goal_list")

    def dispatch(self, request, *args, **kwargs):
        # Isolamento: a meta precisa pertencer ao workspace ativo (senão, 404)
        if request.user.is_authenticated:
            workspace = get_active_workspace(request)
            if workspace is not None:
                self.goal = get_object_or_404(FinancialGoal, pk=kwargs["pk"], workspace=workspace)
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["goal"] = self.goal
        return context

    def form_valid(self, form):
        amount = form.cleaned_data["amount"]
        with db_transaction.atomic():
            # F() soma no banco, evitando perder aportes simultâneos
            FinancialGoal.objects.filter(pk=self.goal.pk).update(current_value=F("current_value") + amount)
        self.goal.refresh_from_db()
        if self.goal.current_value >= self.goal.target_value:
            messages.success(self.request, f"Aporte registrado. Parabéns, a meta “{self.goal.name}” foi atingida!")
        else:
            messages.success(self.request, f"Aporte de R$ {amount} registrado na meta “{self.goal.name}”.")
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível registrar o aporte. Corrija os campos destacados.")
        return super().form_invalid(form)


#ListView exibe os cartões de crédito das contas do workspace ativo
class CreditCardListView(WorkspaceMixin, ListView):
    model = CreditCard
    template_name = "finances/card_list.html"
    context_object_name = "cards"
    paginate_by = 10

    def get_queryset(self):
        return CreditCard.objects.filter(account__workspace=self.workspace).select_related("account")


#CreateView cria um cartão de crédito vinculado a uma conta do workspace ativo
class CreditCardCreateView(WorkspaceMixin, SuccessMessageMixin, CreateView):
    model = CreditCard
    form_class = CreditCardForm
    template_name = "finances/card_form.html"
    success_url = reverse_lazy("finances:card_list")
    success_message = "Cartão “%(name)s” cadastrado com sucesso."

    def get(self, request, *args, **kwargs):
        if not Account.objects.filter(workspace=self.workspace).exists():
            messages.warning(request, "Cadastre antes uma conta para vincular o cartão.")
            return redirect("finances:account_create")
        return super().get(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["workspace"] = self.workspace
        return kwargs

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível salvar o cartão. Corrija os campos destacados.")
        return super().form_invalid(form)


#DeleteView exclui um cartão do workspace ativo (as faturas do cartão são excluídas junto, por CASCADE)
class CreditCardDeleteView(WorkspaceMixin, DeleteView):
    model = CreditCard
    template_name = "finances/card_confirm_delete.html"
    success_url = reverse_lazy("finances:card_list")

    def get_queryset(self):
        return CreditCard.objects.filter(account__workspace=self.workspace)

    def form_valid(self, form):
        messages.success(self.request, f"Cartão “{self.object.name}” excluído.")
        return super().form_valid(form)


#Mixin que carrega o cartão da URL, garantindo que ele pertence ao workspace ativo (senão, 404)
class CardFromUrlMixin:
    def get_card(self):
        if not hasattr(self, "_card"):
            self._card = get_object_or_404(
                CreditCard.objects.select_related("account"),
                pk=self.kwargs["pk"], account__workspace=self.workspace,
            )
        return self._card


#ListView exibe as faturas de um cartão, com a ação de pagar
class InvoiceListView(WorkspaceMixin, CardFromUrlMixin, ListView):
    model = Invoice
    template_name = "finances/invoice_list.html"
    context_object_name = "invoices"
    paginate_by = 12

    def get_queryset(self):
        return Invoice.objects.filter(credit_card=self.get_card())

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["card"] = self.get_card()
        return context


#CreateView cadastra uma fatura para o cartão
class InvoiceCreateView(WorkspaceMixin, CardFromUrlMixin, SuccessMessageMixin, CreateView):
    model = Invoice
    form_class = InvoiceForm
    template_name = "finances/invoice_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["credit_card"] = self.get_card()
        return kwargs

    def get_success_url(self):
        return reverse_lazy("finances:invoice_list", kwargs={"pk": self.get_card().pk})

    def get_success_message(self, cleaned_data):
        return f"Fatura de {cleaned_data['reference_month']:%m/%Y} cadastrada com sucesso."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["card"] = self.get_card()
        return context

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível salvar a fatura. Corrija os campos destacados.")
        return super().form_invalid(form)


#FormView paga uma fatura: lança o débito na conta do cartão e marca a fatura como paga
class PayInvoiceView(WorkspaceMixin, FormView):
    form_class = PayInvoiceForm
    template_name = "finances/invoice_pay_form.html"

    def get_invoice(self):
        if not hasattr(self, "_invoice"):
            self._invoice = get_object_or_404(
                Invoice.objects.select_related("credit_card__account"),
                pk=self.kwargs["pk"], credit_card__account__workspace=self.workspace,
            )
        return self._invoice

    def get_success_url(self):
        return reverse_lazy("finances:invoice_list", kwargs={"pk": self.get_invoice().credit_card_id})

    def get(self, request, *args, **kwargs):
        invoice = self.get_invoice()
        if invoice.status == "P":
            messages.warning(request, "Esta fatura já está paga.")
            return redirect(self.get_success_url())
        if not Category.objects.filter(workspace=self.workspace, type="D").exists():
            messages.warning(request, "Cadastre antes uma categoria de despesa para lançar o pagamento.")
            return redirect("finances:category_create")
        return super().get(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["workspace"] = self.workspace
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["invoice"] = self.get_invoice()
        return context

    def form_valid(self, form):
        invoice_id = self.get_invoice().pk
        with db_transaction.atomic():
            # Trava a fatura para impedir pagamento duplicado em requisições simultâneas
            invoice = Invoice.objects.select_for_update().select_related("credit_card__account").get(pk=invoice_id)
            if invoice.status == "P":
                messages.warning(self.request, "Esta fatura já está paga.")
                return redirect(self.get_success_url())

            if invoice.total_value > 0:
                Transaction.objects.create(
                    account=invoice.credit_card.account,
                    category=form.cleaned_data["category"],
                    responsible=Profile.objects.filter(user=self.request.user).first(),
                    description=f"Fatura {invoice.credit_card.name} {invoice.reference_month:%m/%Y}",
                    type="D",
                    date=form.cleaned_data["date"],
                    value=invoice.total_value,
                )
            invoice.status = "P"
            invoice.save(update_fields=["status"])

        messages.success(self.request, f"Fatura {invoice.reference_month:%m/%Y} do cartão {invoice.credit_card.name} paga.")
        return redirect(self.get_success_url())

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível pagar a fatura. Corrija os campos destacados.")
        return super().form_invalid(form)
