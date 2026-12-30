import os
from datetime import datetime
from pathlib import Path
from nicegui import app, events, ui
import config
from dashboard_ui import register_dashboard_routes
from fastapi import Request
from fastapi.responses import RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware
from database.connection import get_connection, is_postgres
from database.migrations import init_database
from auth.users import authenticate_user
from database.security import decrypt_text
from cadastro_ui import (
    ensure_cadastro_schema,
    list_active_users,
    register_cadastro_routes,
    send_notification_email_async,
)
from usuarios_ui import (
    register_usuarios_routes,
    open_forgot_password_dialog,
    verify_otp_login,
)

# Inicializa o banco (Neon ou SQLite) e tabelas auxiliares da v2
init_database()
ensure_cadastro_schema()
ROTAS_PUBLICAS = {
    "/login",
    "/redefinir-senha",
    "/favicon.ico",
    "/api/cron/resumo-diario,"
}

PREFIXOS_PUBLICOS = (
    "/_nicegui",
    "/static",
    "/fonts",
)

app.add_static_files("/static", "static")


from relatorio_diario import enviar_resumo_diario_desenvolvedores

@app.post("/api/cron/resumo-diario")
async def cron_resumo_diario(request: Request):
    token_esperado = os.getenv("CRON_SECRET", "").strip()
    token_recebido = request.headers.get("X-Cron-Token", "").strip()
    if not token_esperado or token_recebido != token_esperado:
        return {"ok": False, "erro": "Não autorizado"}, 401
    resultado = enviar_resumo_diario_desenvolvedores()
    return {"ok": True, **resultado}

class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        # Libera recursos internos do NiceGUI e telas públicas
        if path in ROTAS_PUBLICAS or path.startswith(PREFIXOS_PUBLICOS):
            return await call_next(request)

        # Se não estiver logado, bloqueia e manda direto para o login
        if not app.storage.user.get("user"):
            return RedirectResponse(url="/login")

        return await call_next(request)


app.add_middleware(AuthMiddleware)

ANEXOS_DIR = Path("data") / "anexos"
ANEXOS_DIR.mkdir(parents=True, exist_ok=True)

ETAPAS = ["PROJETO", "DESENVOLVIMENTO", "FINALIZACAO", "CONCLUIDA"]
ETAPA_LABELS = {
    "PROJETO": "A Fazer / Backlog",
    "DESENVOLVIMENTO": "Desenvolvimento",
    "FINALIZACAO": "Validação",
    "CONCLUIDA": "Concluída",
}
ETAPA_COLORS = {
    "PROJETO": "#00B8B8",          # Turquesa
    "DESENVOLVIMENTO": "#7C3AED",  # Roxo
    "FINALIZACAO": "#F59E0B",      # Laranja (Validação)
    "CONCLUIDA": "#10B981",        # Verde
}
PRIORIDADES = ["Baixa", "Média", "Alta", "Crítica"]
IMPACTOS = ["Pessoal", "Setor", "Empresa"]
PRIORIDADE_COLORS = {
    "Crítica": "#EF4444",
    "Alta": "#F97316",
    "Média": "#3B82F6",
    "Baixa": "#94A3B8",
}

DRAG_STATE: dict[str, int | None] = {}


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    txt = str(value).strip().replace("Z", "")
    for fmt in (None, "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.fromisoformat(txt) if fmt is None else datetime.strptime(txt[:19], fmt)
        except ValueError:
            continue
    return None


def split_names(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [p.strip() for p in str(raw).split(",") if p.strip()]


def format_duration(start: datetime | None, end: datetime | None) -> str:
    if not start or not end:
        return "Aguardando"
    delta_sec = int((end - start).total_seconds())
    if delta_sec < 0:
        return "—"
    dias = delta_sec // 86400
    horas = (delta_sec % 86400) // 3600
    minutos = (delta_sec % 3600) // 60
    if dias > 0:
        return f"{dias}d {horas}h"
    if horas > 0:
        return f"{horas}h {minutos}m"
    return f"{max(minutos, 1)} min"


def format_dt_br(dt: datetime | None) -> str:
    if not dt:
        return "—"
    return dt.strftime("%d/%m/%Y %H:%M")


def compute_project_stage(total: int, dev: int, fin: int, conc: int) -> str:
    if total == 0:
        return "PROJETO"
    if conc == total:
        return "CONCLUIDA"
    if fin > 0:
        return "FINALIZACAO"
    if dev > 0 or conc > 0:
        return "DESENVOLVIMENTO"
    return "PROJETO"


def load_projects_with_stats() -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT p.id, p.codigo, p.nome,
                   d.solicitante, d.impacto,
                   d.desenvolvedor_responsavel, d.responsavel_teste,
                   COUNT(t.id) AS total_tarefas,
                   SUM(CASE WHEN t.etapa_atual = 'PROJETO' THEN 1 ELSE 0 END) AS backlog,
                   SUM(CASE WHEN t.etapa_atual = 'DESENVOLVIMENTO' THEN 1 ELSE 0 END) AS em_dev,
                   SUM(CASE WHEN t.etapa_atual = 'FINALIZACAO' THEN 1 ELSE 0 END) AS em_fin,
                   SUM(CASE WHEN t.etapa_atual = 'CONCLUIDA' THEN 1 ELSE 0 END) AS concluidas
            FROM projetos p
            LEFT JOIN projeto_detalhes d ON d.projeto_id = p.id
            LEFT JOIN tarefas t ON t.projeto_id = p.id
            GROUP BY p.id, p.codigo, p.nome,
                     d.solicitante, d.impacto,
                     d.desenvolvedor_responsavel, d.responsavel_teste
            ORDER BY p.id DESC
            """
        ).fetchall()

    projetos = []
    for r in rows:
        d = dict(r)
        total = int(d["total_tarefas"] or 0)
        dev = int(d["em_dev"] or 0)
        fin = int(d["em_fin"] or 0)
        conc = int(d["concluidas"] or 0)
        d["total_tarefas"] = total
        d["backlog"] = int(d["backlog"] or 0)
        d["em_dev"] = dev
        d["em_fin"] = fin
        d["concluidas"] = conc
        d["progresso"] = round((conc / total) * 100) if total > 0 else 0
        d["etapa_projeto"] = compute_project_stage(total, dev, fin, conc)
        projetos.append(d)
    return projetos


def load_project(projeto_id: int) -> dict | None:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT p.id, p.codigo, p.nome,
                   d.solicitante, d.impacto,
                   d.desenvolvedor_responsavel, d.responsavel_teste
            FROM projetos p
            LEFT JOIN projeto_detalhes d ON d.projeto_id = p.id
            WHERE p.id = ?
            """,
            (projeto_id,),
        ).fetchone()
    return dict(row) if row else None


def delete_project_db(projeto_id: int) -> None:
    """Apaga o projeto, suas tarefas, históricos, detalhes e anexos físicos."""
    anexos = load_project_attachments(projeto_id)
    for a in anexos:
        try:
            Path(a["caminho_arquivo"]).unlink(missing_ok=True)
        except Exception:
            pass

    with get_connection() as conn:
        if not is_postgres():
            conn.execute("PRAGMA foreign_keys = OFF")
        try:
            t_rows = conn.execute(
                "SELECT id FROM tarefas WHERE projeto_id = ?", (projeto_id,)
            ).fetchall()
            for tr in t_rows:
                tid = int(tr["id"])
                for tbl in ("tarefa_detalhes", "historico_etapas", "tarefa_anexos", "anexos"):
                    try:
                        conn.execute(f"DELETE FROM {tbl} WHERE tarefa_id = ?", (tid,))
                    except Exception:
                        pass
            conn.execute("DELETE FROM tarefas WHERE projeto_id = ?", (projeto_id,))
            conn.execute("DELETE FROM projeto_anexos WHERE projeto_id = ?", (projeto_id,))
            conn.execute("DELETE FROM projeto_detalhes WHERE projeto_id = ?", (projeto_id,))
            conn.execute("DELETE FROM projetos WHERE id = ?", (projeto_id,))
        finally:
            if not is_postgres():
                conn.execute("PRAGMA foreign_keys = ON")


def load_project_details(projeto_id: int) -> dict:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT solicitante, impacto, desenvolvedor_responsavel, responsavel_teste, atualizado_em
            FROM projeto_detalhes
            WHERE projeto_id = ?
            """,
            (projeto_id,),
        ).fetchone()
    if row:
        return dict(row)
    return {
        "solicitante": "",
        "impacto": "Setor",
        "desenvolvedor_responsavel": "",
        "responsavel_teste": "",
        "atualizado_em": None,
    }


def save_project_details(
    projeto_id: int,
    solicitante: str,
    impacto: str,
    devs_list: list[str],
    responsavel_teste: str,
) -> None:
    ts = now_iso()
    devs_txt = ", ".join(d.strip() for d in devs_list if d and d.strip())
    with get_connection() as conn:
        if is_postgres():
            conn.execute(
                """
                INSERT INTO projeto_detalhes (
                    projeto_id, solicitante, impacto,
                    desenvolvedor_responsavel, responsavel_teste, atualizado_em
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (projeto_id) DO UPDATE SET
                    solicitante = EXCLUDED.solicitante,
                    impacto = EXCLUDED.impacto,
                    desenvolvedor_responsavel = EXCLUDED.desenvolvedor_responsavel,
                    responsavel_teste = EXCLUDED.responsavel_teste,
                    atualizado_em = EXCLUDED.atualizado_em
                """,
                (
                    projeto_id,
                    solicitante.strip(),
                    impacto,
                    devs_txt,
                    responsavel_teste.strip(),
                    ts,
                ),
            )
        else:
            existing = conn.execute(
                "SELECT 1 FROM projeto_detalhes WHERE projeto_id = ?",
                (projeto_id,),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE projeto_detalhes
                    SET solicitante = ?, impacto = ?,
                        desenvolvedor_responsavel = ?, responsavel_teste = ?,
                        atualizado_em = ?
                    WHERE projeto_id = ?
                    """,
                    (
                        solicitante.strip(),
                        impacto,
                        devs_txt,
                        responsavel_teste.strip(),
                        ts,
                        projeto_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO projeto_detalhes (
                        projeto_id, solicitante, impacto,
                        desenvolvedor_responsavel, responsavel_teste, atualizado_em
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        projeto_id,
                        solicitante.strip(),
                        impacto,
                        devs_txt,
                        responsavel_teste.strip(),
                        ts,
                    ),
                )


def load_project_attachments(projeto_id: int) -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, nome_original, caminho_arquivo, extensao, tamanho_bytes, enviado_por, enviado_em
            FROM projeto_anexos
            WHERE projeto_id = ?
            ORDER BY id DESC
            """,
            (projeto_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def save_project_attachment(
    projeto_id: int,
    nome_original: str,
    content: bytes,
    enviado_por: str,
) -> None:
    proj_dir = ANEXOS_DIR / f"projeto_{projeto_id}"
    proj_dir.mkdir(parents=True, exist_ok=True)
    ext = Path(nome_original).suffix.lower()
    safe_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{Path(nome_original).name}"
    file_path = proj_dir / safe_name
    file_path.write_bytes(content)

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO projeto_anexos (
                projeto_id, nome_original, caminho_arquivo, extensao,
                tamanho_bytes, enviado_por, enviado_em
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                projeto_id,
                nome_original,
                str(file_path),
                ext,
                len(content),
                enviado_por,
                now_iso(),
            ),
        )


def delete_project_attachment(anexo_id: int, caminho_arquivo: str) -> None:
    p = Path(caminho_arquivo)
    if p.exists():
        p.unlink(missing_ok=True)
    with get_connection() as conn:
        conn.execute("DELETE FROM projeto_anexos WHERE id = ?", (anexo_id,))


def load_tasks(projeto_id: int | None = None) -> list[dict]:
    with get_connection() as conn:
        if projeto_id is not None:
            rows = conn.execute(
                """
                SELECT t.id, t.codigo, t.projeto_id, t.titulo, t.prioridade,
                       t.categoria, t.etapa_atual, t.prazo_previsto, t.percentual_conclusao,
                       t.data_cadastro, t.data_entrada_dev, t.data_entrada_finalizacao,
                       t.ultima_atualizacao, t.solicitante,
                       td.desenvolvedores,
                       p.codigo AS projeto_codigo, p.nome AS projeto_nome
                FROM tarefas t
                LEFT JOIN tarefa_detalhes td ON td.tarefa_id = t.id
                LEFT JOIN projetos p ON p.id = t.projeto_id
                WHERE t.projeto_id = ?
                ORDER BY t.id DESC
                """,
                (projeto_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT t.id, t.codigo, t.projeto_id, t.titulo, t.prioridade,
                       t.categoria, t.etapa_atual, t.prazo_previsto, t.percentual_conclusao,
                       t.data_cadastro, t.data_entrada_dev, t.data_entrada_finalizacao,
                       t.ultima_atualizacao, t.solicitante,
                       td.desenvolvedores,
                       p.codigo AS projeto_codigo, p.nome AS projeto_nome
                FROM tarefas t
                LEFT JOIN tarefa_detalhes td ON td.tarefa_id = t.id
                LEFT JOIN projetos p ON p.id = t.projeto_id
                ORDER BY t.id DESC
                """
            ).fetchall()
    return [dict(r) for r in rows]


def save_task_developers(tarefa_id: int, devs_list: list[str]) -> None:
    devs_txt = ", ".join(d.strip() for d in devs_list if d and d.strip())
    ts = now_iso()
    with get_connection() as conn:
        if is_postgres():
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
            conn.execute(
                """
                INSERT OR REPLACE INTO tarefa_detalhes (tarefa_id, desenvolvedores, atualizado_em)
                VALUES (?, ?, ?)
                """,
                (tarefa_id, devs_txt, ts),
            )


def compute_project_timings(projeto_id: int) -> dict:
    tarefas = load_tasks(projeto_id)
    cad_dates = [parse_dt(t.get("data_cadastro")) for t in tarefas if parse_dt(t.get("data_cadastro"))]
    dev_dates = [parse_dt(t.get("data_entrada_dev")) for t in tarefas if parse_dt(t.get("data_entrada_dev"))]
    val_dates = [
        parse_dt(t.get("data_entrada_finalizacao"))
        for t in tarefas
        if parse_dt(t.get("data_entrada_finalizacao"))
    ]
    conc_dates = [
        parse_dt(t.get("ultima_atualizacao"))
        for t in tarefas
        if t.get("etapa_atual") == "CONCLUIDA" and parse_dt(t.get("ultima_atualizacao"))
    ]

    todas_concluidas = bool(tarefas) and all(t.get("etapa_atual") == "CONCLUIDA" for t in tarefas)

    dt_cad = min(cad_dates) if cad_dates else None
    dt_dev = min(dev_dates) if dev_dates else None
    dt_val = min(val_dates) if val_dates else None
    dt_conc = max(conc_dates) if (todas_concluidas and conc_dates) else None

    agora = datetime.now()
    fim_cad_dev = dt_dev or (agora if dt_cad and not dt_conc else dt_conc)
    fim_dev_val = dt_val or (agora if dt_dev and not dt_conc else dt_conc)
    fim_val_conc = dt_conc or (agora if dt_val and not todas_concluidas else None)

    return {
        "dt_cad": dt_cad,
        "dt_dev": dt_dev,
        "dt_val": dt_val,
        "dt_conc": dt_conc,
        "todas_concluidas": todas_concluidas,
        "dur_cad_dev": format_duration(dt_cad, fim_cad_dev) if dt_cad else "—",
        "dur_dev_val": format_duration(dt_dev, fim_dev_val) if dt_dev else "—",
        "dur_val_conc": format_duration(dt_val, fim_val_conc) if dt_val else "—",
        "dur_total": format_duration(dt_cad, dt_conc or agora) if dt_cad else "—",
    }


def update_task_stage_quick(tarefa_id: int, nova_etapa: str, actor_name: str = "") -> None:
    """Atualiza etapa, grava datas e dispara e-mail se houve avanço ou retrocesso."""
    ts = now_iso()
    pct = 100 if nova_etapa == "CONCLUIDA" else (80 if nova_etapa == "FINALIZACAO" else (40 if nova_etapa == "DESENVOLVIMENTO" else 0))

    with get_connection() as conn:
        old = conn.execute(
            """
            SELECT t.codigo, t.titulo, t.etapa_atual, t.solicitante, t.projeto_id,
                   td.desenvolvedores,
                   p.codigo AS proj_cod, p.nome AS proj_nome,
                   pd.solicitante AS proj_sol, pd.desenvolvedor_responsavel AS proj_devs,
                   pd.responsavel_teste AS proj_teste
            FROM tarefas t
            LEFT JOIN tarefa_detalhes td ON td.tarefa_id = t.id
            LEFT JOIN projetos p ON p.id = t.projeto_id
            LEFT JOIN projeto_detalhes pd ON pd.projeto_id = t.projeto_id
            WHERE t.id = ?
            """,
            (tarefa_id,),
        ).fetchone()

        if not old:
            return
        etapa_anterior = old["etapa_atual"]
        if etapa_anterior == nova_etapa:
            return

        if nova_etapa == "DESENVOLVIMENTO":
            conn.execute(
                """
                UPDATE tarefas
                SET etapa_atual = ?, percentual_conclusao = ?, ultima_atualizacao = ?,
                    data_entrada_dev = COALESCE(data_entrada_dev, ?)
                WHERE id = ?
                """,
                (nova_etapa, pct, ts, ts, tarefa_id),
            )
        elif nova_etapa == "FINALIZACAO":
            conn.execute(
                """
                UPDATE tarefas
                SET etapa_atual = ?, percentual_conclusao = ?, ultima_atualizacao = ?,
                    data_entrada_finalizacao = COALESCE(data_entrada_finalizacao, ?)
                WHERE id = ?
                """,
                (nova_etapa, pct, ts, ts, tarefa_id),
            )
        else:
            conn.execute(
                """
                UPDATE tarefas
                SET etapa_atual = ?, percentual_conclusao = ?, ultima_atualizacao = ?
                WHERE id = ?
                """,
                (nova_etapa, pct, ts, tarefa_id),
            )

    idx_ant = ETAPAS.index(etapa_anterior) if etapa_anterior in ETAPAS else 0
    idx_nov = ETAPAS.index(nova_etapa) if nova_etapa in ETAPAS else 0
    movimento = "Avanço de Etapa" if idx_nov > idx_ant else "Retrocesso de Etapa"

    envolvidos = [
        old["solicitante"] or "",
        old["proj_sol"] or "",
        old["proj_teste"] or "",
        *split_names(old["desenvolvedores"]),
        *split_names(old["proj_devs"]),
    ]

    send_notification_email_async(
        assunto=f"[Gestão Projetos] {movimento}: {old['codigo']} ({ETAPA_LABELS.get(nova_etapa, nova_etapa)})",
        titulo_html=f"{movimento} — {old['codigo']}",
        corpo_linhas=[
            f"<strong>Projeto:</strong> {old['proj_cod'] or ''} — {old['proj_nome'] or ''}",
            f"<strong>Tarefa:</strong> {old['titulo']}",
            f"<strong>De:</strong> {ETAPA_LABELS.get(etapa_anterior, etapa_anterior)} → <strong>Para:</strong> {ETAPA_LABELS.get(nova_etapa, nova_etapa)}",
            f"<strong>Movido por:</strong> {actor_name or 'Usuário'}",
        ],
        envolvidos_nomes=envolvidos,
    )


def escalate_task_priority(tarefa_id: int, prioridade_atual: str) -> str:
    if prioridade_atual in PRIORIDADES:
        idx = PRIORIDADES.index(prioridade_atual)
        nova = PRIORIDADES[min(idx + 1, len(PRIORIDADES) - 1)]
    else:
        nova = "Alta"
    with get_connection() as conn:
        conn.execute(
            "UPDATE tarefas SET prioridade = ?, ultima_atualizacao = ? WHERE id = ?",
            (nova, now_iso(), tarefa_id),
        )
    return nova


def build_header(user: dict) -> None:
    ui.add_head_html("""
        <style>
            body { background-color: #F4F6FA; font-family: 'Inter', system-ui, sans-serif; }
            .kanban-card { cursor: grab; user-select: none; transition: transform 0.12s ease, box-shadow 0.12s ease; }
            .kanban-card:active { cursor: grabbing; opacity: 0.78; transform: scale(0.98); }
            .kanban-dropzone { min-height: 280px; transition: background-color 0.15s ease, outline 0.15s ease; }
            .kanban-dropzone.drag-over { background-color: #E0F2FE !important; outline: 2px dashed #0284C7; }
        </style>
        <script>
            window.gpDragTaskId = null;
            function gpDragStart(ev, taskId) {
                window.gpDragTaskId = taskId;
                ev.dataTransfer.setData('text/plain', String(taskId));
                ev.dataTransfer.effectAllowed = 'move';
            }
            function gpDragOver(ev) {
                ev.preventDefault();
                ev.dataTransfer.dropEffect = 'move';
            }
            function gpGetDroppedId(ev) {
                const raw = ev.dataTransfer.getData('text/plain');
                return raw || (window.gpDragTaskId ? String(window.gpDragTaskId) : '');
            }
        </script>
    """)

    def logout():
        app.storage.user.clear()
        ui.navigate.to("/login")

    with ui.header().classes("bg-slate-900 text-white items-center justify-between px-6 h-14 shadow-md"):
        with ui.row().classes("items-center gap-3 no-wrap cursor-pointer").on(
            "click", lambda: ui.navigate.to("/")
        ):
            ui.image("/static/sakamoto_logo.png").classes(
                "h-8 w-auto object-contain mix-blend-screen"
            )
            ui.element("div").classes("h-5 w-px bg-slate-600 hidden sm:block")
            ui.label("Gestão de Projetos - Sakamoto").classes(
                "text-sm md:text-base font-bold text-white whitespace-nowrap"
            )

        with ui.row().classes("items-center gap-3 no-wrap"):
            ui.button("DASHBOARD", on_click=lambda: ui.navigate.to("/")).props(
                "flat dense color=white"
            ).classes("text-xs font-bold")
            ui.button("KANBAN DE PROJETOS", on_click=lambda: ui.navigate.to("/kanban")).props(
                "flat dense color=white"
            ).classes("text-xs font-bold")
            ui.button("LISTA DE PROJETOS", on_click=lambda: ui.navigate.to("/projetos")).props(
                "flat dense color=white"
            ).classes("text-xs font-bold")
            ui.button("USUÁRIOS", on_click=lambda: ui.navigate.to("/usuarios")).props(
                "flat dense color=white"
            ).classes("text-xs font-bold")
            ui.button("+ NOVO PROJETO", on_click=lambda: ui.navigate.to("/projetos/novo")).props(
                "unelevated dense"
            ).classes("bg-[#0d9488] text-white text-xs font-bold px-3 rounded")

            ui.separator().props("vertical color=grey-7").classes("mx-1 h-5")
            ui.label(user.get("nome_completo", "")).classes("text-sm text-slate-300 whitespace-nowrap")
            ui.button("SAIR", icon="logout", on_click=logout).props("flat dense color=red-3").classes(
                "text-xs font-bold"
            )


def open_delete_project_dialog(projeto_id: int, codigo: str, nome: str, on_deleted_cb) -> None:
    """Diálogo de confirmação para excluir projeto."""
    with ui.dialog() as dlg, ui.card().classes("w-[420px] p-6 rounded-2xl"):
        with ui.row().classes("items-center gap-2 text-red-600"):
            ui.icon("warning", size="sm")
            ui.label("Apagar Projeto").classes("text-lg font-bold")
        ui.label(
            f"Tem certeza que deseja apagar o projeto {codigo} — {nome}? "
            "Todas as tarefas e anexos vinculados serão removidos permanentemente."
        ).classes("text-sm text-slate-600 mt-2")

        def confirmar():
            delete_project_db(projeto_id)
            dlg.close()
            ui.notify(f"Projeto {codigo} apagado com sucesso.", type="info", position="top")
            on_deleted_cb()

        with ui.row().classes("w-full justify-end gap-2 mt-5"):
            ui.button("Cancelar", on_click=dlg.close).props("flat color=grey")
            ui.button("Apagar", icon="delete", on_click=confirmar).classes("bg-red-600 text-white")

    dlg.open()


def render_task_kanban_board(projeto_id: int, user: dict, on_change_cb=None):
    """Kanban de TAREFAS dentro de um projeto, com drag-and-drop confiável, edição de devs e modal de detalhes."""
    session_key = f"{user['id']}:proj:{projeto_id}"
    board_grid = ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4 items-start")
    nomes_usuarios = [u["nome_completo"] for u in list_active_users()]

    def move_task(tarefa_id: int, nova_etapa: str) -> None:
        update_task_stage_quick(tarefa_id, nova_etapa, actor_name=user.get("nome_completo", ""))
        ui.notify(
            f"Tarefa movida para {ETAPA_LABELS[nova_etapa]}!",
            type="positive",
            position="bottom-right",
        )
        draw()
        if on_change_cb:
            on_change_cb()

    def escalate_task(tarefa_id: int, prio_atual: str) -> None:
        nova = escalate_task_priority(tarefa_id, prio_atual)
        ui.notify(f"Prioridade escalonada para {nova}!", type="warning", position="bottom-right")
        draw()
        if on_change_cb:
            on_change_cb()

    def open_task_devs_dialog(t: dict) -> None:
        atuais = split_names(t.get("desenvolvedores"))
        with ui.dialog() as dlg, ui.card().classes("w-[420px] p-6 rounded-2xl"):
            ui.label(f"Desenvolvedores — {t['codigo']}").classes("text-base font-bold text-slate-800")
            ui.label(t["titulo"]).classes("text-xs text-slate-500 mb-3")
            sel = ui.select(
                options=nomes_usuarios,
                value=[n for n in atuais if n in nomes_usuarios],
                label="Selecione um ou mais desenvolvedores",
                multiple=True,
            ).props("outlined dense use-chips").classes("w-full")

            def salvar():
                save_task_developers(int(t["id"]), list(sel.value or []))
                dlg.close()
                ui.notify("Desenvolvedores da tarefa atualizados!", type="positive", position="bottom-right")
                draw()

            with ui.row().classes("w-full justify-end gap-2 mt-4"):
                ui.button("Cancelar", on_click=dlg.close).props("flat color=grey")
                ui.button("Salvar", on_click=salvar).classes("bg-slate-900 text-white")
        dlg.open()

    def open_task_detail_dialog(t: dict) -> None:
        desc_raw = t.get("descricao_enc")
        obs_raw = t.get("observacoes_enc")
        try:
            descricao = decrypt_text(desc_raw) if desc_raw else ""
        except Exception:
            descricao = str(desc_raw or "")
        try:
            observacoes = decrypt_text(obs_raw) if obs_raw else ""
        except Exception:
            observacoes = str(obs_raw or "")

        anexos = load_project_attachments(projeto_id)
        etapa_t = t.get("etapa_atual") or "PROJETO"
        et_cor = ETAPA_COLORS.get(etapa_t, "#00B8B8")
        prio_t = t.get("prioridade") or "Média"
        pr_cor = PRIORIDADE_COLORS.get(prio_t, "#3B82F6")

        with ui.dialog() as dlg, ui.card().classes("w-full max-w-2xl p-6 rounded-2xl gap-4"):
            with ui.row().classes("w-full items-start justify-between gap-2"):
                with ui.column().classes("gap-1"):
                    with ui.row().classes("items-center gap-2"):
                        ui.label(t["codigo"]).classes("text-xs font-mono font-bold text-slate-500")
                        ui.label(ETAPA_LABELS.get(etapa_t, etapa_t)).classes(
                            "text-[10px] font-bold text-white px-2 py-0.5 rounded-full"
                        ).style(f"background-color: {et_cor};")
                        ui.label(prio_t).classes(
                            "text-[10px] font-bold text-white px-2 py-0.5 rounded-full"
                        ).style(f"background-color: {pr_cor};")
                    ui.label(t["titulo"]).classes("text-lg font-bold text-slate-800")
                ui.button(icon="close", on_click=dlg.close).props("flat round dense")

            with ui.element("div").classes(
                "w-full grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs text-slate-600 bg-slate-50 p-3 rounded-lg"
            ):
                ui.label(f"Solicitante: {t.get('solicitante') or '—'}")
                ui.label(f"Dev(s): {t.get('desenvolvedores') or '—'}")
                ui.label(f"Prazo: {str(t.get('prazo_previsto') or '—')[:10]}")

            with ui.column().classes("w-full gap-1"):
                ui.label("Descrição / O que deve ser feito").classes("text-xs font-bold uppercase text-slate-500")
                ui.label(descricao or "Nenhuma descrição informada.").classes(
                    "text-sm text-slate-700 whitespace-pre-wrap bg-slate-50 p-3 rounded-lg w-full border border-slate-100"
                )

            if observacoes:
                with ui.column().classes("w-full gap-1"):
                    ui.label("Observações técnicas / Links").classes("text-xs font-bold uppercase text-slate-500")
                    ui.label(observacoes).classes(
                        "text-sm text-slate-700 whitespace-pre-wrap bg-amber-50/60 p-3 rounded-lg w-full border border-amber-100"
                    )

            with ui.column().classes("w-full gap-1"):
                ui.label(f"Anexos do Projeto ({len(anexos)})").classes("text-xs font-bold uppercase text-slate-500")
                if not anexos:
                    ui.label("Nenhum anexo neste projeto.").classes("text-xs text-slate-400 italic")
                else:
                    for a in anexos:
                        path_arq = a["caminho_arquivo"]
                        with ui.row().classes(
                            "w-full items-center justify-between px-3 py-1.5 rounded-lg bg-slate-50 border border-slate-200"
                        ):
                            ui.label(a["nome_original"]).classes("text-xs font-medium text-slate-700 truncate")
                            ui.button(
                                "Baixar",
                                icon="download",
                                on_click=lambda p=path_arq, n=a["nome_original"]: ui.download(p, n),
                            ).props("flat dense size=xs color=primary")

            with ui.row().classes("w-full justify-end mt-2"):
                ui.button("Fechar", on_click=dlg.close).classes("bg-slate-900 text-white")

        dlg.open()

    def draw() -> None:
        board_grid.clear()
        tarefas = load_tasks(projeto_id)
        with board_grid:
            for etapa in ETAPAS:
                cor = ETAPA_COLORS[etapa]
                col_tasks = [t for t in tarefas if t["etapa_atual"] == etapa]

                with ui.column().classes("w-full bg-white rounded-xl shadow-sm overflow-hidden gap-0"):
                    with ui.row().classes("w-full px-4 py-3 items-center justify-between text-white").style(
                        f"background-color: {cor};"
                    ):
                        ui.label(ETAPA_LABELS[etapa]).classes("font-bold text-sm tracking-wide")
                        ui.label(str(len(col_tasks))).classes(
                            "text-xs font-bold bg-white/25 px-2 py-0.5 rounded-full"
                        )
                    ui.element("div").style(
                        f"width:0;height:0;margin:0 auto;"
                        f"border-left:8px solid transparent;"
                        f"border-right:8px solid transparent;"
                        f"border-top:8px solid {cor};"
                    )

                    dropzone = ui.column().classes("kanban-dropzone w-full p-3 gap-2.5 bg-slate-50")
                    dropzone.on("dragover", js_handler="(ev) => gpDragOver(ev)")
                    dropzone.on(
                        "dragenter.prevent",
                        lambda e, dz=dropzone: dz.classes(add="drag-over"),
                    )
                    dropzone.on(
                        "dragleave",
                        lambda e, dz=dropzone: dz.classes(remove="drag-over"),
                    )
                    dropzone.on(
                        "drop",
                        lambda e, et=etapa, dz=dropzone: (
                            dz.classes(remove="drag-over"),
                            _handle_drop_event(e, et),
                        ),
                        js_handler="(ev) => { ev.preventDefault(); emit({task_id: gpGetDroppedId(ev)}); }",
                    )

                    with dropzone:
                        if not col_tasks:
                            ui.label("Arraste uma tarefa para cá").classes(
                                "text-xs text-slate-400 italic text-center w-full py-6"
                            )
                        for t in col_tasks:
                            prio = t.get("prioridade") or "Média"
                            prio_cor = PRIORIDADE_COLORS.get(prio, "#64748B")
                            devs_txt = t.get("desenvolvedores") or ""
                            card = (
                                ui.card()
                                .classes(
                                    "kanban-card w-full p-3 rounded-lg bg-white shadow-sm "
                                    "hover:shadow-md border border-slate-100"
                                )
                                .style(f"border-left: 4px solid {cor};")
                                .props("draggable=true")
                            )
                            card.on(
                                "dragstart",
                                lambda e, tid=t["id"]: DRAG_STATE.__setitem__(session_key, tid),
                                js_handler=f"(ev) => {{ gpDragStart(ev, {int(t['id'])}); emit(); }}",
                            )

                            with card:
                                with ui.row().classes("w-full items-center justify-between gap-2"):
                                    ui.label(t["codigo"]).classes(
                                        "text-[11px] font-mono font-bold text-slate-500"
                                    )
                                    ui.label(prio).classes(
                                        "text-[10px] font-semibold text-white px-2 py-0.5 rounded-full"
                                    ).style(f"background-color: {prio_cor};")

                                ui.label(t["titulo"]).classes(
                                    "font-semibold text-sm text-slate-800 leading-snug mt-1 "
                                    "cursor-pointer hover:text-cyan-700 hover:underline"
                                ).on("click", lambda tk=t: open_task_detail_dialog(tk))
                                ui.label(t.get("categoria") or "").classes("text-[11px] text-slate-500")

                                with ui.row().classes("items-center gap-1 mt-1 text-slate-500 cursor-pointer").on(
                                    "click", lambda tk=t: open_task_devs_dialog(tk)
                                ):
                                    ui.icon("group", size="14px")
                                    ui.label(devs_txt or "Definir dev(s)").classes("text-[11px] truncate")

                                if t.get("prazo_previsto"):
                                    with ui.row().classes("items-center gap-1 mt-0.5 text-slate-400"):
                                        ui.icon("event", size="14px")
                                        ui.label(str(t["prazo_previsto"])[:10]).classes("text-[11px]")

                                ui.separator().classes("my-2")
                                with ui.row().classes("w-full items-center justify-between gap-1"):
                                    if etapa == "PROJETO":
                                        ui.button(
                                            "Iniciar",
                                            icon="play_arrow",
                                            on_click=lambda tid=t["id"]: move_task(tid, "DESENVOLVIMENTO"),
                                        ).props("flat dense size=xs color=deep-purple")
                                    elif etapa == "DESENVOLVIMENTO":
                                        with ui.row().classes("gap-0"):
                                            ui.button(
                                                icon="arrow_back",
                                                on_click=lambda tid=t["id"]: move_task(tid, "PROJETO"),
                                            ).props("flat dense round size=xs color=grey").tooltip("Voltar p/ Backlog")
                                            ui.button(
                                                "Validar",
                                                icon="fact_check",
                                                on_click=lambda tid=t["id"]: move_task(tid, "FINALIZACAO"),
                                            ).props("flat dense size=xs color=orange")
                                    elif etapa == "FINALIZACAO":
                                        with ui.row().classes("gap-0"):
                                            ui.button(
                                                icon="arrow_back",
                                                on_click=lambda tid=t["id"]: move_task(tid, "DESENVOLVIMENTO"),
                                            ).props("flat dense round size=xs color=grey").tooltip("Voltar p/ Dev")
                                            ui.button(
                                                "Concluir",
                                                icon="check_circle",
                                                on_click=lambda tid=t["id"]: move_task(tid, "CONCLUIDA"),
                                            ).props("flat dense size=xs color=positive")
                                    elif etapa == "CONCLUIDA":
                                        ui.button(
                                            "Reabrir",
                                            icon="replay",
                                            on_click=lambda tid=t["id"]: move_task(tid, "DESENVOLVIMENTO"),
                                        ).props("flat dense size=xs color=primary")

                                    with ui.row().classes("gap-0"):
                                        ui.button(
                                            icon="visibility",
                                            on_click=lambda tk=t: open_task_detail_dialog(tk),
                                        ).props("flat dense round size=xs color=primary").tooltip("Ver descrição e anexos")
                                        if prio != "Crítica" and etapa != "CONCLUIDA":
                                            ui.button(
                                                icon="priority_high",
                                                on_click=lambda tid=t["id"], pr=prio: escalate_task(tid, pr),
                                            ).props("flat dense round size=xs color=red").tooltip("Escalonar prioridade")
                                        if etapa != "CONCLUIDA":
                                            ui.button(
                                                icon="done_all",
                                                on_click=lambda tid=t["id"]: move_task(tid, "CONCLUIDA"),
                                            ).props("flat dense round size=xs color=positive").tooltip("Concluir agora")

    def _handle_drop_event(e, nova_etapa: str) -> None:
        raw_id = None
        if hasattr(e, "args") and isinstance(e.args, dict):
            raw_id = e.args.get("task_id")
        if raw_id and str(raw_id).isdigit():
            tarefa_id = int(raw_id)
        else:
            tarefa_id = DRAG_STATE.pop(session_key, None)
        if not tarefa_id:
            return
        DRAG_STATE.pop(session_key, None)
        move_task(tarefa_id, nova_etapa)

    draw()
    return draw


def render_project_info_tab(projeto_id: int, user: dict, on_save_cb=None) -> None:
    """Aba Informações do Projeto: tempos por etapa, responsáveis da tabela usuarios e anexos."""
    detalhes = load_project_details(projeto_id)
    tempos = compute_project_timings(projeto_id)
    nomes_usuarios = [u["nome_completo"] for u in list_active_users()]

    dev_atuais = [n for n in split_names(detalhes.get("desenvolvedor_responsavel")) if n in nomes_usuarios]
    sol_atual = detalhes.get("solicitante") if detalhes.get("solicitante") in nomes_usuarios else None
    tst_atual = detalhes.get("responsavel_teste") if detalhes.get("responsavel_teste") in nomes_usuarios else None

    with ui.column().classes("w-full gap-5"):
        # 1. Tempos
        with ui.card().classes("w-full p-5 rounded-xl bg-white shadow-sm border border-slate-100"):
            with ui.row().classes("w-full items-center justify-between mb-3"):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("schedule", color="primary", size="sm")
                    ui.label("Tempo do Projeto por Etapa").classes("text-base font-bold text-slate-800")
                status_txt = "Concluído" if tempos["todas_concluidas"] else "Em andamento"
                status_cor = "#10B981" if tempos["todas_concluidas"] else "#3B82F6"
                ui.label(f"{status_txt} • Total: {tempos['dur_total']}").classes(
                    "text-xs font-bold text-white px-3 py-1 rounded-full"
                ).style(f"background-color:{status_cor};")

            cards_tempo = [
                ("Cadastro → Dev", tempos["dur_cad_dev"], f"Cadastro: {format_dt_br(tempos['dt_cad'])}", "#00B8B8"),
                ("Desenvolvimento", tempos["dur_dev_val"], f"Início Dev: {format_dt_br(tempos['dt_dev'])}", "#7C3AED"),
                ("Validação (Teste)", tempos["dur_val_conc"], f"Entrada: {format_dt_br(tempos['dt_val'])}", "#F59E0B"),
                ("Conclusão", format_dt_br(tempos["dt_conc"]), f"Tempo Total: {tempos['dur_total']}", "#10B981"),
            ]
            with ui.element("div").classes("w-full grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3"):
                for label, valor, sub, cor in cards_tempo:
                    with ui.card().classes("p-4 rounded-lg bg-slate-50 shadow-none border border-slate-200").style(
                        f"border-top: 4px solid {cor};"
                    ):
                        ui.label(label).classes("text-xs font-bold uppercase text-slate-500")
                        ui.label(valor).classes("text-xl font-bold text-slate-800 mt-1")
                        ui.label(sub).classes("text-[11px] text-slate-500 mt-1")

        # 2. Ficha do Projeto (listas vindas da tabela usuarios)
        with ui.card().classes("w-full p-5 rounded-xl bg-white shadow-sm border border-slate-100"):
            with ui.row().classes("items-center gap-2 mb-3"):
                ui.icon("badge", color="primary", size="sm")
                ui.label("Ficha do Projeto").classes("text-base font-bold text-slate-800")

            with ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-2 gap-4"):
                sel_solicitante = ui.select(
                    options=nomes_usuarios,
                    label="Solicitante",
                    value=sol_atual,
                    with_input=True,
                ).props("outlined dense clearable").classes("w-full")

                sel_impacto = ui.select(
                    options=IMPACTOS,
                    label="Impacto",
                    value=detalhes.get("impacto") if detalhes.get("impacto") in IMPACTOS else "Setor",
                ).props("outlined dense").classes("w-full")

                sel_devs = ui.select(
                    options=nomes_usuarios,
                    label="Desenvolvedor(es) Responsável(is)",
                    value=dev_atuais,
                    multiple=True,
                ).props("outlined dense use-chips").classes("w-full")

                sel_teste = ui.select(
                    options=nomes_usuarios,
                    label="Responsável Teste (Validação)",
                    value=tst_atual,
                    with_input=True,
                ).props("outlined dense clearable").classes("w-full")

            def salvar_ficha():
                save_project_details(
                    projeto_id=projeto_id,
                    solicitante=str(sel_solicitante.value or ""),
                    impacto=sel_impacto.value or "Setor",
                    devs_list=list(sel_devs.value or []),
                    responsavel_teste=str(sel_teste.value or ""),
                )
                ui.notify("Informações do projeto salvas!", type="positive", position="bottom-right")
                if on_save_cb:
                    on_save_cb()

            with ui.row().classes("w-full items-center justify-between mt-4"):
                upd = parse_dt(detalhes.get("atualizado_em"))
                ui.label(f"Última atualização: {format_dt_br(upd)}" if upd else "Ainda não preenchido").classes(
                    "text-xs text-slate-400"
                )
                ui.button("Salvar Informações", icon="save", on_click=salvar_ficha).classes(
                    "bg-slate-900 text-white"
                )

        # 3. Anexos
        with ui.card().classes("w-full p-5 rounded-xl bg-white shadow-sm border border-slate-100"):
            with ui.row().classes("items-center gap-2 mb-1"):
                ui.icon("attach_file", color="primary", size="sm")
                ui.label("Anexos do Projeto").classes("text-base font-bold text-slate-800")
            ui.label("Formatos aceitos: PNG, JPEG, PDF e Excel (.xlsx, .xls, .csv)").classes(
                "text-xs text-slate-500 mb-3"
            )

            anexos_list_container = ui.column().classes("w-full gap-2 mt-3")

            def render_anexos():
                anexos_list_container.clear()
                anexos = load_project_attachments(projeto_id)
                with anexos_list_container:
                    if not anexos:
                        ui.label("Nenhum arquivo anexado neste projeto ainda.").classes(
                            "text-xs text-slate-400 italic py-2"
                        )
                        return
                    for a in anexos:
                        kb = max(round((a.get("tamanho_bytes") or 0) / 1024, 1), 0.1)
                        ext = (a.get("extensao") or "").replace(".", "").upper() or "ARQ"
                        dt_env = format_dt_br(parse_dt(a.get("enviado_em")))
                        with ui.row().classes(
                            "w-full items-center justify-between px-3 py-2 rounded-lg bg-slate-50 "
                            "border border-slate-200 gap-3 flex-wrap"
                        ):
                            with ui.row().classes("items-center gap-3 min-w-0 flex-1"):
                                ui.label(ext).classes(
                                    "text-[10px] font-bold bg-slate-800 text-white px-2 py-0.5 rounded"
                                )
                                with ui.column().classes("gap-0 min-w-0"):
                                    ui.label(a["nome_original"]).classes(
                                        "text-sm font-medium text-slate-800 truncate"
                                    )
                                    ui.label(f"{kb} KB • {a.get('enviado_por') or ''} • {dt_env}").classes(
                                        "text-[11px] text-slate-500"
                                    )
                            with ui.row().classes("items-center gap-1"):
                                path_arq = a["caminho_arquivo"]
                                ui.button(
                                    icon="download",
                                    on_click=lambda p=path_arq, n=a["nome_original"]: ui.download(p, n),
                                ).props("flat round dense color=primary").tooltip("Baixar arquivo")
                                ui.button(
                                    icon="delete",
                                    on_click=lambda aid=a["id"], p=path_arq: (
                                        delete_project_attachment(aid, p),
                                        ui.notify("Anexo removido.", type="info", position="bottom-right"),
                                        render_anexos(),
                                    ),
                                ).props("flat round dense color=negative").tooltip("Excluir anexo")

            async def handle_upload(e: events.UploadEventArguments):
                if hasattr(e, "file"):
                    nome = e.file.name
                    data = await e.file.read()
                else:
                    nome = e.name
                    data = e.content.read()
                save_project_attachment(
                    projeto_id=projeto_id,
                    nome_original=nome,
                    content=data,
                    enviado_por=user.get("nome_completo", ""),
                )
                ui.notify(f"Arquivo '{nome}' anexado!", type="positive", position="bottom-right")
                render_anexos()

            ui.upload(
                on_upload=handle_upload,
                auto_upload=True,
                multiple=True,
                label="Clique ou arraste arquivos aqui (PNG, JPEG, PDF, Excel)",
            ).props('accept=".png,.jpg,.jpeg,.pdf,.xlsx,.xls,.csv"').classes("w-full")

            render_anexos()


@ui.page("/login")
def login_page() -> None:
    if app.storage.user.get("user"):
        ui.navigate.to("/")  # antes era "/kanban"
        return

    ui.add_head_html("""
        <style>
            html, body {
                margin: 0;
                padding: 0;
                overflow: hidden;
                height: 100%;
            }
            .nicegui-content {
                padding: 0 !important;
                margin: 0 !important;
                gap: 0 !important;
            }
            .login-bg {
                background:
                    radial-gradient(circle at 15% 20%, rgba(0, 184, 184, 0.25), transparent 40%),
                    radial-gradient(circle at 85% 80%, rgba(124, 58, 237, 0.25), transparent 42%),
                    radial-gradient(circle at 80% 15%, rgba(245, 158, 11, 0.14), transparent 35%),
                    linear-gradient(135deg, #0F172A 0%, #1E293B 55%, #0F172A 100%);
            }
            .login-card {
                display: flex !important;
                flex-direction: row !important;
                align-items: stretch !important;
                width: 100%;
                max-width: 780px;
                padding: 0 !important;
                margin: 0 !important;
                border-radius: 24px;
                overflow: hidden;
                background: #FFFFFF;
                box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.45);
                border: 1px solid rgba(255, 255, 255, 0.1);
            }
            .login-hero-panel {
                flex: 0 0 42%;
                background: linear-gradient(150deg, #0F172A 0%, #1E1B4B 55%, #064E3B 100%);
                padding: 40px 28px;
                display: flex;
                flex-direction: column;
                align-items: center;
                justify-content: center;
                gap: 24px;
                color: #FFFFFF;
            }
            .login-form-panel {
                flex: 1 1 58%;
                background: #FFFFFF;
                padding: 40px 36px;
                display: flex;
                flex-direction: column;
                justify-content: center;
                gap: 14px;
            }
            .login-btn.q-btn {
                background: linear-gradient(90deg, #00B8B8 0%, #7C3AED 100%) !important;
                background-color: transparent !important;
                color: #FFFFFF !important;
                transition: transform 0.12s ease, box-shadow 0.12s ease;
            }
            .login-btn.q-btn:hover {
                transform: translateY(-1px);
                box-shadow: 0 10px 24px rgba(124, 58, 237, 0.35);
            }
            @media (max-width: 700px) {
                .login-card {
                    flex-direction: column !important;
                }
                .login-hero-panel {
                    flex: none;
                    padding: 28px 24px;
                }
                .login-form-panel {
                    flex: none;
                    padding: 28px 24px;
                }
            }
        </style>
    """)

    with ui.element("div").classes(
        "login-bg fixed inset-0 overflow-hidden flex items-center justify-center p-4"
    ):
        with ui.element("div").classes("login-card"):
            # === PAINEL ESQUERDO ===
            with ui.element("div").classes("login-hero-panel"):
                with ui.column().classes("items-center gap-3 w-full"):
                    ui.image("/static/sakamoto_logo.png").classes(
                        "w-52 max-w-full h-auto object-contain mix-blend-screen"
                    )
                    ui.element("div").classes("w-16 h-px bg-white/20 my-1")
                    ui.label("Gestão de Projetos - Sakamoto").classes(
                        "text-lg font-bold tracking-tight text-center text-white"
                    )

                with ui.row().classes("gap-2 flex-wrap justify-center"):
                    for texto, cor in [
                        ("Backlog", "#00B8B8"),
                        ("Desenvolvimento", "#7C3AED"),
                        ("Validação", "#F59E0B"),
                        ("Concluída", "#10B981"),
                    ]:
                        with ui.row().classes(
                            "items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold "
                            "bg-white/10 border border-white/15"
                        ):
                            ui.element("div").classes("w-2 h-2 rounded-full").style(
                                f"background-color: {cor};"
                            )
                            ui.label(texto)

            # === PAINEL DIREITO ===
            with ui.element("div").classes("login-form-panel"):
                with ui.column().classes("gap-1 mb-1"):
                    ui.label("Bem-vindo de volta").classes("text-2xl font-bold text-slate-800")
                    ui.label("Entre com suas credenciais para acessar o painel.").classes(
                        "text-sm text-slate-500"
                    )

                email = ui.input("E-mail", placeholder="voce@empresa.com.br").props("outlined dense").classes("w-full")
                with email.add_slot("prepend"):
                    ui.icon("mail_outline", size="xs").classes("text-slate-400")

                senha = ui.input(
                    "Senha",
                    password=True,
                    password_toggle_button=True,
                    placeholder="Digite sua senha",
                ).props("outlined dense").classes("w-full")
                with senha.add_slot("prepend"):
                    ui.icon("lock_outline", size="xs").classes("text-slate-400")

                def handle_login():
                    email_val = (email.value or "").strip()
                    senha_val = (senha.value or "").strip()

                    # 1. Login normal com senha fixa
                    user = authenticate_user(email_val, senha_val)
                    if user:
                        user_dict = dict(user)
                        user_dict["forcar_troca_senha"] = False
                        app.storage.user["user"] = user_dict
                        ui.notify(f"Bem-vindo, {user_dict['nome_completo']}!", type="positive", position="top")
                        ui.navigate.to("/")
                        return

                    # 2. Login com código OTP enviado por e-mail
                    otp_user = verify_otp_login(email_val, senha_val)
                    if otp_user:
                        otp_user["forcar_troca_senha"] = True
                        app.storage.user["user"] = otp_user
                        ui.notify("Código OTP validado! Defina sua nova senha.", type="info", position="top")
                        ui.navigate.to("/trocar-senha")
                        return

                    ui.notify("E-mail ou senha inválidos.", type="negative", position="top")

                email.on("keydown.enter", handle_login)
                senha.on("keydown.enter", handle_login)

                ui.button("Entrar", icon="login", on_click=handle_login).classes(
                    "login-btn w-full mt-2 py-2.5 font-bold rounded-xl"
                ).props("unelevated no-caps")

                ui.separator().classes("my-1")

                ui.button(
                    "Esqueceu minha senha?",
                    icon="help_outline",
                    on_click=open_forgot_password_dialog,
                ).props("flat no-caps size=sm").classes(
                    "w-full text-violet-700 hover:bg-violet-50 rounded-lg"
                )


register_dashboard_routes(build_header)


@ui.page("/kanban")
def kanban_projetos_page() -> None:
    """Mostra apenas projetos EM ANDAMENTO. Concluídos ficam em Lista de Projetos."""
    user = app.storage.user.get("user")
    if not user:
        ui.navigate.to("/login")
        return
    build_header(user)

    with ui.column().classes("p-6 w-full gap-4"):
        with ui.row().classes("w-full items-center justify-between flex-wrap gap-2"):
            with ui.column().classes("gap-0"):
                ui.label("Kanban de Projetos").classes("text-2xl font-bold text-slate-800")
                ui.label("Projetos concluídos são arquivados automaticamente na aba Lista de Projetos.").classes(
                    "text-sm text-slate-500"
                )
            with ui.row().classes("items-center gap-2"):
                ui.button("Lista de Projetos", icon="folder", on_click=lambda: ui.navigate.to("/projetos")).props("outline")
                ui.button("Novo Projeto", icon="add", on_click=lambda: ui.navigate.to("/projetos/novo")).classes(
                    "bg-slate-900 text-white"
                )

        # Filtra fora os projetos concluídos
        todos_projetos = load_projects_with_stats()
        projetos_ativos = [p for p in todos_projetos if p["etapa_projeto"] != "CONCLUIDA"]
        qtd_concluidos = len(todos_projetos) - len(projetos_ativos)

        if qtd_concluidos > 0:
            with ui.row().classes("items-center gap-2 text-xs text-emerald-700 bg-emerald-50 px-3 py-1.5 rounded-lg border border-emerald-200"):
                ui.icon("check_circle", size="16px")
                ui.label(f"{qtd_concluidos} projeto(s) concluído(s) estão disponíveis na aba Lista de Projetos.")

        with ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-3 gap-4 items-start"):
            for etapa in ("PROJETO", "DESENVOLVIMENTO", "FINALIZACAO"):
                cor = ETAPA_COLORS[etapa]
                col_projs = [p for p in projetos_ativos if p["etapa_projeto"] == etapa]

                with ui.column().classes("w-full bg-white rounded-xl shadow-sm overflow-hidden gap-0"):
                    with ui.row().classes("w-full px-4 py-3 items-center justify-between text-white").style(
                        f"background-color: {cor};"
                    ):
                        ui.label(ETAPA_LABELS[etapa]).classes("font-bold text-sm tracking-wide")
                        ui.label(str(len(col_projs))).classes(
                            "text-xs font-bold bg-white/25 px-2 py-0.5 rounded-full"
                        )
                    ui.element("div").style(
                        f"width:0;height:0;margin:0 auto;"
                        f"border-left:8px solid transparent;"
                        f"border-right:8px solid transparent;"
                        f"border-top:8px solid {cor};"
                    )

                    with ui.column().classes("w-full p-3 gap-3 bg-slate-50 min-h-[260px]"):
                        if not col_projs:
                            ui.label("Nenhum projeto nesta etapa").classes(
                                "text-xs text-slate-400 italic text-center w-full py-6"
                            )
                        for p in col_projs:
                            dev_nome = p.get("desenvolvedor_responsavel") or "Não definido"
                            with (
                                ui.card()
                                .classes(
                                    "w-full p-4 rounded-lg bg-white shadow-sm hover:shadow-md "
                                    "transition cursor-pointer border border-slate-100"
                                )
                                .style(f"border-left: 4px solid {cor};")
                                .on("click", lambda pid=p["id"]: ui.navigate.to(f"/projeto/{pid}"))
                            ):
                                with ui.row().classes("w-full items-center justify-between"):
                                    ui.label(p["codigo"]).classes(
                                        "text-[11px] font-mono font-bold text-cyan-700 bg-cyan-50 px-2 py-0.5 rounded"
                                    )
                                    ui.label(f"{p['progresso']}%").classes("text-xs font-bold text-slate-600")

                                ui.label(p["nome"]).classes("font-bold text-sm text-slate-800 mt-2 leading-snug")

                                with ui.row().classes("items-center gap-1 mt-1.5 text-slate-500"):
                                    ui.icon("group", size="14px")
                                    ui.label(f"Dev(s): {dev_nome}").classes("text-[11px] truncate")

                                ui.linear_progress(value=p["progresso"] / 100, show_value=False).props(
                                    "rounded size=6px"
                                ).style(f"color: {cor};").classes("mt-2")

                                with ui.row().classes("w-full items-center justify-between mt-2 text-[11px] text-slate-500"):
                                    ui.label(f"{p['total_tarefas']} tarefa(s)")
                                    ui.label(f"{p['concluidas']} concluída(s)")


@ui.page("/projetos")
def projetos_page() -> None:
    """Lista completa (inclui concluídos) com pesquisa por nome/código, filtro de status e exclusão."""
    user = app.storage.user.get("user")
    if not user:
        ui.navigate.to("/login")
        return
    build_header(user)

    with ui.column().classes("p-6 w-full max-w-7xl mx-auto gap-5"):
        with ui.row().classes("w-full items-center justify-between flex-wrap gap-2"):
            with ui.column().classes("gap-0"):
                ui.label("Lista de Projetos").classes("text-2xl font-bold text-slate-800")
                ui.label("Pesquise projetos em andamento ou concluídos pelo nome ou código.").classes("text-sm text-slate-500")
            ui.button("Novo Projeto", icon="add", on_click=lambda: ui.navigate.to("/projetos/novo")).classes(
                "bg-slate-900 text-white"
            )

        with ui.row().classes("w-full items-center gap-3 flex-wrap"):
            inp_busca = ui.input(
                placeholder="Pesquisar por nome ou código do projeto...",
            ).props("outlined dense clearable").classes("flex-1 min-w-[260px] bg-white")
            with inp_busca.add_slot("prepend"):
                ui.icon("search", size="xs").classes("text-slate-400")

            sel_status = ui.select(
                options={"TODOS": "Todos", "ATIVOS": "Em andamento", "CONCLUIDA": "Concluídos"},
                value="TODOS",
                label="Status",
            ).props("outlined dense").classes("w-48 bg-white")

        grid_container = ui.element("div").classes("w-full grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4")

        def render_grid():
            grid_container.clear()
            termo = (inp_busca.value or "").strip().lower()
            filtro_status = sel_status.value or "TODOS"
            projetos = load_projects_with_stats()

            filtrados = []
            for p in projetos:
                if filtro_status == "ATIVOS" and p["etapa_projeto"] == "CONCLUIDA":
                    continue
                if filtro_status == "CONCLUIDA" and p["etapa_projeto"] != "CONCLUIDA":
                    continue
                if termo and termo not in (p["nome"] or "").lower() and termo not in (p["codigo"] or "").lower():
                    continue
                filtrados.append(p)

            with grid_container:
                if not filtrados:
                    ui.label("Nenhum projeto encontrado para esse filtro.").classes("text-slate-500 italic col-span-full py-6")
                    return
                for p in filtrados:
                    cor = ETAPA_COLORS[p["etapa_projeto"]]
                    dev_nome = p.get("desenvolvedor_responsavel") or "Não definido"
                    with ui.card().classes(
                        "p-5 rounded-xl bg-white shadow-sm hover:shadow-md transition border border-slate-100"
                    ).style(f"border-left: 4px solid {cor};"):
                        with ui.row().classes("w-full items-center justify-between"):
                            ui.label(p["codigo"]).classes(
                                "text-xs font-mono font-bold text-cyan-700 bg-cyan-50 px-2 py-0.5 rounded cursor-pointer"
                            ).on("click", lambda pid=p["id"]: ui.navigate.to(f"/projeto/{pid}"))
                            with ui.row().classes("items-center gap-1"):
                                ui.label(ETAPA_LABELS[p["etapa_projeto"]]).classes(
                                    "text-[10px] font-semibold text-white px-2 py-0.5 rounded-full"
                                ).style(f"background-color: {cor};")
                                ui.button(
                                    icon="delete",
                                    on_click=lambda proj=p: open_delete_project_dialog(
                                        proj["id"], proj["codigo"], proj["nome"], render_grid
                                    ),
                                ).props("flat round dense size=xs color=negative").tooltip("Apagar projeto")

                        ui.label(p["nome"]).classes(
                            "text-base font-bold text-slate-800 mt-2 cursor-pointer"
                        ).on("click", lambda pid=p["id"]: ui.navigate.to(f"/projeto/{pid}"))

                        with ui.row().classes("items-center gap-1 mt-1.5 text-slate-500"):
                            ui.icon("group", size="15px")
                            ui.label(f"Dev(s): {dev_nome}").classes("text-xs truncate")

                        ui.linear_progress(value=p["progresso"] / 100, show_value=False).props(
                            "rounded color=teal-6 size=6px"
                        ).classes("mt-3")

                        with ui.row().classes("w-full items-center justify-between mt-3 text-xs text-slate-500"):
                            ui.label(f"{p['total_tarefas']} tarefa(s)")
                            ui.label(f"{p['concluidas']} concluída(s) ({p['progresso']}%)")

        inp_busca.on_value_change(lambda: render_grid())
        sel_status.on_value_change(lambda: render_grid())
        render_grid()


@ui.page("/projeto/{projeto_id}")
def projeto_detalhe_page(projeto_id: int) -> None:
    user = app.storage.user.get("user")
    if not user:
        ui.navigate.to("/login")
        return
    proj = load_project(projeto_id)
    if not proj:
        build_header(user)
        ui.label("Projeto não encontrado.").classes("p-6 text-red-600 font-bold")
        return

    build_header(user)

    with ui.column().classes("p-6 w-full gap-4"):
        header_meta_container = ui.row().classes("w-full items-center justify-between flex-wrap gap-3")

        def render_project_header():
            atual = load_project(projeto_id) or proj
            dev_nome = atual.get("desenvolvedor_responsavel") or "Não definido"
            header_meta_container.clear()
            with header_meta_container:
                with ui.row().classes("items-center gap-3"):
                    ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to("/kanban")).props("flat round")
                    with ui.column().classes("gap-0"):
                        ui.label(atual["codigo"]).classes("text-xs font-mono font-bold text-cyan-700")
                        ui.label(atual["nome"]).classes("text-2xl font-bold text-slate-800 leading-tight")
                        with ui.row().classes("items-center gap-2 mt-1 flex-wrap"):
                            with ui.row().classes(
                                "items-center gap-1 text-xs bg-slate-200/80 text-slate-700 px-2.5 py-0.5 rounded-full"
                            ):
                                ui.icon("group", size="14px")
                                ui.label(f"Dev(s): {dev_nome}")
                            if atual.get("solicitante"):
                                with ui.row().classes(
                                    "items-center gap-1 text-xs bg-cyan-50 text-cyan-800 px-2.5 py-0.5 rounded-full"
                                ):
                                    ui.icon("record_voice_over", size="14px")
                                    ui.label(f"Solicitante: {atual['solicitante']}")

                with ui.row().classes("items-center gap-2"):
                    ui.button(
                        "Apagar Projeto",
                        icon="delete",
                        on_click=lambda: open_delete_project_dialog(
                            projeto_id,
                            atual["codigo"],
                            atual["nome"],
                            lambda: ui.navigate.to("/kanban"),
                        ),
                    ).props("outline color=negative")
                    ui.button(
                        "Nova Tarefa",
                        icon="add",
                        on_click=lambda: ui.navigate.to(f"/tarefas/nova?projeto_id={projeto_id}"),
                    ).classes("bg-slate-900 text-white")

        render_project_header()

        with ui.tabs().classes("w-full text-slate-700") as tabs:
            tab_kanban = ui.tab("Quadro Kanban", icon="view_kanban")
            tab_info = ui.tab("Informações do Projeto", icon="info")

        refresh_kanban = None
        info_container = None

        def refresh_all():
            render_project_header()
            if refresh_kanban:
                refresh_kanban()
            if info_container is not None:
                info_container.clear()
                with info_container:
                    render_project_info_tab(projeto_id, user, on_save_cb=refresh_all)

        with ui.tab_panels(tabs, value=tab_kanban).classes("w-full bg-transparent p-0"):
            with ui.tab_panel(tab_kanban).classes("p-0 pt-2"):
                refresh_kanban = render_task_kanban_board(projeto_id, user, on_change_cb=refresh_all)
            with ui.tab_panel(tab_info).classes("p-0 pt-2"):
                info_container = ui.column().classes("w-full")
                with info_container:
                    render_project_info_tab(projeto_id, user, on_save_cb=refresh_all)


# Registra as rotas dos módulos auxiliares
register_cadastro_routes(build_header)
register_usuarios_routes(build_header)


if __name__ in {"__main__", "__mp_main__"}:
    ui.run(
        title="Gestão de Projetos - Sakamoto",
        favicon="static/favicon.png",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8080")),
        storage_secret=os.getenv("STORAGE_SECRET", config.DATA_ENCRYPTION_KEY or "troque-esta-chave-em-producao"),
        reconnect_timeout=30.0,
        reload=False,
    )
