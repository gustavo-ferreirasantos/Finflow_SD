from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from users.models import Profile, Workspace, WorkspaceMember
from .models import Account, Category, Transaction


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
