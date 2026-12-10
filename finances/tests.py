from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from users.models import Profile, Workspace, WorkspaceMember
from .models import Account, Budget, Category, Transaction


def criar_workspace(username):
    user = User.objects.create_user(username, f"{username}@t.com", "senha-Forte-123")
    profile, _ = Profile.objects.get_or_create(user=user)
    ws = Workspace.objects.create(name=f"WS {username}", holder=profile)
    WorkspaceMember.objects.create(workspace=ws, profile=profile)
    return user, ws


class TransactionListFilterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user, cls.ws = criar_workspace("ana")
        cls.conta_a = Account.objects.create(workspace=cls.ws, name="A", initial_balance=0)
        cls.conta_b = Account.objects.create(workspace=cls.ws, name="B", initial_balance=0)
        cls.cat_d = Category.objects.create(workspace=cls.ws, name="Mercado", type="D")
        cls.cat_r = Category.objects.create(workspace=cls.ws, name="Salário", type="R")
        hoje = date.today()
        for i in range(45):
            Transaction.objects.create(
                account=cls.conta_a if i % 2 else cls.conta_b, category=cls.cat_d, type="D",
                date=hoje - timedelta(days=i), value=Decimal("10"), description=f"d{i}",
            )
        Transaction.objects.create(
            account=cls.conta_a, category=cls.cat_r, type="R",
            date=hoje, value=Decimal("1000"), description="salario",
        )
        # dados de outro workspace (nunca podem aparecer)
        _, cls.ws2 = criar_workspace("bia")
        conta2 = Account.objects.create(workspace=cls.ws2, name="Alheia", initial_balance=0)
        cat2 = Category.objects.create(workspace=cls.ws2, name="X", type="D")
        Transaction.objects.create(account=conta2, category=cat2, type="D", date=hoje, value=Decimal("999"), description="alheia")
        cls.conta_alheia = conta2

    def setUp(self):
        self.client.login(username="ana", password="senha-Forte-123")
        self.url = reverse("finances:transaction_list")

    def test_totais_consideram_todas_as_paginas(self):
        r = self.client.get(self.url)
        self.assertEqual(r.context["page_obj"].paginator.num_pages, 3)
        self.assertEqual(r.context["total_receitas"], Decimal("1000"))
        self.assertEqual(r.context["total_despesas"], Decimal("450"))
        self.assertEqual(r.context["saldo_periodo"], Decimal("550"))
        self.assertNotContains(r, "alheia")

    def test_filtros_e_paginacao_preservam_querystring(self):
        r = self.client.get(self.url, {"type": "D", "account": self.conta_a.id, "page": 1})
        self.assertEqual(r.context["page_obj"].paginator.count, 22)
        self.assertIn("type=D", r.context["querystring"])
        self.assertNotIn("page", r.context["querystring"])
        self.assertContains(r, "page=2")

    def test_filtro_por_periodo(self):
        hoje = date.today()
        r = self.client.get(self.url, {"start_date": hoje - timedelta(days=3), "end_date": hoje})
        self.assertEqual(r.context["page_obj"].paginator.count, 5)
        self.assertEqual(r.context["total_despesas"], Decimal("40"))

    def test_datas_invertidas_exibem_erro(self):
        hoje = date.today()
        r = self.client.get(self.url, {"start_date": hoje, "end_date": hoje - timedelta(days=5)})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(any("data inicial" in str(m) for m in r.context["messages"]))

    def test_conta_de_outro_workspace_e_rejeitada(self):
        r = self.client.get(self.url, {"account": self.conta_alheia.id})
        self.assertNotContains(r, "alheia")
        self.assertEqual(r.context["page_obj"].paginator.count, 46)

    def test_humanize_naturalday_no_extrato(self):
        r = self.client.get(self.url)
        self.assertContains(r, "hoje")


class BudgetAlertTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user, cls.ws = criar_workspace("ana")
        cls.conta = Account.objects.create(workspace=cls.ws, name="A", initial_balance=0)
        cls.cat_d = Category.objects.create(workspace=cls.ws, name="Mercado", type="D")
        cls.cat_r = Category.objects.create(workspace=cls.ws, name="Salário", type="R")
        cls.limite = Decimal("100")
        cls.orcamento = Budget.objects.create(
            workspace=cls.ws,
            category=cls.cat_d,
            limit_value=cls.limite,
            reference_month=date.today().replace(day=1),
        )

        # segundo membro do espaco (tambem deve receber o alerta)
        cls.carlos = User.objects.create_user("carlos", "carlos@t.com", "senha-Forte-123")
        carlos_profile, _ = Profile.objects.get_or_create(user=cls.carlos)
        WorkspaceMember.objects.create(workspace=cls.ws, profile=carlos_profile, role="M")

        # membro de OUTRO espaco: nunca pode receber o alerta deste
        cls.outra, cls.ws2 = criar_workspace("bia")
        outra_profile, _ = Profile.objects.get_or_create(user=cls.outra)
        WorkspaceMember.objects.create(workspace=cls.ws2, profile=outra_profile, role="T")

    def setUp(self):
        self.client.login(username="ana", password="senha-Forte-123")
        self.url = reverse("finances:transaction_create")

    def postar(self, valor, tipo="D", categoria=None, data=None, descricao="gasto"):
        return self.client.post(
            self.url,
            {
                "description": descricao,
                "value": str(valor),
                "type": tipo,
                "date": (data or date.today()).isoformat(),
                "account": self.conta.id,
                "category": (categoria or (self.cat_d if tipo == "D" else self.cat_r)).id,
                "responsible": "",
            },
            follow=True,
        )

    def postar_confirmado(self, valor, **kwargs):
        dados = {
            "description": kwargs.get("descricao", "gasto"),
            "value": str(valor),
            "type": kwargs.get("tipo", "D"),
            "date": (kwargs.get("data") or date.today()).isoformat(),
            "account": self.conta.id,
            "category": (kwargs.get("categoria") or (self.cat_d if kwargs.get("tipo", "D") == "D" else self.cat_r)).id,
            "responsible": "",
            "confirm_budget": "1",
        }
        return self.client.post(self.url, dados, follow=True)

    def test_despesa_dentro_do_limite_nao_envia_alerta(self):
        r = self.postar("60")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(mail.outbox), 0)
        self.orcamento.refresh_from_db()
        self.assertFalse(self.orcamento.alert_80_sent)
        self.assertFalse(self.orcamento.alert_100_sent)

    def test_atingir_80_pede_confirmacao_e_envia_email_80(self):
        r = self.postar("80")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "80%")
        self.assertContains(r, "Confirmar e salvar")
        self.assertEqual(Transaction.objects.filter(account=self.conta).count(), 0)
        self.assertEqual(len(mail.outbox), 0)

        r = self.postar_confirmado("80")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Transaction.objects.filter(account=self.conta).count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(set(msg.to), {"ana@t.com", "carlos@t.com"})
        self.assertNotIn("bia@t.com", msg.to)
        self.assertIn("80%", msg.subject)
        self.assertIn("80%", msg.body)
        self.orcamento.refresh_from_db()
        self.assertTrue(self.orcamento.alert_80_sent)
        self.assertFalse(self.orcamento.alert_100_sent)
        self.assertTrue(self.orcamento.alert_sent)

    def test_atingir_100_pede_confirmacao_e_envia_email_100(self):
        self.postar_confirmado("100")
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn("100%", msg.subject)
        self.assertIn("100%", msg.body)
        self.assertIn("/dashboard/", msg.body)
        self.orcamento.refresh_from_db()
        self.assertTrue(self.orcamento.alert_80_sent)
        self.assertTrue(self.orcamento.alert_100_sent)
        self.assertTrue(self.orcamento.alert_sent)

    def test_cruza_80_e_100_juntos_envia_um_email_de_100(self):
        r = self.postar("120")
        self.assertContains(r, "100%")
        self.assertNotContains(r, "atingir <strong>80%")
        self.postar_confirmado("120")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("100%", mail.outbox[0].subject)
        self.orcamento.refresh_from_db()
        self.assertTrue(self.orcamento.alert_80_sent)
        self.assertTrue(self.orcamento.alert_100_sent)

    def test_depois_de_80_proximo_cruzamento_envia_100(self):
        self.postar_confirmado("80")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("80%", mail.outbox[0].subject)

        r = self.postar("30")
        self.assertContains(r, "100%")
        self.postar_confirmado("30", descricao="segunda")
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn("100%", mail.outbox[1].subject)
        self.orcamento.refresh_from_db()
        self.assertTrue(self.orcamento.alert_100_sent)

    def test_alerta_nao_reenvia_em_novas_despesas(self):
        self.postar_confirmado("100")
        self.assertEqual(len(mail.outbox), 1)

        self.postar_confirmado("500", descricao="outra")
        self.assertEqual(len(mail.outbox), 1)

    def test_receita_nao_dispara_alerta(self):
        self.postar("9999", tipo="R", categoria=self.cat_r, descricao="salario")
        self.assertEqual(len(mail.outbox), 0)
        self.orcamento.refresh_from_db()
        self.assertFalse(self.orcamento.alert_sent)

    def test_transacao_de_outro_mes_nao_usa_orcamento_do_mes_atual(self):
        proximo_mes = (date.today().replace(day=28) + timedelta(days=4)).replace(day=1)
        self.postar("500", data=proximo_mes, descricao="viagem")
        self.assertEqual(len(mail.outbox), 0)
        self.orcamento.refresh_from_db()
        self.assertFalse(self.orcamento.alert_sent)

    def test_falha_no_envio_mantem_alerta_pendente(self):
        with patch("finances.views.EmailMultiAlternatives") as mock_email:
            mock_email.return_value.send.side_effect = Exception("SMTP caiu")
            self.postar_confirmado("100")

        self.assertEqual(len(mail.outbox), 0)
        self.orcamento.refresh_from_db()
        self.assertFalse(self.orcamento.alert_100_sent)
        self.assertFalse(self.orcamento.alert_sent)

    def test_excluir_despesa_reativa_80_quando_cai_abaixo(self):
        self.postar_confirmado("90")
        self.orcamento.refresh_from_db()
        self.assertTrue(self.orcamento.alert_80_sent)
        tx = Transaction.objects.get(description="gasto")
        self.client.post(reverse("finances:transaction_delete", kwargs={"pk": tx.pk}))
        self.orcamento.refresh_from_db()
        self.assertFalse(self.orcamento.alert_80_sent)
        self.assertFalse(self.orcamento.alert_sent)

    def test_excluir_despesa_nao_reativa_80_se_continua_acima(self):
        self.postar_confirmado("95")
        tx = Transaction.objects.get(description="gasto")
        Transaction.objects.create(account=self.conta, category=self.cat_d, type="D", date=date.today(), value=Decimal("85"), description="extra")
        self.client.post(reverse("finances:transaction_delete", kwargs={"pk": tx.pk}))
        self.orcamento.refresh_from_db()
        self.assertTrue(self.orcamento.alert_80_sent)

    def test_excluir_despesa_reativa_so_100_quando_fica_entre_80_e_100(self):
        self.postar_confirmado("110")
        self.orcamento.refresh_from_db()
        self.assertTrue(self.orcamento.alert_100_sent)
        tx = Transaction.objects.get(description="gasto")
        Transaction.objects.create(account=self.conta, category=self.cat_d, type="D", date=date.today(), value=Decimal("90"), description="extra")
        self.client.post(reverse("finances:transaction_delete", kwargs={"pk": tx.pk}))
        self.orcamento.refresh_from_db()
        self.assertTrue(self.orcamento.alert_80_sent)
        self.assertFalse(self.orcamento.alert_100_sent)

    def test_editar_despesa_reativa_alerta_quando_cai_abaixo(self):
        self.postar_confirmado("90")
        tx = Transaction.objects.get(description="gasto")
        self.client.post(reverse("finances:transaction_update", kwargs={"pk": tx.pk}), {
            "description": "gasto", "value": "70", "date": date.today().isoformat(),
            "account": self.conta.id, "category": self.cat_d.id, "responsible": "",
        }, follow=True)
        self.orcamento.refresh_from_db()
        self.assertFalse(self.orcamento.alert_80_sent)


class CategoryBudgetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user, cls.ws = criar_workspace("ana")
        cls.url = reverse("finances:category_create")

    def setUp(self):
        self.client.login(username="ana", password="senha-Forte-123")

    def test_criar_categoria_despesa_com_orcamento(self):
        r = self.client.post(self.url, {
            "name": "Alimentação",
            "type": "D",
            "budget_limit": "250.00",
            "budget_month": "2026-09",
        }, follow=True)

        self.assertEqual(r.status_code, 200)
        cat = Category.objects.get(name="Alimentação")
        orc = Budget.objects.get(category=cat)
        self.assertEqual(orc.workspace, self.ws)
        self.assertEqual(orc.limit_value, Decimal("250.00"))
        self.assertEqual(orc.reference_month, date(2026, 9, 1))
        self.assertFalse(orc.alert_sent)

    def test_criar_categoria_sem_orcamento(self):
        r = self.client.post(self.url, {
            "name": "Transporte",
            "type": "D",
            "budget_limit": "",
            "budget_month": "",
        }, follow=True)

        self.assertEqual(r.status_code, 200)
        cat = Category.objects.get(name="Transporte")
        self.assertFalse(Budget.objects.filter(category=cat).exists())

    def test_orcamento_valor_invalido_nao_cria_categoria(self):
        r = self.client.post(self.url, {
            "name": "Lazer",
            "type": "D",
            "budget_limit": "0",
        })
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "O valor deve ser maior que zero.")
        self.assertFalse(Category.objects.filter(name="Lazer").exists())

    def test_orcamento_ignorado_para_receita(self):
        r = self.client.post(self.url, {
            "name": "Salário",
            "type": "R",
            "budget_limit": "1000",
        }, follow=True)
        self.assertEqual(r.status_code, 200)
        cat = Category.objects.get(name="Salário")
        self.assertEqual(cat.type, "R")
        self.assertFalse(Budget.objects.filter(category=cat).exists())

    def test_editar_categoria_exibe_campo_orcamento(self):
        cat = Category.objects.create(workspace=self.ws, name="Saúde", type="D")
        r = self.client.get(reverse("finances:category_update", kwargs={"pk": cat.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Orçamento do mês")

    def test_editar_categoria_nao_permite_orcamento_abaixo_do_gasto(self):
        cat = Category.objects.create(workspace=self.ws, name="Mercado", type="D")
        conta = Account.objects.create(workspace=self.ws, name="Conta", initial_balance=0)
        Transaction.objects.create(
            account=conta, category=cat, type="D", date=date.today(),
            value=Decimal("80"), description="compra",
        )
        r = self.client.post(reverse("finances:category_update", kwargs={"pk": cat.pk}), {
            "name": "Mercado",
            "type": "D",
            "budget_limit": "50",
            "budget_month": date.today().strftime("%Y-%m"),
        })
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "não pode ser menor do que já foi gasto neste mês")
        self.assertFalse(Budget.objects.filter(category=cat).exists())

    def test_editar_categoria_permite_ajustar_orcamento_acima_do_gasto(self):
        cat = Category.objects.create(workspace=self.ws, name="Lazer", type="D")
        conta = Account.objects.create(workspace=self.ws, name="Conta2", initial_balance=0)
        Transaction.objects.create(
            account=conta, category=cat, type="D", date=date.today(),
            value=Decimal("80"), description="cinema",
        )
        Budget.objects.create(
            workspace=self.ws, category=cat, limit_value=Decimal("100"),
            reference_month=date.today().replace(day=1), alert_sent=True,
        )
        r = self.client.post(reverse("finances:category_update", kwargs={"pk": cat.pk}), {
            "name": "Lazer",
            "type": "D",
            "budget_limit": "200",
            "budget_month": date.today().strftime("%Y-%m"),
        }, follow=True)
        self.assertEqual(r.status_code, 200)
        orc = Budget.objects.get(category=cat)
        self.assertEqual(orc.limit_value, Decimal("200"))
        self.assertFalse(orc.alert_sent)

    def test_categoria_nome_duplicado_no_mesmo_workspace(self):
        Category.objects.create(workspace=self.ws, name="Saúde", type="D")
        r = self.client.post(self.url, {"name": " saúde ", "type": "D", "budget_limit": "", "budget_month": ""})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Já existe uma categoria com este nome neste espaço.")
        self.assertEqual(Category.objects.filter(workspace=self.ws, name__iexact="saúde").count(), 1)

    def test_categoria_mesmo_nome_em_workspace_diferente(self):
        Category.objects.create(workspace=self.ws, name="Saúde", type="D")
        outro_user, outro_ws = criar_workspace("bia_cat")
        self.client.login(username="bia_cat", password="senha-Forte-123")
        r = self.client.post(self.url, {"name": "Saúde", "type": "D", "budget_limit": "", "budget_month": ""}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(Category.objects.filter(workspace=outro_ws, name="Saúde").exists())

    def test_editar_categoria_para_nome_duplicado(self):
        Category.objects.create(workspace=self.ws, name="Saúde", type="D")
        cat = Category.objects.create(workspace=self.ws, name="Lazer", type="D")
        r = self.client.post(reverse("finances:category_update", kwargs={"pk": cat.pk}), {
            "name": "saúde", "type": "D", "budget_limit": "", "budget_month": "",
        })
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Já existe uma categoria com este nome neste espaço.")
        cat.refresh_from_db()
        self.assertEqual(cat.name, "Lazer")
