import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import PasswordResetView, redirect_to_login
from django.contrib.messages.views import SuccessMessageMixin
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.generic import CreateView, DeleteView, DetailView, ListView, UpdateView

from .forms import InvitationForm, ProfileEditForm, UserRegisterForm, WorkspaceForm
from .models import Invitation, Profile, Workspace, WorkspaceMember

logger = logging.getLogger(__name__)



#CreateView cria um novo usuario
class RegisterView(SuccessMessageMixin, CreateView):
    form_class = UserRegisterForm
    template_name = "users/register.html"
    success_url = reverse_lazy("login")
    success_message = "Cadastro realizado com sucesso! Faça login para continuar."

    def form_invalid(self, form):
        messages.error(self.request, "Erro ao realizar cadastro. Verifique os campos destacados.")
        return super().form_invalid(form)




#Recuperação de senha com e-mail em HTML (alternativa ao template de texto padrão)
class SitePasswordResetView(PasswordResetView):
    email_template_name = "registration/password_reset_email.txt"
    html_email_template_name = "registration/password_reset_email.html"
    title = "Recuperar Senha"




#DetailView exibe o perfil do usuario logado
class ProfileDetailView(LoginRequiredMixin, DetailView):
    model = Profile
    template_name = "users/profile.html"
    context_object_name = "profile"

    def get_object(self):
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        return profile




#UpdateView atualiza os dados do perfil e usuario
class ProfileUpdateView(LoginRequiredMixin, SuccessMessageMixin, UpdateView):
    model = Profile
    form_class = ProfileEditForm
    template_name = "users/profile_edit.html"
    success_url = reverse_lazy("users:profile")
    success_message = "Perfil atualizado com sucesso."

    def get_object(self):
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        return profile

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível atualizar o perfil. Corrija os erros.")
        return super().form_invalid(form)




#ListView exibe os workspaces do usuario
class WorkspaceListView(LoginRequiredMixin, ListView):
    model = Workspace
    template_name = "users/workspace_list.html"
    context_object_name = "workspaces"

    def get_queryset(self):
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        return Workspace.objects.filter(members__profile=profile).order_by("name")




#CreateView cria um novo workspace
class WorkspaceCreateView(LoginRequiredMixin, SuccessMessageMixin, CreateView):
    model = Workspace
    form_class = WorkspaceForm
    template_name = "users/workspace_form.html"
    success_url = reverse_lazy("users:workspace_list")
    success_message = "Espaço “%(name)s” criado com sucesso."

    def form_valid(self, form):
        with transaction.atomic():
            profile, _ = Profile.objects.get_or_create(user=self.request.user)
            form.instance.holder = profile
            response = super().form_valid(form)
            # cria membro titular
            WorkspaceMember.objects.create(
                workspace=self.object,
                profile=profile,
                role="T"
            )
            # ativa na sessao
            self.request.session["active_workspace_id"] = str(self.object.id)
            return response

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível criar o espaço. Corrija o nome.")
        return super().form_invalid(form)




#DetailView exibe detalhes e membros do workspace
class WorkspaceDetailView(LoginRequiredMixin, DetailView):
    model = Workspace
    template_name = "users/workspace_detail.html"
    context_object_name = "workspace"

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Workspace.objects.all()
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        return Workspace.objects.filter(members__profile=profile)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        workspace = self.object
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        context["members"] = workspace.members.select_related("profile__user").all()
        context["pending_invitations"] = Invitation.objects.filter(workspace=workspace, status="P").order_by("-sent_at")
        context["is_holder"] = (workspace.holder == profile or self.request.user.is_superuser)
        return context




#View troca o workspace ativo na sessao
class WorkspaceSelectView(LoginRequiredMixin, View):
    def get(self, request, pk):
        profile, _ = Profile.objects.get_or_create(user=request.user)
        workspace = get_object_or_404(Workspace, id=pk, members__profile=profile)
        request.session["active_workspace_id"] = str(workspace.id)
        messages.success(request, f"Espaço alterado para “{workspace.name}”.")
        next_url = request.META.get("HTTP_REFERER") or reverse_lazy("finances:transaction_list")
        return redirect(next_url)




#CreateView cria um novo convite para o workspace
class InviteMemberView(LoginRequiredMixin, CreateView):
    model = Invitation
    form_class = InvitationForm
    template_name = "users/invite_member.html"

    def get_workspace(self):
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        return get_object_or_404(Workspace, pk=self.kwargs.get("pk"), members__profile=profile)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["workspace"] = self.get_workspace()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        workspace = self.get_workspace()
        form.instance.workspace = workspace
        response = super().form_valid(form)
        accept_url = f"{settings.SITE_BASE_URL}{reverse('users:accept_invitation', kwargs={'token': self.object.token})}"
        subject = f'Convite para o espaço "{workspace.name}"'
        context = {
            "inviter": self.request.user.get_username(),
            "workspace_name": workspace.name,
            "accept_url": accept_url,
            "site_base_url": settings.SITE_BASE_URL,
        }
        try:
            email = EmailMultiAlternatives(
                subject,
                render_to_string("users/invitation_email.txt", context),
                None,
                [self.object.email],
            )
            email.attach_alternative(render_to_string("users/invitation_email.html", context), "text/html")
            email.send()
            messages.success(self.request, f"Convite enviado para {self.object.email}.")
        except Exception:
            logger.exception(
                "Falha ao enviar convite para %s (espaco=%s)", self.object.email, workspace.pk
            )
            messages.warning(
                self.request,
                f"Convite criado, mas o e-mail não pôde ser enviado. "
                f"Compartilhe o link manualmente: {accept_url}",
            )
        return response

    def get_success_url(self):
        return reverse_lazy("users:workspace_detail", kwargs={"pk": self.get_workspace().pk})

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["workspace"] = self.get_workspace()
        return context

    def form_invalid(self, form):
        messages.error(self.request, "Não foi possível gerar o convite. Corrija os campos destacados.")
        return super().form_invalid(form)




#View aceita o convite atraves do token
class AcceptInvitationView(LoginRequiredMixin, View):
    def get(self, request, token):
        profile, _ = Profile.objects.get_or_create(user=request.user)
        invitation = get_object_or_404(Invitation, token=token)
        is_member = WorkspaceMember.objects.filter(
            workspace=invitation.workspace, profile=profile
        ).exists()

        if invitation.status == "A":
            if is_member:
                messages.info(request, f"Você já é membro do espaço “{invitation.workspace.name}”.")
                return redirect("finances:transaction_list")
            messages.error(request, "Este convite já foi utilizado.")
            return redirect("users:workspace_list")

        if invitation.status != "P":
            messages.error(request, "Este convite não está mais válido.")
            return redirect("users:workspace_list")

        # O convite é pessoal: só quem recebeu o e-mail pode aceitá-lo.
        # Sem esta checagem, qualquer pessoa logada consome o convite e o
        # convidado de verdade fica com o link quebrado (404).
        invited_email = (invitation.email or "").strip().lower()
        current_email = (request.user.email or "").strip().lower()
        if not current_email:
            messages.error(request, "Defina um e-mail no seu perfil para aceitar este convite.")
            return redirect("users:profile")
        if current_email != invited_email:
            # Conta errada: em vez de só recusar, sai da sessão atual e leva
            # direto para o login já apontando de volta para o convite. Assim o
            # convidado não precisa reabrir o link do e-mail depois de trocar
            # de conta. A mensagem vem depois do logout, que limpa a sessão.
            logout(request)
            messages.error(
                request,
                f"Este convite foi enviado para {invitation.email}. "
                "Entre com essa conta para aceitar o convite.",
            )
            return redirect_to_login(request.get_full_path())

        with transaction.atomic():
            WorkspaceMember.objects.get_or_create(
                workspace=invitation.workspace, profile=profile, defaults={"role": "M"}
            )
            invitation.status = "A"
            invitation.save()

        request.session["active_workspace_id"] = str(invitation.workspace.id)
        messages.success(request, f"Convite aceito! Você entrou no espaço “{invitation.workspace.name}”.")
        return redirect("finances:transaction_list")


class WorkspaceUpdateView(LoginRequiredMixin, SuccessMessageMixin, UpdateView):
    model = Workspace
    form_class = WorkspaceForm
    template_name = "users/workspace_form.html"
    success_url = reverse_lazy("users:workspace_list")
    success_message = "Espaço atualizado com sucesso."

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Workspace.objects.all()
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        return Workspace.objects.filter(holder=profile)


class WorkspaceDeleteView(LoginRequiredMixin, DeleteView):
    model = Workspace
    template_name = "users/workspace_confirm_delete.html"
    success_url = reverse_lazy("users:workspace_list")

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Workspace.objects.all()
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        return Workspace.objects.filter(holder=profile)

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        workspace = self.object
        with transaction.atomic():
            try:
                from finances.models import Transaction, RecurringTransaction
                Transaction.objects.filter(account__workspace=workspace).delete()
                RecurringTransaction.objects.filter(workspace=workspace).delete()
            except Exception:
                pass
            if self.request.session.get("active_workspace_id") == str(workspace.id):
                self.request.session.pop("active_workspace_id", None)
            workspace.delete()
        messages.success(request, f"Espaço “{workspace.name}” excluído com sucesso.")
        return redirect(self.success_url)




#DeleteView remove um membro do espaço — titular remove outros; membro pode sair.
class WorkspaceMemberDeleteView(LoginRequiredMixin, DeleteView):
    model = WorkspaceMember
    template_name = "users/member_confirm_delete.html"

    def get_queryset(self):
        if self.request.user.is_superuser:
            return WorkspaceMember.objects.select_related("workspace", "profile__user")
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        return WorkspaceMember.objects.filter(
            Q(profile=profile) | Q(workspace__holder=profile)
        ).select_related("workspace", "profile__user").distinct()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        context["workspace"] = self.object.workspace
        context["is_self"] = self.object.profile_id == profile.id
        context["is_holder"] = self.object.workspace.holder_id == profile.id or self.request.user.is_superuser
        return context

    def _recusa_se_titular(self, is_self):
        """O titular é o dono do espaço: removê-lo deixaria o espaço órfão."""
        if self.object.profile_id != self.object.workspace.holder_id:
            return None
        if is_self:
            messages.error(self.request, "Você é o titular deste espaço e não pode sair dele.")
        else:
            messages.error(self.request, "O titular do espaço não pode ser removido.")
        return redirect("users:workspace_detail", pk=self.object.workspace_id)

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        profile, _ = Profile.objects.get_or_create(user=request.user)
        is_self = self.object.profile_id == profile.id
        return self._recusa_se_titular(is_self) or self.render_to_response(
            self.get_context_data(object=self.object)
        )

    def form_valid(self, form):
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        is_self = self.object.profile_id == profile.id
        recusa = self._recusa_se_titular(is_self)
        if recusa:
            return recusa
        membro = self.object
        workspace = membro.workspace
        nome = membro.profile.user.get_username()
        membro.delete()
        if is_self:
            if self.request.session.get("active_workspace_id") == str(workspace.id):
                self.request.session.pop("active_workspace_id", None)
            messages.success(self.request, f"Você saiu do espaço “{workspace.name}”.")
            return redirect("users:workspace_list")
        messages.success(
            self.request, f"{nome} foi removido do espaço “{workspace.name}”."
        )
        return redirect("users:workspace_detail", pk=workspace.pk)
