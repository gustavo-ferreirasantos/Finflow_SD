from urllib.parse import parse_qs, urlparse

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from .models import Invitation, Profile, Workspace, WorkspaceMember


class AcceptInvitationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dono = User.objects.create_user("bia", "bia@t.com", "senha-Forte-123")
        cls.dono_profile, _ = Profile.objects.get_or_create(user=cls.dono)
        cls.ws = Workspace.objects.create(name="WS bia", holder=cls.dono_profile)
        WorkspaceMember.objects.create(workspace=cls.ws, profile=cls.dono_profile, role="T")

        cls.convidado = User.objects.create_user(
            "ana", "ana@exemplo.com", "senha-Forte-123"
        )
        cls.convite = Invitation.objects.create(
            workspace=cls.ws, email="ana@exemplo.com"
        )
        cls.url = reverse("users:accept_invitation", kwargs={"token": cls.convite.token})

    def next_apos_recusa(self, response):
        """Le o ?next= do redirecionamento para o login feito com conta errada."""
        parsed = urlparse(response.redirect_chain[0][0])
        self.assertEqual(parsed.path, reverse("login"))
        return parse_qs(parsed.query)["next"][0]

    def test_convidado_correto_aceita_e_vira_membro(self):
        self.client.login(username="ana", password="senha-Forte-123")
        r = self.client.get(self.url, follow=True)

        self.assertEqual(r.request["PATH_INFO"], reverse("finances:transaction_list"))
        membro = WorkspaceMember.objects.get(
            workspace=self.ws, profile__user=self.convidado
        )
        self.assertEqual(membro.role, "M")
        self.convite.refresh_from_db()
        self.assertEqual(self.convite.status, "A")
        self.assertTrue(
            any("Convite aceito" in str(m) for m in r.context["messages"])
        )

    def test_usuario_errado_nao_queima_o_convite(self):
        intruso = User.objects.create_user(
            "intruso", "intruso@t.com", "senha-Forte-123"
        )
        self.client.login(username="intruso", password="senha-Forte-123")
        r = self.client.get(self.url, follow=True)

        # em vez de voltar para a lista, leva para o login ja com o retorno
        self.assertEqual(self.next_apos_recusa(r), self.url)
        self.assertFalse(r.wsgi_request.user.is_authenticated)
        self.assertFalse(
            WorkspaceMember.objects.filter(workspace=self.ws, profile__user=intruso).exists()
        )
        self.convite.refresh_from_db()
        self.assertEqual(self.convite.status, "P", "convite nao pode ser consumido")
        self.assertTrue(
            any("Este convite foi enviado para" in str(m) for m in r.context["messages"])
        )

    def test_trocar_de_conta_e_aceitar_sem_reabrir_o_link(self):
        intruso = User.objects.create_user(
            "intruso", "intruso@t.com", "senha-Forte-123"
        )
        self.client.login(username="intruso", password="senha-Forte-123")
        r = self.client.get(self.url, follow=True)
        proximo = self.next_apos_recusa(r)
        self.assertEqual(proximo, self.url)

        # entra com a conta certa e o proprio login devolve para o convite
        self.client.logout()
        self.client.login(username="ana", password="senha-Forte-123")
        r2 = self.client.get(proximo, follow=True)

        self.assertEqual(r2.request["PATH_INFO"], reverse("finances:transaction_list"))
        self.assertTrue(
            WorkspaceMember.objects.filter(
                workspace=self.ws, profile__user=self.convidado
            ).exists()
        )
        self.convite.refresh_from_db()
        self.assertEqual(self.convite.status, "A")

    def test_reclicar_no_convite_ja_aceito_nao_duplica_membro(self):
        self.client.login(username="ana", password="senha-Forte-123")
        self.client.get(self.url)
        r = self.client.get(self.url, follow=True)

        self.assertEqual(r.request["PATH_INFO"], reverse("finances:transaction_list"))
        self.assertEqual(
            WorkspaceMember.objects.filter(
                workspace=self.ws, profile__user=self.convidado
            ).count(),
            1,
        )
        self.assertTrue(
            any("Você já é membro" in str(m) for m in r.context["messages"])
        )

    def test_convite_ja_utilizado_por_terceiro_mostra_erro(self):
        # convite ja aceito: quem chega depois recebe aviso, nao 404
        self.client.login(username="ana", password="senha-Forte-123")
        self.client.get(self.url)
        self.client.logout()

        terceiro = User.objects.create_user(
            "terceiro", "terceiro@t.com", "senha-Forte-123"
        )
        self.client.login(username="terceiro", password="senha-Forte-123")
        r = self.client.get(self.url, follow=True)

        self.assertEqual(r.request["PATH_INFO"], reverse("users:workspace_list"))
        self.assertFalse(
            WorkspaceMember.objects.filter(
                workspace=self.ws, profile__user=terceiro
            ).exists()
        )
        self.assertTrue(
            any("já foi utilizado" in str(m) for m in r.context["messages"])
        )
        self.convite.refresh_from_db()
        self.assertEqual(self.convite.status, "A")

    def test_token_desconhecido_retorna_404(self):
        self.client.login(username="ana", password="senha-Forte-123")
        url = reverse(
            "users:accept_invitation",
            kwargs={"token": "00000000-0000-0000-0000-000000000001"},
        )
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_convite_pendente_sem_login_redireciona_para_login(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("login"), r.url)
        self.convite.refresh_from_db()
        self.assertEqual(self.convite.status, "P")


class RemoveMemberTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.titular = User.objects.create_user("bia", "bia@t.com", "senha-Forte-123")
        cls.titular_profile, _ = Profile.objects.get_or_create(user=cls.titular)
        cls.ws = Workspace.objects.create(name="WS bia", holder=cls.titular_profile)
        cls.membro_titular = WorkspaceMember.objects.create(
            workspace=cls.ws, profile=cls.titular_profile, role="T"
        )

        cls.ana = User.objects.create_user("ana", "ana@t.com", "senha-Forte-123")
        cls.ana_profile, _ = Profile.objects.get_or_create(user=cls.ana)
        cls.membro_ana = WorkspaceMember.objects.create(
            workspace=cls.ws, profile=cls.ana_profile, role="M"
        )

        cls.carlos = User.objects.create_user("carlos", "carlos@t.com", "senha-Forte-123")
        cls.carlos_profile, _ = Profile.objects.get_or_create(user=cls.carlos)
        cls.membro_carlos = WorkspaceMember.objects.create(
            workspace=cls.ws, profile=cls.carlos_profile, role="M"
        )

    def url_de(self, membro):
        return reverse("users:member_remove", kwargs={"pk": membro.pk})

    def url_detalhe(self):
        return reverse("users:workspace_detail", kwargs={"pk": self.ws.pk})

    def test_get_mostra_confirmacao_sem_apagar(self):
        self.client.login(username="bia", password="senha-Forte-123")
        r = self.client.get(self.url_de(self.membro_ana))

        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Remover Membro?")
        self.assertContains(r, "ana")
        self.assertContains(r, "WS bia")
        self.assertContains(r, "Sim, Remover Membro")
        self.assertTrue(
            WorkspaceMember.objects.filter(pk=self.membro_ana.pk).exists(),
            "GET nao pode apagar nada",
        )

    def test_titular_remove_membro_apos_confirmar(self):
        self.client.login(username="bia", password="senha-Forte-123")
        r = self.client.post(self.url_de(self.membro_ana), follow=True)

        self.assertEqual(r.request["PATH_INFO"], self.url_detalhe())
        self.assertFalse(WorkspaceMember.objects.filter(pk=self.membro_ana.pk).exists())
        # so o membro alvo sai; o restante da equipe continua
        self.assertTrue(WorkspaceMember.objects.filter(pk=self.membro_titular.pk).exists())
        self.assertTrue(WorkspaceMember.objects.filter(pk=self.membro_carlos.pk).exists())
        self.assertTrue(any("foi removido" in str(m) for m in r.context["messages"]))

    def test_membro_comum_nao_remove_ninguem(self):
        self.client.login(username="ana", password="senha-Forte-123")
        self.assertEqual(self.client.get(self.url_de(self.membro_carlos)).status_code, 404)
        self.assertEqual(self.client.post(self.url_de(self.membro_carlos)).status_code, 404)
        self.assertTrue(WorkspaceMember.objects.filter(pk=self.membro_carlos.pk).exists())

    def test_titular_nao_pode_ser_removido(self):
        self.client.login(username="bia", password="senha-Forte-123")

        r = self.client.get(self.url_de(self.membro_titular), follow=True)
        self.assertEqual(r.request["PATH_INFO"], self.url_detalhe())
        self.assertTrue(any("não pode" in str(m).lower() and "titular" in str(m).lower() for m in r.context["messages"]))

        r2 = self.client.post(self.url_de(self.membro_titular), follow=True)
        self.assertEqual(r2.request["PATH_INFO"], self.url_detalhe())
        self.assertTrue(any("não pode" in str(m).lower() and "titular" in str(m).lower() for m in r2.context["messages"]))

        self.assertTrue(WorkspaceMember.objects.filter(pk=self.membro_titular.pk).exists())

    def test_botao_remover_so_aparece_para_o_titular(self):
        alvo = self.url_de(self.membro_ana)

        self.client.login(username="bia", password="senha-Forte-123")
        r = self.client.get(self.url_detalhe())
        self.assertContains(r, alvo)
        self.assertContains(r, "Remover")

        self.client.logout()
        self.client.login(username="ana", password="senha-Forte-123")
        r2 = self.client.get(self.url_detalhe())
        # ana vê o link da própria linha como "Sair do espaço", não como remover outro
        self.assertContains(r2, self.url_de(self.membro_ana))
        self.assertContains(r2, "Sair do espaço")
        self.assertNotContains(r2, self.url_de(self.membro_carlos))
        self.assertNotContains(r2, ">Remover<")

    def test_membro_pode_sair_do_proprio_workspace(self):
        self.client.login(username="ana", password="senha-Forte-123")
        session = self.client.session
        session["active_workspace_id"] = str(self.ws.id)
        session.save()

        r = self.client.post(self.url_de(self.membro_ana), follow=True)

        self.assertEqual(r.request["PATH_INFO"], reverse("users:workspace_list"))
        self.assertFalse(WorkspaceMember.objects.filter(pk=self.membro_ana.pk).exists())
        self.assertTrue(WorkspaceMember.objects.filter(pk=self.membro_carlos.pk).exists())
        self.assertNotIn("active_workspace_id", self.client.session)
        self.assertTrue(any("Você saiu do espaço" in str(m) for m in r.context["messages"]))

    def test_titular_nao_pode_sair_do_proprio_workspace(self):
        self.client.login(username="bia", password="senha-Forte-123")
        r = self.client.post(self.url_de(self.membro_titular), follow=True)

        self.assertEqual(r.request["PATH_INFO"], self.url_detalhe())
        self.assertTrue(WorkspaceMember.objects.filter(pk=self.membro_titular.pk).exists())
        self.assertTrue(any("não pode sair" in str(m).lower() for m in r.context["messages"]))


class InviteSelfTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.titular = User.objects.create_user("bia", "bia@t.com", "senha-Forte-123")
        cls.titular_profile, _ = Profile.objects.get_or_create(user=cls.titular)
        cls.ws = Workspace.objects.create(name="WS bia", holder=cls.titular_profile)
        WorkspaceMember.objects.create(
            workspace=cls.ws, profile=cls.titular_profile, role="T"
        )

        cls.ana = User.objects.create_user("ana", "ana@t.com", "senha-Forte-123")
        cls.ana_profile, _ = Profile.objects.get_or_create(user=cls.ana)
        WorkspaceMember.objects.create(
            workspace=cls.ws, profile=cls.ana_profile, role="M"
        )

    def url(self):
        return reverse("users:invite_member", kwargs={"pk": self.ws.pk})

    def url_detalhe(self):
        return reverse("users:workspace_detail", kwargs={"pk": self.ws.pk})

    def test_nao_pode_convidar_a_si_mesmo(self):
        self.client.login(username="bia", password="senha-Forte-123")
        r = self.client.post(self.url(), {"email": "bia@t.com"})

        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Você não pode convidar a si mesmo.")
        self.assertEqual(Invitation.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0, "nao pode disparar e-mail para si")

    def test_convidar_a_si_mesmo_ignora_maiusculas(self):
        self.client.login(username="bia", password="senha-Forte-123")
        r = self.client.post(self.url(), {"email": "BIA@T.COM"})

        self.assertContains(r, "Você não pode convidar a si mesmo.")
        self.assertEqual(Invitation.objects.count(), 0)

    def test_convidar_membro_existente_continua_bloqueado(self):
        self.client.login(username="bia", password="senha-Forte-123")
        r = self.client.post(self.url(), {"email": "ana@t.com"})

        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Este usuário já é membro deste espaço financeiro.")
        self.assertEqual(Invitation.objects.count(), 0)

    def test_convidar_pessoa_nova_continua_funcionando(self):
        self.client.login(username="bia", password="senha-Forte-123")
        r = self.client.post(self.url(), {"email": "Nova@Exemplo.com"}, follow=True)

        self.assertEqual(r.request["PATH_INFO"], self.url_detalhe())
        convite = Invitation.objects.get()
        self.assertEqual(convite.status, "P")
        self.assertEqual(convite.email, "nova@exemplo.com")
        self.assertEqual(len(mail.outbox), 1)
