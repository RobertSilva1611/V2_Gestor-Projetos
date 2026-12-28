import json
import os
import smtplib
import threading
import urllib.error
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from nicegui import app, events, ui

from database.connection import get_connection, is_postgres
from database.security import encrypt_text

ANEXOS_DIR = Path("data") / "anexos"
ANEXOS_DIR.mkdir(parents=True, exist_ok=True)

PREFIXOS_PROJETO = {
    "BI": "Power BI / Dashboard",
    "AUT": "Automação / Python",
    "EXC": "Excel / Office",
    "DB": "Banco de Dados / SQL",
    "OUT": "Outros / Geral",
}

CATEGORIAS = [
    "Power BI / Dashboard",
    "Automação / Python",
    "Excel / Office",
    "Banco de Dados",
    "API / Integração",
    "Outros",
]

IMPACTOS = ["Pessoal", "Setor", "Empresa"]
PRIORIDADES = ["Baixa", "Média", "Alta", "Crítica"]
PRIORIDADE_COLORS = {
    "Crítica": "#EF4444",
    "Alta": "#F97316",
    "Média": "#3B82F6",
    "Baixa": "#94A3B8",
}

ETAPA_LABELS = {
    "PROJETO": "A Fazer / Backlog",
    "DESENVOLVIMENTO": "Desenvolvimento",
    "FINALIZACAO": "Validação",
    "CONCLUIDA": "Concluída",
}
ETAPA_COLORS = {
    "PROJETO": "#00B8B8",
    "DESENVOLVIMENTO": "#7C3AED",
    "FINALIZACAO": "#F59E0B",
    "CONCLUIDA": "#10B981",
}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def list_active_users() -> list[dict]:
    """Retorna usuários ativos cadastrados para popular os selects."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, nome_completo, email, perfil
            FROM usuarios
            WHERE ativo = 1
            ORDER BY nome_completo ASC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def _get_recipient_emails(extra_names: list[str] | None = None) -> list[str]:
    """Coleta e-mails de todos os Gestores/Analistas ativos + envolvidos citados pelo nome."""
    usuarios = list_active_users()
    names_set = {n.strip().lower() for n in (extra_names or []) if n and n.strip()}
    emails: set[str] = set()
    for u in usuarios:
        perfil = (u.get("perfil") or "").strip().lower()
        nome = (u.get("nome_completo") or "").strip().lower()
        email = (u.get("email") or "").strip().lower()
        if not email:
            continue
        if perfil in ("gestor", "analista", "admin") or nome in names_set:
            emails.add(email)
    return sorted(emails)


def _send_email_via_brevo(
    api_key: str,
    sender_email: str,
    destinatarios: list[str],
    assunto: str,
    html: str,
    texto_simples: str,
    sender_name: str = "Gestão Projetos",
) -> None:
    """Envia e-mail via API REST do Brevo (HTTPS porta 443)."""
    payload = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": email} for email in destinatarios],
        "subject": assunto,
        "htmlContent": html,
        "textContent": texto_simples,
    }
    req = urllib.request.Request(
        url="https://api.brevo.com/v3/smtp/email",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "accept": "application/json",
            "api-key": api_key,
            "content-type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(
                f"[EMAIL] Brevo ({resp.status}) enviado para: {destinatarios}",
                flush=True,
            )
    except urllib.error.HTTPError as exc:
        detalhe = exc.read().decode("utf-8", errors="replace")
        print(f"[EMAIL] Erro HTTP Brevo ({exc.code}): {detalhe}", flush=True)
    except Exception as exc:
        print(f"[EMAIL] Falha ao enviar via Brevo: {exc}", flush=True)


def send_notification_email_async(
    assunto: str,
    titulo_html: str,
    corpo_linhas: list[str],
    envolvidos_nomes: list[str] | None = None,
) -> None:
    """Envia e-mail em thread separada (Brevo HTTPS no Render ou SMTP local)."""
    enabled = os.getenv("EMAIL_ENABLED", "true").strip().lower() not in ("0", "false", "no")
    if not enabled:
        print("[EMAIL] Envio desativado (EMAIL_ENABLED=false).", flush=True)
        return

    destinatarios = _get_recipient_emails(envolvidos_nomes)
    if not destinatarios:
        print(f"[EMAIL] Nenhum destinatário encontrado para: {envolvidos_nomes}", flush=True)
        return

    brevo_api_key = os.getenv("BREVO_API_KEY", "").strip()
    user = os.getenv("SMTP_USER", "").strip()
    sender = (
        os.getenv("SMTP_FROM", "").strip()
        or user
        or "fluxobi.notificacao@gmail.com"
    )
    sender_name = os.getenv("APP_NAME", "Gestão Projetos").strip() or "Gestão Projetos"

    texto_simples = f"{titulo_html}\n\n" + "\n".join(corpo_linhas)
    itens_html = "".join(f"<li style='margin: 6px 0;'>{linha}</li>" for linha in corpo_linhas)
    html = f"""
    <div style="font-family: Arial, sans-serif; max-width: 560px; margin: 0 auto; color: #1e293b;">
        <div style="background: #0f172a; color: #ffffff; padding: 14px 20px; border-radius: 10px 10px 0 0;">
            <strong style="font-size: 16px;">Gestão Projetos</strong>
        </div>
        <div style="border: 1px solid #e2e8f0; border-top: none; padding: 20px; border-radius: 0 0 10px 10px;">
            <h3 style="margin-top: 0; color: #0f172a;">{titulo_html}</h3>
            <ul style="padding-left: 18px; color: #334155;">{itens_html}</ul>
            <p style="font-size: 11px; color: #94a3b8; margin-top: 20px;">
                Notificação automática enviada pelo sistema Gestão Projetos.
            </p>
        </div>
    </div>
    """

    def _worker():
        # Prioriza Brevo via HTTPS (porta 443) para funcionar no Render Free
        if brevo_api_key:
            _send_email_via_brevo(
                api_key=brevo_api_key,
                sender_email=sender,
                destinatarios=destinatarios,
                assunto=assunto,
                html=html,
                texto_simples=texto_simples,
                sender_name=sender_name,
            )
            return

        # Fallback SMTP (uso local)
        host = os.getenv("SMTP_HOST", "").strip()
        port = int(os.getenv("SMTP_PORT", "587"))
        password = (os.getenv("SMTP_PASSWORD") or os.getenv("SMTP_PASS") or "").strip()
        if not host or not user or not password:
            print(
                "[EMAIL] NEM BREVO_API_KEY nem SMTP completos configurados.",
                flush=True,
            )
            return

        msg = EmailMessage()
        msg["Subject"] = assunto
        msg["From"] = sender
        msg["To"] = ", ".join(destinatarios)
        msg.set_content(texto_simples)
        msg.add_alternative(html, subtype="html")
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
            print(f"[EMAIL] SMTP enviado para: {destinatarios}", flush=True)
        except Exception as exc:
            print(f"[EMAIL] Falha ao enviar notificação SMTP: {exc}", flush=True)

    threading.Thread(target=_worker, daemon=True).start()


def ensure_cadastro_schema() -> None:
    """Garante tabelas e colunas auxiliares da v2 sem afetar o schema da v1."""
    pk_def = "SERIAL PRIMARY KEY" if is_postgres() else "INTEGER PRIMARY KEY AUTOINCREMENT"
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS projeto_detalhes (
                projeto_id INTEGER PRIMARY KEY,
                solicitante TEXT,
                impacto TEXT,
                desenvolvedor_responsavel TEXT,
                responsavel_teste TEXT,
                atualizado_em TEXT
            )
            """
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS projeto_anexos (
                id {pk_def},
                projeto_id INTEGER NOT NULL,
                nome_original TEXT NOT NULL,
                caminho_arquivo TEXT NOT NULL,
                extensao TEXT,
                tamanho_bytes INTEGER,
                enviado_por TEXT,
                enviado_em TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tarefa_detalhes (
                tarefa_id INTEGER PRIMARY KEY,
                desenvolvedores TEXT,
                atualizado_em TEXT
            )
            """
        )
        for col_sql in (
            "ALTER TABLE projeto_detalhes ADD COLUMN descricao TEXT",
            "ALTER TABLE projeto_detalhes ADD COLUMN categoria TEXT",
            "ALTER TABLE projeto_detalhes ADD COLUMN prazo_previsto TEXT",
        ):
            try:
                conn.execute(col_sql)
            except Exception:
                pass


def generate_next_project_code(prefixo: str) -> str:
    pref = prefixo.strip().upper()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT codigo FROM projetos WHERE UPPER(codigo) LIKE ?",
            (f"{pref}-%",),
        ).fetchall()
    maior = 0
    for r in rows:
        cod = str(r["codigo"]).upper()
        partes = cod.split("-", 1)
        if len(partes) == 2 and partes[1].strip().isdigit():
            maior = max(maior, int(partes[1].strip()))
    return f"{pref}-{maior + 1:03d}"


def _list_projects_simple() -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, codigo, nome FROM projetos ORDER BY id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def _save_attachment(projeto_id: int, nome: str, data: bytes, enviado_por: str) -> None:
    proj_dir = ANEXOS_DIR / f"projeto_{projeto_id}"
    proj_dir.mkdir(parents=True, exist_ok=True)
    ext = Path(nome).suffix.lower()
    safe_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{Path(nome).name}"
    path = proj_dir / safe_name
    path.write_bytes(data)
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO projeto_anexos (
                projeto_id, nome_original, caminho_arquivo, extensao,
                tamanho_bytes, enviado_por, enviado_em
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (projeto_id, nome, str(path), ext, len(data), enviado_por, _now_iso()),
        )


def _insert_task(
    actor_id: int,
    projeto_id: int,
    titulo: str,
    descricao: str,
    solicitante: str,
    desenvolvedores: list[str],
    prioridade: str,
    categoria: str,
    etapa_inicial: str,
    prazo_previsto: str | None,
    observacoes: str,
) -> tuple[int, str]:
    ts = _now_iso()
    pct = 100 if etapa_inicial == "CONCLUIDA" else (80 if etapa_inicial == "FINALIZACAO" else (40 if etapa_inicial == "DESENVOLVIMENTO" else 0))
    data_dev = ts if etapa_inicial == "DESENVOLVIMENTO" else None
    data_fin = ts if etapa_inicial == "FINALIZACAO" else None
    devs_txt = ", ".join(d.strip() for d in desenvolvedores if d and d.strip())

    with get_connection() as conn:
        row = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 AS nxt FROM tarefas").fetchone()
        codigo = f"TASK-{int(row['nxt']):04d}"

        if is_postgres():
            cur = conn.execute(
                """
                INSERT INTO tarefas (
                    codigo, projeto_id, titulo, descricao_enc, solicitante, prioridade,
                    categoria, etapa_atual, percentual_conclusao, observacoes_enc,
                    ciclo_atual, data_cadastro, data_entrada_dev, data_entrada_finalizacao,
                    prazo_previsto, ultima_atualizacao, criado_por
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                RETURNING id
                """,
                (
                    codigo, projeto_id, titulo.strip(),
                    encrypt_text(descricao.strip()) if descricao.strip() else None,
                    solicitante.strip() or None,
                    prioridade, categoria, etapa_inicial, pct,
                    encrypt_text(observacoes.strip()) if observacoes.strip() else None,
                    ts, data_dev, data_fin, prazo_previsto or None, ts, actor_id,
                ),
            )
            tarefa_id = int(cur.fetchone()["id"])
            conn.execute(
                """
                INSERT INTO tarefa_detalhes (tarefa_id, desenvolvedores, atualizado_em)
                VALUES (?, ?, ?)
                ON CONFLICT (tarefa_id) DO UPDATE SET
                    desenvolvedores = EXCLUDED.desenvolvedores,
                    atualizado_em = EXCLUDED.atualizado_em
                """,
                (tarefa_id, devs_txt, ts),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO tarefas (
                    codigo, projeto_id, titulo, descricao_enc, solicitante, prioridade,
                    categoria, etapa_atual, percentual_conclusao, observacoes_enc,
                    ciclo_atual, data_cadastro, data_entrada_dev, data_entrada_finalizacao,
                    prazo_previsto, ultima_atualizacao, criado_por
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                """,
                (
                    codigo, projeto_id, titulo.strip(),
                    encrypt_text(descricao.strip()) if descricao.strip() else None,
                    solicitante.strip() or None,
                    prioridade, categoria, etapa_inicial, pct,
                    encrypt_text(observacoes.strip()) if observacoes.strip() else None,
                    ts, data_dev, data_fin, prazo_previsto or None, ts, actor_id,
                ),
            )
            tarefa_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT OR REPLACE INTO tarefa_detalhes (tarefa_id, desenvolvedores, atualizado_em)
                VALUES (?, ?, ?)
                """,
                (tarefa_id, devs_txt, ts),
            )

    return tarefa_id, codigo


def _insert_project_with_details(
    codigo: str,
    nome: str,
    solicitante: str,
    impacto: str,
    devs_resp: list[str],
    teste_resp: str,
    categoria: str,
    descricao: str,
    prazo_previsto: str | None,
    prioridade: str = "Média",
) -> int:
    ts = _now_iso()
    devs_txt = ", ".join(d.strip() for d in devs_resp if d and d.strip())
    with get_connection() as conn:
        if is_postgres():
            cur = conn.execute(
                """
                INSERT INTO projetos (codigo, nome, data_abertura, prioridade, criado_em)
                VALUES (?, ?, ?, ?, ?)
                RETURNING id
                """,
                (codigo.strip().upper(), nome.strip(), ts, prioridade, ts),
            )
            projeto_id = int(cur.fetchone()["id"])
            conn.execute(
                """
                INSERT INTO projeto_detalhes (
                    projeto_id, solicitante, impacto, desenvolvedor_responsavel,
                    responsavel_teste, atualizado_em, descricao, categoria, prazo_previsto
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (projeto_id) DO UPDATE SET
                    solicitante = EXCLUDED.solicitante,
                    impacto = EXCLUDED.impacto,
                    desenvolvedor_responsavel = EXCLUDED.desenvolvedor_responsavel,
                    responsavel_teste = EXCLUDED.responsavel_teste,
                    atualizado_em = EXCLUDED.atualizado_em,
                    descricao = EXCLUDED.descricao,
                    categoria = EXCLUDED.categoria,
                    prazo_previsto = EXCLUDED.prazo_previsto
                """,
                (
                    projeto_id, solicitante.strip(), impacto, devs_txt,
                    teste_resp.strip(), ts, descricao.strip(), categoria, prazo_previsto or None,
                ),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO projetos (codigo, nome, data_abertura, prioridade, criado_em)
                VALUES (?, ?, ?, ?, ?)
                """,
                (codigo.strip().upper(), nome.strip(), ts, prioridade, ts),
            )
            projeto_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT OR REPLACE INTO projeto_detalhes (
                    projeto_id, solicitante, impacto, desenvolvedor_responsavel,
                    responsavel_teste, atualizado_em, descricao, categoria, prazo_previsto
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    projeto_id, solicitante.strip(), impacto, devs_txt,
                    teste_resp.strip(), ts, descricao.strip(), categoria, prazo_previsto or None,
                ),
            )

    return projeto_id


def register_cadastro_routes(build_header_fn) -> None:
    """Registra as rotas /projetos/novo e /tarefas/nova no app NiceGUI."""
    ensure_cadastro_schema()

    @ui.page("/projetos/novo")
    def novo_projeto_page() -> None:
        user = app.storage.user.get("user")
        if not user:
            ui.navigate.to("/login")
            return
        build_header_fn(user)

        usuarios = list_active_users()
        nomes_usuarios = [u["nome_completo"] for u in usuarios]
        user_default = user.get("nome_completo", "")
        default_dev_list = [user_default] if user_default in nomes_usuarios else []

        anexos_pendentes: list[tuple[str, bytes]] = []
        tarefas_iniciais: list[dict] = []

        with ui.column().classes("p-6 w-full max-w-7xl mx-auto gap-5"):
            with ui.row().classes("w-full items-center justify-between flex-wrap gap-3"):
                with ui.row().classes("items-center gap-3"):
                    ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to("/kanban")).props("flat round")
                    with ui.column().classes("gap-0"):
                        ui.label("Central de Cadastro • Novo Projeto").classes("text-xs font-bold uppercase text-cyan-700")
                        ui.label("Criar Projeto").classes("text-2xl font-bold text-slate-800 leading-tight")
                ui.button(
                    "Criar apenas uma Tarefa",
                    icon="task_alt",
                    on_click=lambda: ui.navigate.to("/tarefas/nova"),
                ).props("outline")

            with ui.element("div").classes("w-full grid grid-cols-1 lg:grid-cols-12 gap-5 items-start"):
                with ui.column().classes("lg:col-span-8 w-full gap-4"):
                    # 1. Identificação
                    with ui.card().classes("w-full p-5 rounded-xl bg-white shadow-sm border border-slate-200"):
                        with ui.row().classes("items-center gap-2 mb-3"):
                            ui.icon("rocket_launch", color="primary", size="sm")
                            ui.label("1. Identificação do Projeto").classes("text-base font-bold text-slate-800")

                        with ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-3 gap-3"):
                            sel_prefixo = ui.select(
                                options={k: f"{k} — {v}" for k, v in PREFIXOS_PROJETO.items()},
                                value="BI",
                                label="Área / Prefixo *",
                            ).props("outlined dense").classes("w-full")

                            inp_codigo = ui.input(
                                "Código *",
                                value=generate_next_project_code("BI"),
                            ).props("outlined dense").classes("w-full font-mono")

                            inp_prazo = ui.input("Prazo-alvo (AAAA-MM-DD)").props("outlined dense").classes("w-full")
                            with inp_prazo.add_slot("append"):
                                with ui.icon("event").classes("cursor-pointer"):
                                    with ui.menu():
                                        ui.date().bind_value(inp_prazo)

                        inp_nome = ui.input(
                            "Nome do Projeto *",
                            placeholder="Ex.: Dashboard Executivo de Vendas",
                        ).props("outlined dense").classes("w-full mt-3")

                        inp_descricao = ui.textarea(
                            "Objetivo / Escopo do Projeto",
                            placeholder="Descreva o problema que este projeto resolve, entregas esperadas e regras principais...",
                        ).props("outlined autogrow").classes("w-full mt-3")

                    # 2. Ficha Executiva & Responsáveis (baseada na tabela usuarios)
                    with ui.card().classes("w-full p-5 rounded-xl bg-white shadow-sm border border-slate-200"):
                        with ui.row().classes("items-center gap-2 mb-3"):
                            ui.icon("groups", color="primary", size="sm")
                            ui.label("2. Ficha Executiva & Responsáveis").classes("text-base font-bold text-slate-800")

                        with ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-2 gap-3"):
                            sel_solicitante = ui.select(
                                options=nomes_usuarios,
                                label="Solicitante",
                                value=user_default if user_default in nomes_usuarios else None,
                                with_input=True,
                            ).props("outlined dense clearable").classes("w-full")

                            sel_impacto = ui.select(
                                options=IMPACTOS,
                                value="Setor",
                                label="Impacto *",
                            ).props("outlined dense").classes("w-full")

                            sel_devs = ui.select(
                                options=nomes_usuarios,
                                label="Desenvolvedor(es) Responsável(is)",
                                value=default_dev_list,
                                multiple=True,
                            ).props("outlined dense use-chips").classes("w-full")

                            sel_teste = ui.select(
                                options=nomes_usuarios,
                                label="Responsável Teste (Validação)",
                                value=None,
                                with_input=True,
                            ).props("outlined dense clearable").classes("w-full")

                    # 3. Tarefas Iniciais
                    with ui.card().classes("w-full p-5 rounded-xl bg-white shadow-sm border border-slate-200"):
                        with ui.row().classes("w-full items-center justify-between mb-1"):
                            with ui.row().classes("items-center gap-2"):
                                ui.icon("checklist", color="primary", size="sm")
                                ui.label("3. Tarefas Iniciais (Opcional)").classes("text-base font-bold text-slate-800")
                            ui.label("Já crie o projeto com o backlog montado").classes("text-xs text-slate-400")

                        with ui.row().classes("w-full items-center gap-2 mt-2 flex-nowrap"):
                            inp_t_titulo = ui.input(placeholder="Título da tarefa").props("outlined dense").classes("flex-1")
                            sel_t_prio = ui.select(PRIORIDADES, value="Média", label="Prio").props("outlined dense").classes("w-28")
                            btn_add_t = ui.button("Adicionar", icon="add").props("unelevated color=primary")

                        tarefas_list_box = ui.column().classes("w-full gap-1.5 mt-3")

                        def render_tarefas_iniciais():
                            tarefas_list_box.clear()
                            with tarefas_list_box:
                                if not tarefas_iniciais:
                                    ui.label("Nenhuma tarefa inicial adicionada.").classes("text-xs text-slate-400 italic")
                                    return
                                for idx, item in enumerate(tarefas_iniciais):
                                    cor = PRIORIDADE_COLORS.get(item["prioridade"], "#64748B")
                                    with ui.row().classes(
                                        "w-full items-center justify-between px-3 py-1.5 rounded-lg bg-slate-50 border border-slate-200"
                                    ):
                                        with ui.row().classes("items-center gap-2"):
                                            ui.icon("drag_indicator", size="xs").classes("text-slate-400")
                                            ui.label(item["titulo"]).classes("text-sm text-slate-800")
                                        with ui.row().classes("items-center gap-2"):
                                            ui.label(item["prioridade"]).classes(
                                                "text-[10px] font-bold text-white px-2 py-0.5 rounded-full"
                                            ).style(f"background-color:{cor};")
                                            ui.button(
                                                icon="close",
                                                on_click=lambda i=idx: (tarefas_iniciais.pop(i), render_tarefas_iniciais(), update_preview()),
                                            ).props("flat round dense size=xs color=negative")

                        def add_tarefa_inicial():
                            t = (inp_t_titulo.value or "").strip()
                            if not t:
                                return
                            tarefas_iniciais.append({"titulo": t, "prioridade": sel_t_prio.value})
                            inp_t_titulo.value = ""
                            render_tarefas_iniciais()
                            update_preview()

                        btn_add_t.on_click(add_tarefa_inicial)
                        render_tarefas_iniciais()

                    # 4. Anexos
                    with ui.card().classes("w-full p-5 rounded-xl bg-white shadow-sm border border-slate-200"):
                        with ui.row().classes("items-center gap-2 mb-1"):
                            ui.icon("attach_file", color="primary", size="sm")
                            ui.label("4. Anexos Iniciais (Opcional)").classes("text-base font-bold text-slate-800")
                        ui.label("PNG, JPEG, PDF ou Excel (.xlsx, .xls, .csv)").classes("text-xs text-slate-500 mb-2")

                        anexos_box = ui.column().classes("w-full gap-1 mt-2")

                        def render_anexos_pendentes():
                            anexos_box.clear()
                            with anexos_box:
                                for idx, (nome, data) in enumerate(anexos_pendentes):
                                    with ui.row().classes("w-full items-center justify-between px-3 py-1 rounded bg-slate-50 text-xs"):
                                        ui.label(f"{nome} ({max(round(len(data)/1024, 1), 0.1)} KB)")
                                        ui.button(
                                            icon="close",
                                            on_click=lambda i=idx: (anexos_pendentes.pop(i), render_anexos_pendentes()),
                                        ).props("flat round dense size=xs color=negative")

                        async def on_upload_proj(e: events.UploadEventArguments):
                            if hasattr(e, "file"):
                                nome = e.file.name
                                data = await e.file.read()
                            else:
                                nome = e.name
                                data = e.content.read()
                            anexos_pendentes.append((nome, data))
                            render_anexos_pendentes()
                            ui.notify(f"Anexo '{nome}' preparado.", type="info", position="bottom-right")

                        ui.upload(
                            on_upload=on_upload_proj,
                            auto_upload=True,
                            multiple=True,
                            label="Arraste ou clique para anexar arquivos",
                        ).props('accept=".png,.jpg,.jpeg,.pdf,.xlsx,.xls,.csv"').classes("w-full")

                # === PREVIEW ===
                with ui.column().classes("lg:col-span-4 w-full gap-4 lg:sticky lg:top-20"):
                    preview_card = ui.card().classes("w-full p-5 rounded-xl bg-white shadow-sm border border-slate-200")

                    def update_preview():
                        preview_card.clear()
                        devs_lista = sel_devs.value or []
                        devs_txt = ", ".join(devs_lista) if isinstance(devs_lista, list) else str(devs_lista)
                        with preview_card:
                            ui.label("PRÉ-VISUALIZAÇÃO NO KANBAN").classes("text-[10px] font-bold tracking-wider text-slate-400")
                            with ui.card().classes("w-full p-4 rounded-lg bg-slate-50 border border-slate-200 mt-2").style(
                                "border-left: 4px solid #00B8B8;"
                            ):
                                with ui.row().classes("w-full items-center justify-between"):
                                    ui.label((inp_codigo.value or "BI-000").upper()).classes(
                                        "text-[11px] font-mono font-bold text-cyan-700 bg-cyan-50 px-2 py-0.5 rounded"
                                    )
                                    ui.label("0%").classes("text-xs font-bold text-slate-600")
                                ui.label(inp_nome.value or "Nome do seu projeto...").classes(
                                    "font-bold text-sm text-slate-800 mt-2"
                                )
                                ui.linear_progress(value=0.0, show_value=False).props("rounded size=6px").style(
                                    "color: #00B8B8;"
                                ).classes("mt-2")
                                with ui.row().classes("w-full items-center justify-between mt-2 text-[11px] text-slate-500"):
                                    ui.label(f"{len(tarefas_iniciais)} tarefa(s)")
                                    ui.label(sel_impacto.value or "Setor")

                            ui.separator().classes("my-3")
                            with ui.column().classes("gap-1.5 text-xs text-slate-600"):
                                ui.label(f"Solicitante: {sel_solicitante.value or '—'}")
                                ui.label(f"Dev(s): {devs_txt or '—'}")
                                ui.label(f"Validação: {sel_teste.value or '—'}")
                                ui.label(f"Prazo: {inp_prazo.value or '—'}")

                            def salvar_projeto():
                                cod = (inp_codigo.value or "").strip().upper()
                                nome = (inp_nome.value or "").strip()
                                if not cod or not nome:
                                    ui.notify("Preencha o código e o nome do projeto.", type="warning", position="top")
                                    return
                                categoria = PREFIXOS_PROJETO.get(sel_prefixo.value, "Outros")
                                devs_sel = list(sel_devs.value or [])
                                sol = str(sel_solicitante.value or "")
                                tst = str(sel_teste.value or "")
                                try:
                                    projeto_id = _insert_project_with_details(
                                        codigo=cod,
                                        nome=nome,
                                        solicitante=sol,
                                        impacto=sel_impacto.value or "Setor",
                                        devs_resp=devs_sel,
                                        teste_resp=tst,
                                        categoria=categoria,
                                        descricao=inp_descricao.value or "",
                                        prazo_previsto=(inp_prazo.value or "").strip() or None,
                                    )
                                except Exception as exc:
                                    ui.notify(f"Erro ao salvar projeto: {exc}", type="negative", position="top")
                                    return

                                for item in tarefas_iniciais:
                                    _insert_task(
                                        actor_id=user["id"],
                                        projeto_id=projeto_id,
                                        titulo=item["titulo"],
                                        descricao="",
                                        solicitante=sol,
                                        desenvolvedores=devs_sel,
                                        prioridade=item["prioridade"],
                                        categoria=categoria,
                                        etapa_inicial="PROJETO",
                                        prazo_previsto=(inp_prazo.value or "").strip() or None,
                                        observacoes="",
                                    )

                                for arq_nome, arq_bytes in anexos_pendentes:
                                    _save_attachment(projeto_id, arq_nome, arq_bytes, user.get("nome_completo", ""))

                                send_notification_email_async(
                                    assunto=f"[Gestão Projetos] Novo Projeto Criado: {cod} — {nome}",
                                    titulo_html=f"Novo Projeto: {cod} — {nome}",
                                    corpo_linhas=[
                                        f"<strong>Solicitante:</strong> {sol or '—'}",
                                        f"<strong>Impacto:</strong> {sel_impacto.value or 'Setor'}",
                                        f"<strong>Desenvolvedor(es):</strong> {', '.join(devs_sel) or '—'}",
                                        f"<strong>Responsável Teste:</strong> {tst or '—'}",
                                        f"<strong>Tarefas iniciais:</strong> {len(tarefas_iniciais)}",
                                        f"<strong>Criado por:</strong> {user.get('nome_completo', '')}",
                                    ],
                                    envolvidos_nomes=[sol, tst, *devs_sel],
                                )

                                ui.notify(f"Projeto {cod} criado com sucesso!", type="positive", position="top")
                                ui.navigate.to(f"/projeto/{projeto_id}")

                            ui.button("Criar Projeto", icon="check_circle", on_click=salvar_projeto).classes(
                                "w-full mt-4 bg-slate-900 text-white"
                            ).props("size=md")
                            ui.button("Cancelar", on_click=lambda: ui.navigate.to("/kanban")).props(
                                "flat color=grey"
                            ).classes("w-full")

                    def on_prefixo_change():
                        inp_codigo.value = generate_next_project_code(sel_prefixo.value)
                        update_preview()

                    sel_prefixo.on_value_change(lambda: on_prefixo_change())
                    for w in (inp_codigo, inp_nome, sel_solicitante, sel_impacto, sel_devs, sel_teste, inp_prazo):
                        w.on_value_change(lambda: update_preview())

                    update_preview()

    @ui.page("/tarefas/nova")
    def nova_tarefa_page(projeto_id: int | None = None) -> None:
        user = app.storage.user.get("user")
        if not user:
            ui.navigate.to("/login")
            return
        build_header_fn(user)

        projetos = _list_projects_simple()
        if not projetos:
            with ui.column().classes("p-6 max-w-2xl mx-auto gap-3"):
                ui.label("Nenhum projeto cadastrado ainda.").classes("text-lg font-bold")
                ui.button("Criar primeiro projeto", icon="add", on_click=lambda: ui.navigate.to("/projetos/novo")).classes(
                    "bg-slate-900 text-white"
                )
            return

        usuarios = list_active_users()
        nomes_usuarios = [u["nome_completo"] for u in usuarios]
        user_default = user.get("nome_completo", "")
        default_dev_list = [user_default] if user_default in nomes_usuarios else []

        proj_options = {p["id"]: f"{p['codigo']} — {p['nome']}" for p in projetos}
        default_proj_id = projeto_id if (projeto_id in proj_options) else projetos[0]["id"]

        with ui.column().classes("p-6 w-full max-w-7xl mx-auto gap-5"):
            with ui.row().classes("w-full items-center justify-between flex-wrap gap-3"):
                with ui.row().classes("items-center gap-3"):
                    ui.button(
                        icon="arrow_back",
                        on_click=lambda: ui.navigate.to(f"/projeto/{default_proj_id}" if projeto_id else "/kanban"),
                    ).props("flat round")
                    with ui.column().classes("gap-0"):
                        ui.label("Central de Cadastro • Nova Tarefa").classes("text-xs font-bold uppercase text-violet-700")
                        ui.label("Criar Tarefa").classes("text-2xl font-bold text-slate-800 leading-tight")
                ui.button(
                    "Criar Novo Projeto",
                    icon="create_new_folder",
                    on_click=lambda: ui.navigate.to("/projetos/novo"),
                ).props("outline")

            with ui.element("div").classes("w-full grid grid-cols-1 lg:grid-cols-12 gap-5 items-start"):
                with ui.column().classes("lg:col-span-8 w-full gap-4"):
                    with ui.card().classes("w-full p-5 rounded-xl bg-white shadow-sm border border-slate-200"):
                        with ui.row().classes("items-center gap-2 mb-3"):
                            ui.icon("task_alt", color="primary", size="sm")
                            ui.label("Dados da Tarefa").classes("text-base font-bold text-slate-800")

                        sel_projeto = ui.select(
                            options=proj_options,
                            value=default_proj_id,
                            label="Projeto *",
                        ).props("outlined dense").classes("w-full")

                        inp_titulo = ui.input(
                            "Título da Tarefa *",
                            placeholder="Ex.: Criar página de metas por coordenador",
                        ).props("outlined dense").classes("w-full mt-3")

                        with ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-3 gap-3 mt-3"):
                            sel_etapa = ui.select(
                                options=ETAPA_LABELS,
                                value="PROJETO",
                                label="Etapa inicial *",
                            ).props("outlined dense").classes("w-full")

                            sel_prio = ui.select(
                                options=PRIORIDADES,
                                value="Média",
                                label="Prioridade *",
                            ).props("outlined dense").classes("w-full")

                            sel_cat = ui.select(
                                options=CATEGORIAS,
                                value="Power BI / Dashboard",
                                label="Categoria",
                            ).props("outlined dense").classes("w-full")

                        with ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-3 gap-3 mt-3"):
                            sel_solicitante = ui.select(
                                options=nomes_usuarios,
                                label="Solicitante",
                                value=user_default if user_default in nomes_usuarios else None,
                                with_input=True,
                            ).props("outlined dense clearable").classes("w-full")

                            sel_devs = ui.select(
                                options=nomes_usuarios,
                                label="Desenvolvedor(es)",
                                value=default_dev_list,
                                multiple=True,
                            ).props("outlined dense use-chips").classes("w-full")

                            inp_prazo = ui.input("Prazo previsto (AAAA-MM-DD)").props("outlined dense").classes("w-full")
                            with inp_prazo.add_slot("append"):
                                with ui.icon("event").classes("cursor-pointer"):
                                    with ui.menu():
                                        ui.date().bind_value(inp_prazo)

                        inp_descricao = ui.textarea(
                            "Descrição detalhada",
                            placeholder="Explique o que precisa ser feito, critérios de aceite e regras...",
                        ).props("outlined autogrow").classes("w-full mt-3")

                        inp_obs = ui.textarea(
                            "Observações técnicas / Links úteis",
                            placeholder="Ex.: nome da view SQL, medida DAX relacionada, caminho de arquivo...",
                        ).props("outlined autogrow").classes("w-full mt-3")

                with ui.column().classes("lg:col-span-4 w-full gap-4 lg:sticky lg:top-20"):
                    preview_card = ui.card().classes("w-full p-5 rounded-xl bg-white shadow-sm border border-slate-200")

                    def update_task_preview():
                        preview_card.clear()
                        etapa = sel_etapa.value or "PROJETO"
                        prio = sel_prio.value or "Média"
                        et_cor = ETAPA_COLORS.get(etapa, "#00B8B8")
                        pr_cor = PRIORIDADE_COLORS.get(prio, "#3B82F6")
                        devs_txt = ", ".join(sel_devs.value or [])
                        with preview_card:
                            ui.label("PRÉ-VISUALIZAÇÃO DO CARD").classes("text-[10px] font-bold tracking-wider text-slate-400")
                            with ui.card().classes("w-full p-3 rounded-lg bg-slate-50 border border-slate-200 mt-2").style(
                                f"border-left: 4px solid {et_cor};"
                            ):
                                with ui.row().classes("w-full items-center justify-between"):
                                    ui.label("TASK-NOVA").classes("text-[11px] font-mono font-bold text-slate-500")
                                    ui.label(prio).classes(
                                        "text-[10px] font-semibold text-white px-2 py-0.5 rounded-full"
                                    ).style(f"background-color: {pr_cor};")
                                ui.label(inp_titulo.value or "Título da tarefa...").classes(
                                    "font-semibold text-sm text-slate-800 mt-1"
                                )
                                ui.label(sel_cat.value or "").classes("text-[11px] text-slate-500")
                                if devs_txt:
                                    ui.label(f"Dev(s): {devs_txt}").classes("text-[11px] text-slate-600 mt-1")
                                ui.label(ETAPA_LABELS.get(etapa, etapa)).classes(
                                    "text-[10px] font-bold mt-2"
                                ).style(f"color: {et_cor};")

                            def salvar_tarefa():
                                titulo = (inp_titulo.value or "").strip()
                                if not titulo:
                                    ui.notify("Informe o título da tarefa.", type="warning", position="top")
                                    return
                                pid = int(sel_projeto.value)
                                sol = str(sel_solicitante.value or "")
                                devs_sel = list(sel_devs.value or [])
                                _, codigo = _insert_task(
                                    actor_id=user["id"],
                                    projeto_id=pid,
                                    titulo=titulo,
                                    descricao=inp_descricao.value or "",
                                    solicitante=sol,
                                    desenvolvedores=devs_sel,
                                    prioridade=sel_prio.value or "Média",
                                    categoria=sel_cat.value or "Power BI / Dashboard",
                                    etapa_inicial=sel_etapa.value or "PROJETO",
                                    prazo_previsto=(inp_prazo.value or "").strip() or None,
                                    observacoes=inp_obs.value or "",
                                )
                                proj_label = proj_options.get(pid, f"Projeto #{pid}")
                                send_notification_email_async(
                                    assunto=f"[Gestão Projetos] Nova Tarefa: {codigo} — {titulo}",
                                    titulo_html=f"Nova Tarefa: {codigo} — {titulo}",
                                    corpo_linhas=[
                                        f"<strong>Projeto:</strong> {proj_label}",
                                        f"<strong>Etapa inicial:</strong> {ETAPA_LABELS.get(sel_etapa.value, sel_etapa.value)}",
                                        f"<strong>Prioridade:</strong> {sel_prio.value}",
                                        f"<strong>Solicitante:</strong> {sol or '—'}",
                                        f"<strong>Desenvolvedor(es):</strong> {', '.join(devs_sel) or '—'}",
                                        f"<strong>Criada por:</strong> {user.get('nome_completo', '')}",
                                    ],
                                    envolvidos_nomes=[sol, *devs_sel],
                                )
                                ui.notify(f"Tarefa {codigo} criada com sucesso!", type="positive", position="top")
                                ui.navigate.to(f"/projeto/{pid}")

                            ui.button("Salvar Tarefa", icon="check_circle", on_click=salvar_tarefa).classes(
                                "w-full mt-4 bg-slate-900 text-white"
                            ).props("size=md")
                            ui.button(
                                "Cancelar",
                                on_click=lambda: ui.navigate.to(f"/projeto/{sel_projeto.value}"),
                            ).props("flat color=grey").classes("w-full")

                    for w in (sel_projeto, inp_titulo, sel_etapa, sel_prio, sel_cat, sel_devs, inp_prazo):
                        w.on_value_change(lambda: update_task_preview())
                    update_task_preview()