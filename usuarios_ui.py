import hashlib
import json
import os
import secrets
import smtplib
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from email.message import EmailMessage
from nicegui import app, ui

from database.connection import get_connection, is_postgres
from database.security import hash_password

FUNCOES_USUARIO = ["Gestor", "Desenvolvedor", "Analista"]
FUNCAO_COLORS = {
    "Gestor": "#7C3AED",
    "Desenvolvedor": "#0284C7",
    "Analista": "#059669",
}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def ensure_usuarios_schema() -> None:
    """Garante a tabela de tokens/OTP de redefinição de senha (Neon e SQLite)."""
    pk_def = "SERIAL PRIMARY KEY" if is_postgres() else "INTEGER PRIMARY KEY AUTOINCREMENT"
    with get_connection() as conn:
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS password_reset_tokens (
                id {pk_def},
                usuario_id INTEGER NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                expira_em TEXT NOT NULL,
                usado INTEGER NOT NULL DEFAULT 0,
                criado_em TEXT NOT NULL
            )
            """
        )


def _send_reset_email(to_email: str, nome: str, otp_code: str) -> tuple[bool, str]:
    """Envia o código OTP via Brevo API (HTTPS 443) ou SMTP local."""
    enabled = os.getenv("EMAIL_ENABLED", "true").strip().lower() not in ("0", "false", "no")
    if not enabled:
        print("[EMAIL-OTP] Envio desativado (EMAIL_ENABLED=false).", flush=True)
        return False, "Envio de e-mail desativado no servidor."

    assunto = "Gestão Projetos — Código de Acesso Temporário (OTP)"
    texto_simples = (
        f"Olá, {nome}.\n\n"
        f"Use o código temporário abaixo no campo Senha da tela de login do Gestão Projetos:\n\n"
        f"CÓDIGO: {otp_code}\n\n"
        f"Válido por 30 minutos e de uso único.\n"
        f"Ao entrar com ele, o sistema pedirá para cadastrar uma nova senha.\n\n"
        f"Se você não solicitou isso, ignore este e-mail."
    )
    html_body = f"""
        <!DOCTYPE html>
        <html lang="pt-BR">
        <body style="margin:0; padding:0; background-color:#f1f5f9; font-family: Arial, Helvetica, sans-serif;">
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#f1f5f9;">
                <tr>
                    <td align="center" style="padding: 28px 16px;">
                        <table role="presentation" width="520" cellpadding="0" cellspacing="0" border="0" style="width:520px; max-width:520px; background-color:#ffffff; border:1px solid #e2e8f0;">
                            <!-- Cabeçalho -->
                            <tr>
                                <td bgcolor="#0f172a" style="background-color:#0f172a; padding: 20px 28px;">
                                    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
                                        <tr>
                                            <td style="font-size:18px; font-weight:bold; color:#ffffff; font-family: Arial, Helvetica, sans-serif;">
                                                Gestão Projetos
                                            </td>
                                            <td align="right" style="font-size:12px; color:#94a3b8; font-family: Arial, Helvetica, sans-serif;">
                                                Recuperação de Senha
                                            </td>
                                        </tr>
                                    </table>
                                </td>
                            </tr>
                            <!-- Linha de destaque -->
                            <tr>
                                <td bgcolor="#7c3aed" height="3" style="background-color:#7c3aed; font-size:1px; line-height:1px;">&nbsp;</td>
                            </tr>
                            <!-- Conteúdo -->
                            <tr>
                                <td style="padding: 28px 28px 24px 28px; color:#1e293b; font-size:14px; line-height:1.5;">
                                    <p style="margin:0 0 12px 0;">Olá, <strong>{nome}</strong>.</p>
                                    <p style="margin:0 0 20px 0; color:#475569;">
                                        Use o código temporário abaixo no campo <strong>Senha</strong> da tela de login:
                                    </p>

                                    <!-- Caixa do código OTP -->
                                    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
                                        <tr>
                                            <td align="center" bgcolor="#f8fafc" style="background-color:#f8fafc; border:2px solid #7c3aed; padding: 18px 12px;">
                                                <span style="font-family: Consolas, 'Courier New', monospace; font-size:32px; font-weight:bold; letter-spacing:8px; color:#0f172a;">
                                                    {otp_code}
                                                </span>
                                            </td>
                                        </tr>
                                    </table>

                                    <p style="margin:20px 0 8px 0; font-size:13px; color:#334155;">
                                        Ao entrar com esse código, o sistema pedirá automaticamente para você cadastrar uma <strong>nova senha</strong>.
                                    </p>
                                    <p style="margin:0; font-size:12px; color:#64748b;">
                                        Válido por <strong>30 minutos</strong> e de uso único. Se você não solicitou essa alteração, ignore este e-mail.
                                    </p>
                                </td>
                            </tr>
                            <!-- Rodapé -->
                            <tr>
                                <td bgcolor="#f8fafc" style="background-color:#f8fafc; border-top:1px solid #e2e8f0; padding: 14px 28px; font-size:11px; color:#94a3b8; text-align:center;">
                                    E-mail automático enviado por Gestão Projetos
                                </td>
                            </tr>
                        </table>
                    </td>
                </tr>
            </table>
        </body>
        </html>
        """

    brevo_api_key = os.getenv("BREVO_API_KEY", "").strip()
    user = os.getenv("SMTP_USER", "").strip()
    sender = (
        os.getenv("SMTP_FROM", "").strip()
        or user
        or "fluxobi.notificacao@gmail.com"
    )
    sender_name = os.getenv("APP_NAME", "Gestão Projetos").strip() or "Gestão Projetos"

    # Prioriza Brevo via HTTPS (porta 443) para funcionar no Render Free
    if brevo_api_key:
        payload = {
            "sender": {"name": sender_name, "email": sender},
            "to": [{"email": to_email, "name": nome}],
            "subject": assunto,
            "htmlContent": html_body,
            "textContent": texto_simples,
        }
        req = urllib.request.Request(
            url="https://api.brevo.com/v3/smtp/email",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "accept": "application/json",
                "api-key": brevo_api_key,
                "content-type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                print(
                    f"[EMAIL-OTP] Brevo ({resp.status}) enviado para: {to_email}",
                    flush=True,
                )
            return True, "Código OTP enviado com sucesso."
        except urllib.error.HTTPError as exc:
            detalhe = exc.read().decode("utf-8", errors="replace")
            print(f"[EMAIL-OTP] Erro HTTP Brevo ({exc.code}): {detalhe}", flush=True)
            return False, f"Falha ao enviar e-mail via Brevo ({exc.code})."
        except Exception as exc:
            print(f"[EMAIL-OTP] Falha ao enviar via Brevo: {exc}", flush=True)
            return False, f"Falha ao enviar e-mail: {exc}"

    # Fallback SMTP (uso local)
    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "587"))
    password = (os.getenv("SMTP_PASSWORD") or os.getenv("SMTP_PASS") or "").strip()

    if not host or not user or not password:
        return False, "NEM BREVO_API_KEY nem SMTP configurados (verifique as variáveis de ambiente)."

    msg = EmailMessage()
    msg["Subject"] = assunto
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(texto_simples)
    msg.add_alternative(html_body, subtype="html")

    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=15) as server:
                server.login(user, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.starttls()
                server.login(user, password)
                server.send_message(msg)
        print(f"[EMAIL-OTP] SMTP enviado para: {to_email}", flush=True)
        return True, "Código OTP enviado com sucesso."
    except Exception as exc:
        print(f"[EMAIL-OTP] Falha ao enviar via SMTP: {exc}", flush=True)
        return False, f"Falha ao enviar e-mail: {exc}"


def _list_all_users() -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, nome_completo, email, perfil, ativo
            FROM usuarios
            ORDER BY ativo DESC, nome_completo ASC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def _create_user_db(nome: str, email: str, funcao: str, senha: str) -> None:
    pwd_hash = hash_password(senha)
    ts = _now_iso()
    with get_connection() as conn:
        existe = conn.execute(
            "SELECT 1 FROM usuarios WHERE LOWER(email) = LOWER(?)",
            (email.strip(),),
        ).fetchone()
        if existe:
            raise ValueError("Já existe um usuário cadastrado com este e-mail.")
        conn.execute(
            """
            INSERT INTO usuarios (nome_completo, email, senha_hash, perfil, ativo, criado_em)
            VALUES (?, ?, ?, ?, 1, ?)
            """,
            (nome.strip(), email.strip().lower(), pwd_hash, funcao, ts),
        )


def _toggle_user_active_db(user_id: int, novo_status: int) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE usuarios SET ativo = ? WHERE id = ?",
            (novo_status, user_id),
        )


def _create_reset_token(email: str) -> tuple[bool, str]:
    """Gera um código OTP aleatório de 6 dígitos (30 min) e envia por e-mail."""
    email_clean = email.strip().lower()
    if not email_clean:
        return False, "Informe o seu e-mail cadastrado."

    with get_connection() as conn:
        user_row = conn.execute(
            "SELECT id, nome_completo, email, ativo FROM usuarios WHERE LOWER(email) = ?",
            (email_clean,),
        ).fetchone()

        if not user_row or not int(user_row["ativo"] or 0):
            return True, "Se este e-mail estiver ativo, enviaremos um código de acesso em instantes."

        # Invalida códigos anteriores não usados do mesmo usuário
        conn.execute(
            "UPDATE password_reset_tokens SET usado = 1 WHERE usuario_id = ? AND usado = 0",
            (int(user_row["id"]),),
        )

        otp_code = f"{secrets.randbelow(900000) + 100000}"
        token_hash = _hash_token(otp_code)
        agora = datetime.now()
        expira_em = (agora + timedelta(minutes=30)).isoformat(timespec="seconds")

        conn.execute(
            """
            INSERT INTO password_reset_tokens (usuario_id, token_hash, expira_em, usado, criado_em)
            VALUES (?, ?, ?, 0, ?)
            """,
            (int(user_row["id"]), token_hash, expira_em, agora.isoformat(timespec="seconds")),
        )

    ok, msg = _send_reset_email(user_row["email"], user_row["nome_completo"], otp_code)
    if ok:
        return True, "Enviamos um código OTP de 6 dígitos para o seu e-mail! Use-o no campo Senha para entrar."
    return False, msg


def verify_otp_login(email: str, senha_digitada: str) -> dict | None:
    """Se email + senha_digitada baterem com um OTP válido, consome o código e retorna o usuário."""
    email_clean = (email or "").strip().lower()
    codigo_clean = (senha_digitada or "").strip()
    if not email_clean or not codigo_clean:
        return None

    token_hash = _hash_token(codigo_clean)
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT t.id AS token_id, t.expira_em, t.usado,
                   u.id, u.nome_completo, u.email, u.perfil, u.ativo
            FROM password_reset_tokens t
            JOIN usuarios u ON u.id = t.usuario_id
            WHERE LOWER(u.email) = ? AND t.token_hash = ? AND t.usado = 0
            ORDER BY t.id DESC
            LIMIT 1
            """,
            (email_clean, token_hash),
        ).fetchone()

        if not row or not int(row["ativo"] or 0):
            return None
        if datetime.fromisoformat(str(row["expira_em"])) < datetime.now():
            return None

        conn.execute(
            "UPDATE password_reset_tokens SET usado = 1 WHERE id = ?",
            (int(row["token_id"]),),
        )

        return {
            "id": int(row["id"]),
            "nome_completo": row["nome_completo"],
            "email": row["email"],
            "perfil": row["perfil"],
            "ativo": int(row["ativo"]),
        }


def update_user_password(user_id: int, nova_senha: str) -> None:
    """Grava a nova senha definitiva do usuário."""
    novo_hash = hash_password(nova_senha)
    with get_connection() as conn:
        conn.execute(
            "UPDATE usuarios SET senha_hash = ? WHERE id = ?",
            (novo_hash, int(user_id)),
        )


def open_forgot_password_dialog() -> None:
    """Abre o modal 'Esqueceu minha senha?' a partir da tela de login."""
    with ui.dialog() as dlg, ui.card().classes("w-[420px] p-6 rounded-2xl"):
        ui.label("Recuperar senha").classes("text-lg font-bold text-slate-800")
        ui.label(
            "Informe o e-mail cadastrado. Enviaremos um código OTP de 6 dígitos "
            "(válido por 30 minutos) para você usar no login."
        ).classes("text-xs text-slate-500 mb-2")
        inp_email = ui.input("E-mail cadastrado").props("outlined dense").classes("w-full")

        def enviar():
            ok, msg = _create_reset_token(inp_email.value or "")
            ui.notify(msg, type="positive" if ok else "negative", position="top", timeout=6000)
            if ok:
                dlg.close()

        inp_email.on("keydown.enter", enviar)

        with ui.row().classes("w-full justify-end gap-2 mt-4"):
            ui.button("Cancelar", on_click=dlg.close).props("flat color=grey")
            ui.button("Enviar código", icon="email", on_click=enviar).classes("bg-slate-900 text-white")

    dlg.open()


def register_usuarios_routes(build_header_fn) -> None:
    """Registra /usuarios e /trocar-senha no app NiceGUI."""
    ensure_usuarios_schema()

    @ui.page("/trocar-senha")
    def trocar_senha_page() -> None:
        user = app.storage.user.get("user")
        if not user:
            ui.navigate.to("/login")
            return

        with ui.column().classes("w-full h-screen items-center justify-center bg-slate-100 p-4"):
            with ui.card().classes("w-full max-w-md p-8 shadow-xl rounded-2xl gap-3"):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("lock_reset", color="primary", size="sm")
                    ui.label("Defina sua nova senha").classes("text-xl font-bold text-slate-800")

                ui.label(
                    f"Olá, {user.get('nome_completo', '')}. Você entrou com um código temporário. "
                    "Cadastre uma nova senha para continuar usando o Gestão Projetos."
                ).classes("text-xs text-slate-500")

                nova_senha = ui.input(
                    "Nova senha",
                    password=True,
                    password_toggle_button=True,
                ).props("outlined dense").classes("w-full mt-2")

                conf_senha = ui.input(
                    "Confirmar nova senha",
                    password=True,
                    password_toggle_button=True,
                ).props("outlined dense").classes("w-full")

                def salvar_nova_senha():
                    s1 = nova_senha.value or ""
                    s2 = conf_senha.value or ""
                    if len(s1) < 6:
                        ui.notify("A senha deve ter pelo menos 6 caracteres.", type="warning", position="top")
                        return
                    if s1 != s2:
                        ui.notify("As senhas não coincidem.", type="warning", position="top")
                        return

                    update_user_password(int(user["id"]), s1)
                    user["forcar_troca_senha"] = False
                    app.storage.user["user"] = user
                    ui.notify("Nova senha salva com sucesso!", type="positive", position="top")
                    ui.navigate.to("/kanban")

                nova_senha.on("keydown.enter", salvar_nova_senha)
                conf_senha.on("keydown.enter", salvar_nova_senha)

                ui.button("Salvar nova senha e entrar", icon="check", on_click=salvar_nova_senha).classes(
                    "w-full mt-2 bg-slate-900 text-white"
                ).props("no-caps")

    @ui.page("/usuarios")
    def usuarios_page() -> None:
        user = app.storage.user.get("user")
        if not user:
            ui.navigate.to("/login")
            return
        build_header_fn(user)

        with ui.column().classes("p-6 w-full max-w-6xl mx-auto gap-5"):
            with ui.row().classes("w-full items-center justify-between flex-wrap gap-3"):
                with ui.column().classes("gap-0"):
                    ui.label("Gestão de Usuários").classes("text-2xl font-bold text-slate-800")
                    ui.label("Cadastre usuários, defina a função e ative ou desative o acesso ao login.").classes(
                        "text-sm text-slate-500"
                    )

            with ui.card().classes("w-full p-5 rounded-xl bg-white shadow-sm border border-slate-200"):
                with ui.row().classes("items-center gap-2 mb-3"):
                    ui.icon("person_add", color="primary", size="sm")
                    ui.label("Novo Usuário").classes("text-base font-bold text-slate-800")

                with ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3"):
                    inp_nome = ui.input("Nome completo *").props("outlined dense").classes("w-full")
                    sel_funcao = ui.select(FUNCOES_USUARIO, value="Analista", label="Função *").props("outlined dense").classes("w-full")
                    inp_email = ui.input("E-mail *").props("outlined dense").classes("w-full")
                    inp_senha = ui.input("Senha inicial *", password=True, password_toggle_button=True).props("outlined dense").classes("w-full")

                def salvar_usuario():
                    nome = (inp_nome.value or "").strip()
                    email = (inp_email.value or "").strip()
                    senha = inp_senha.value or ""
                    if not nome or not email or not senha:
                        ui.notify("Preencha nome, e-mail e senha.", type="warning", position="top")
                        return
                    if len(senha) < 6:
                        ui.notify("A senha deve ter pelo menos 6 caracteres.", type="warning", position="top")
                        return
                    try:
                        _create_user_db(nome, email, sel_funcao.value, senha)
                    except ValueError as err:
                        ui.notify(str(err), type="warning", position="top")
                        return
                    except Exception as exc:
                        ui.notify(f"Erro ao cadastrar usuário: {exc}", type="negative", position="top")
                        return

                    inp_nome.value = ""
                    inp_email.value = ""
                    inp_senha.value = ""
                    ui.notify(f"Usuário '{nome}' cadastrado com sucesso!", type="positive", position="bottom-right")
                    render_lista()

                with ui.row().classes("w-full justify-end mt-3"):
                    ui.button("Cadastrar Usuário", icon="save", on_click=salvar_usuario).classes(
                        "bg-slate-900 text-white"
                    )

            lista_card = ui.card().classes("w-full p-5 rounded-xl bg-white shadow-sm border border-slate-200")

            def toggle_status(u: dict):
                if int(u["id"]) == int(user["id"]):
                    ui.notify("Você não pode desativar o seu próprio usuário logado.", type="warning", position="top")
                    return
                novo = 0 if int(u.get("ativo") or 0) == 1 else 1
                _toggle_user_active_db(int(u["id"]), novo)
                acao = "ativado" if novo == 1 else "desativado"
                ui.notify(f"Usuário '{u['nome_completo']}' {acao}.", type="info", position="bottom-right")
                render_lista()

            def render_lista():
                lista_card.clear()
                usuarios = _list_all_users()
                with lista_card:
                    with ui.row().classes("w-full items-center justify-between mb-3"):
                        ui.label(f"Usuários Cadastrados ({len(usuarios)})").classes("text-base font-bold text-slate-800")

                    if not usuarios:
                        ui.label("Nenhum usuário encontrado.").classes("text-xs text-slate-400 italic")
                        return

                    with ui.column().classes("w-full gap-0 divide-y divide-slate-100"):
                        for u in usuarios:
                            ativo = int(u.get("ativo") or 0) == 1
                            funcao = u.get("perfil") or "Analista"
                            f_cor = FUNCAO_COLORS.get(funcao, "#64748B")
                            with ui.row().classes(
                                "w-full items-center justify-between py-3 px-2 hover:bg-slate-50 gap-3 flex-wrap"
                            ):
                                with ui.column().classes("gap-0 flex-1 min-w-[200px]"):
                                    ui.label(u["nome_completo"]).classes(
                                        f"text-sm font-semibold {'text-slate-800' if ativo else 'text-slate-400 line-through'}"
                                    )
                                    ui.label(u["email"]).classes("text-xs text-slate-500")

                                ui.label(funcao).classes(
                                    "text-[11px] font-bold text-white px-2.5 py-0.5 rounded-full"
                                ).style(f"background-color: {f_cor};")

                                ui.label("Ativo" if ativo else "Inativo").classes(
                                    f"text-[11px] font-bold px-2.5 py-0.5 rounded-full "
                                    f"{'bg-emerald-50 text-emerald-700' if ativo else 'bg-red-50 text-red-700'}"
                                )

                                ui.button(
                                    "Desativar" if ativo else "Ativar",
                                    icon="block" if ativo else "check_circle",
                                    on_click=lambda usr=u: toggle_status(usr),
                                ).props(
                                    f"flat dense size=sm color={'negative' if ativo else 'positive'}"
                                )

            render_lista()