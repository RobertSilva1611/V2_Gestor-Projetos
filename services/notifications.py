import smtplib
import threading
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
import config
from services.audit import log_audit


def _is_configured() -> bool:
    return bool(config.EMAIL_ENABLED and config.SMTP_HOST and config.SMTP_USER and config.SMTP_PASSWORD)


def _send_email_sync(
    recipients: list[str],
    subject: str,
    html_body: str,
    actor_id: int | None = None,
    entidade: str = "email",
    entidade_id: str | int | None = None,
) -> None:
    clean_to = sorted({r.strip().lower() for r in recipients if r and "@" in r})
    if not clean_to or not _is_configured():
        return

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = formataddr((config.EMAIL_FROM_NAME, config.SMTP_USER))
    msg["To"] = ", ".join(clean_to)
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as server:
            if config.SMTP_USE_TLS:
                server.starttls()
            server.login(config.SMTP_USER, config.SMTP_PASSWORD)
            server.sendmail(config.SMTP_USER, clean_to, msg.as_string())

        log_audit(
            acao="EMAIL_ENVIADO",
            entidade=entidade,
            usuario_id=actor_id,
            entidade_id=entidade_id,
            detalhes=f"Notificação enviada para: {', '.join(clean_to)} | Assunto: {subject}",
        )
    except Exception as exc:
        log_audit(
            acao="EMAIL_FALHA",
            entidade=entidade,
            usuario_id=actor_id,
            entidade_id=entidade_id,
            detalhes=f"Erro ao enviar e-mail para {', '.join(clean_to)}: {exc}",
        )


def _send_async(
    recipients: list[str],
    subject: str,
    html_body: str,
    actor_id: int | None,
    entidade: str,
    entidade_id,
) -> None:
    if not recipients or not _is_configured():
        return
    threading.Thread(
        target=_send_email_sync,
        args=(recipients, subject, html_body, actor_id, entidade, entidade_id),
        daemon=True,
    ).start()


def notify_project_assigned(
    recipients: list[str],
    projeto_codigo: str,
    projeto_nome: str,
    descricao: str,
    prioridade: str,
    prazo_previsto: str | None,
    atribuido_por: str,
    actor_id: int | None = None,
    projeto_id: int | None = None,
) -> None:
    subject = f"[FluxoBI] Novo projeto atribuído: {projeto_codigo} — {projeto_nome}"
    html = f"""
    <div style="font-family:Arial,sans-serif;color:#0F172A;max-width:600px;">
        <h2 style="color:#2563EB;margin-bottom:4px;">Você foi atribuído a um projeto</h2>
        <p style="color:#64748B;margin-top:0;">Atribuído por <strong>{atribuido_por}</strong></p>
        <table style="width:100%;border-collapse:collapse;background:#F8FAFC;border:1px solid #E2E8F0;">
            <tr><td style="padding:8px;font-weight:bold;">Código</td><td style="padding:8px;">{projeto_codigo}</td></tr>
            <tr><td style="padding:8px;font-weight:bold;">Projeto</td><td style="padding:8px;">{projeto_nome}</td></tr>
            <tr><td style="padding:8px;font-weight:bold;">Prioridade</td><td style="padding:8px;">{prioridade}</td></tr>
            <tr><td style="padding:8px;font-weight:bold;">Prazo Previsto</td><td style="padding:8px;">{prazo_previsto or 'Não definido'}</td></tr>
            <tr><td style="padding:8px;font-weight:bold;">Descrição</td><td style="padding:8px;">{descricao or 'Sem descrição'}</td></tr>
        </table>
        <p style="margin-top:16px;">
            <a href="{config.APP_URL}" style="background:#2563EB;color:#FFF;padding:10px 16px;text-decoration:none;border-radius:6px;">
                Acessar FluxoBI
            </a>
        </p>
    </div>
    """
    _send_async(recipients, subject, html, actor_id, "projetos", projeto_id)


def notify_task_assigned(
    recipients: list[str],
    tarefa_codigo: str,
    tarefa_titulo: str,
    projeto_label: str,
    descricao: str,
    prioridade: str,
    categoria: str,
    prazo_previsto: str | None,
    atribuido_por: str,
    actor_id: int | None = None,
    tarefa_id: int | None = None,
) -> None:
    subject = f"[FluxoBI] Tarefa atribuída: {tarefa_codigo} — {tarefa_titulo}"
    html = f"""
    <div style="font-family:Arial,sans-serif;color:#0F172A;max-width:600px;">
        <h2 style="color:#2563EB;margin-bottom:4px;">Nova tarefa atribuída a você</h2>
        <p style="color:#64748B;margin-top:0;">Atribuída por <strong>{atribuido_por}</strong></p>
        <table style="width:100%;border-collapse:collapse;background:#F8FAFC;border:1px solid #E2E8F0;">
            <tr><td style="padding:8px;font-weight:bold;">Código</td><td style="padding:8px;">{tarefa_codigo}</td></tr>
            <tr><td style="padding:8px;font-weight:bold;">Título</td><td style="padding:8px;">{tarefa_titulo}</td></tr>
            <tr><td style="padding:8px;font-weight:bold;">Projeto</td><td style="padding:8px;">{projeto_label}</td></tr>
            <tr><td style="padding:8px;font-weight:bold;">Prioridade</td><td style="padding:8px;">{prioridade}</td></tr>
            <tr><td style="padding:8px;font-weight:bold;">Categoria</td><td style="padding:8px;">{categoria}</td></tr>
            <tr><td style="padding:8px;font-weight:bold;">Prazo Previsto</td><td style="padding:8px;">{prazo_previsto or 'Não definido'}</td></tr>
            <tr><td style="padding:8px;font-weight:bold;">Descrição</td><td style="padding:8px;">{descricao or 'Sem descrição'}</td></tr>
        </table>
        <p style="margin-top:16px;">
            <a href="{config.APP_URL}" style="background:#2563EB;color:#FFF;padding:10px 16px;text-decoration:none;border-radius:6px;">
                Abrir no Kanban
            </a>
        </p>
    </div>
    """
    _send_async(recipients, subject, html, actor_id, "tarefas", tarefa_id)