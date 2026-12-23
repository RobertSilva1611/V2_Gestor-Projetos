from datetime import date
import streamlit as st
import config
from database.connection import get_connection
from auth.permissions import has_permission
from auth.users import list_users
from modules.projects import list_projects
from modules.tasks import (
    create_task,
    move_task_stage,
    save_attachment,
    render_task_detail_panel,
)
from components.theme import STAGE_COLORS, STAGE_LABELS, priority_badge_html
from database.connection import get_connection, is_postgres


def _compute_project_kanban_data(projeto_id: int, conn) -> dict:
    """Calcula automaticamente totais, % realizado e etapa do projeto pelas tarefas vinculadas."""
    rows = conn.execute(
        """
        SELECT etapa_atual, prazo_previsto
        FROM tarefas
        WHERE projeto_id = ?
        """,
        (projeto_id,),
    ).fetchall()

    total = len(rows)
    em_proj = sum(1 for r in rows if r["etapa_atual"] == "PROJETO")
    em_dev = sum(1 for r in rows if r["etapa_atual"] == "DESENVOLVIMENTO")
    em_fin = sum(1 for r in rows if r["etapa_atual"] == "FINALIZACAO")
    concluidas = sum(1 for r in rows if r["etapa_atual"] == "CONCLUIDA")

    today_str = date.today().strftime("%Y-%m-%d")
    atrasadas = sum(
        1
        for r in rows
        if r["prazo_previsto"] and r["prazo_previsto"] < today_str and r["etapa_atual"] != "CONCLUIDA"
    )

    pct = round((concluidas / total) * 100) if total > 0 else 0

    if total == 0:
        coluna = "PROJETO"
    elif concluidas == total or (em_fin > 0 and em_dev == 0 and em_proj == 0):
        coluna = "FINALIZACAO"
    elif em_dev > 0 or concluidas > 0 or em_fin > 0:
        coluna = "DESENVOLVIMENTO"
    else:
        coluna = "PROJETO"

    return {
        "total": total,
        "em_proj": em_proj,
        "em_dev": em_dev,
        "em_fin": em_fin,
        "concluidas": concluidas,
        "atrasadas": atrasadas,
        "pct": pct,
        "coluna": coluna,
    }


def _render_project_card(proj: dict, stats: dict) -> None:
    overdue_cls = "task-card-overdue" if stats["atrasadas"] > 0 else ""
    overdue_badge = (
        f'<span class="badge badge-overdue">{stats["atrasadas"]} ATRASADA(S)</span>'
        if stats["atrasadas"] > 0
        else ""
    )
    p_badge = priority_badge_html(proj["prioridade"])
    pct = stats["pct"]
    bar_color = "#059669" if pct == 100 else "#2563EB"

    label_tarefas = (
        f"{stats['total']} tarefa vinculada"
        if stats["total"] == 1
        else f"{stats['total']} tarefas vinculadas"
    )

    st.markdown(
        f"""
        <div class="task-card {overdue_cls}">
            <div>
                <span class="task-code">{proj['codigo']}</span>
                <span style="float:right;">{p_badge}{overdue_badge}</span>
            </div>
            <div class="task-title">{proj['nome']}</div>
            <div class="task-meta">
                📋 <strong>{label_tarefas}</strong><br/>
                ✅ <strong>{stats['concluidas']}/{stats['total']} — {pct}%</strong> tarefas realizadas<br/>
                👤 Gestor: {proj['gestor_nome'] or '-'}  •  📅 Prazo: {proj['prazo_previsto'] or '-'}
            </div>
            <div class="mini-progress-bg">
                <div class="mini-progress-fill" style="width:{pct}%; background:{bar_color};"></div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if st.button("Abrir / Gerenciar Tarefas", key=f"open_proj_{proj['id']}", use_container_width=True):
        if st.session_state.get("selected_kanban_project") != proj["id"]:
            st.session_state.pop("selected_kanban_task", None)
        st.session_state["selected_kanban_project"] = proj["id"]
        st.rerun()


def _render_project_tasks_panel(user: dict, proj: dict, stats: dict) -> None:
    st.divider()
    col_h, col_close = st.columns([5, 1])
    with col_h:
        st.subheader(f"📁 {proj['codigo']} — {proj['nome']}")
        st.caption(
            f"Evolução automática do projeto: **{stats['concluidas']}/{stats['total']} tarefas concluídas ({stats['pct']}%)**"
        )
    with col_close:
        if st.button("Fechar Projeto", use_container_width=True):
            st.session_state.pop("selected_kanban_project", None)
            st.session_state.pop("selected_kanban_task", None)
            st.rerun()

    st.progress(stats["pct"] / 100.0)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Tarefas Vinculadas", stats["total"])
    c2.metric("Realizadas", f"{stats['concluidas']}/{stats['total']}")
    c3.metric("Evolução", f"{stats['pct']}%")
    c4.metric("Em Atraso", stats["atrasadas"])

    agg_devs = (
        "STRING_AGG(DISTINCT u.nome_completo, ', ')"
        if is_postgres()
        else "GROUP_CONCAT(DISTINCT u.nome_completo)"
    )

    with get_connection() as conn:
        t_rows = conn.execute(
            f"""
            SELECT
                t.id, t.codigo, t.titulo, t.prioridade, t.etapa_atual, t.prazo_previsto,
                {agg_devs} AS responsaveis
            FROM tarefas t
            LEFT JOIN desenvolvedores_tarefas dt ON dt.tarefa_id = t.id
            LEFT JOIN usuarios u ON u.id = dt.usuario_id
            WHERE t.projeto_id = ?
            GROUP BY t.id
            ORDER BY
                CASE t.etapa_atual
                    WHEN 'CONCLUIDA' THEN 4
                    WHEN 'FINALIZACAO' THEN 3
                    WHEN 'DESENVOLVIMENTO' THEN 2
                    ELSE 1
                END,
                t.id DESC
            """,
            (proj["id"],),
        ).fetchall()

    st.markdown("#### Tarefas do Projeto")
    if not t_rows:
        st.info("Nenhuma tarefa vinculada ainda. Adicione abaixo.")
    else:
        for t in t_rows:
            etapa = t["etapa_atual"]
            icone = (
                "✅"
                if etapa == "CONCLUIDA"
                else ("🟣" if etapa == "FINALIZACAO" else ("🔵" if etapa == "DESENVOLVIMENTO" else "⚪"))
            )
            col_info, col_det, col_act1, col_act2 = st.columns([4.0, 1.3, 1.2, 1.2])
            with col_info:
                st.markdown(
                    f"{icone} **`{t['codigo']}` — {t['titulo']}**  \n"
                    f"<span style='font-size:0.82rem;color:#64748B;'>"
                    f"Etapa: <b>{etapa}</b> • Prioridade: {t['prioridade']} • "
                    f"Responsáveis: {t['responsaveis'] or 'Não atribuído'} • Prazo: {t['prazo_previsto'] or '-'}"
                    f"</span>",
                    unsafe_allow_html=True,
                )
            with col_det:
                if st.button("Gerenciar", key=f"kp_det_{t['id']}", use_container_width=True):
                    st.session_state["selected_kanban_task"] = t["id"]
                    st.rerun()
            with col_act1:
                if etapa == "PROJETO":
                    if st.button("Iniciar", key=f"kp_dev_{t['id']}", use_container_width=True):
                        try:
                            move_task_stage(user, t["id"], "DESENVOLVIMENTO", motivo="Iniciada no Kanban do projeto")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))
                elif etapa == "DESENVOLVIMENTO":
                    if st.button("Validar", key=f"kp_fin_{t['id']}", use_container_width=True):
                        try:
                            move_task_stage(user, t["id"], "FINALIZACAO", motivo="Enviada para validação")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))
                elif etapa == "FINALIZACAO":
                    if st.button("Concluir ✓", key=f"kp_done_{t['id']}", type="primary", use_container_width=True):
                        try:
                            move_task_stage(user, t["id"], "CONCLUIDA", motivo="Concluída no Kanban do projeto")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))
            with col_act2:
                if etapa != "CONCLUIDA":
                    if st.button("Concluir ✓", key=f"kp_fast_done_{t['id']}", use_container_width=True):
                        try:
                            move_task_stage(user, t["id"], "CONCLUIDA", motivo="Concluída diretamente no projeto")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))
                else:
                    if st.button("Reabrir ↩", key=f"kp_reopen_{t['id']}", use_container_width=True):
                        try:
                            move_task_stage(user, t["id"], "DESENVOLVIMENTO", motivo="Tarefa reaberta no projeto")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))
            st.markdown("<hr style='margin:6px 0; border-top:1px solid #E2E8F0;'/>", unsafe_allow_html=True)

    # Painel completo da tarefa selecionada (obs, anexos PDF/DOC, responsáveis, histórico, tempos)
    selected_task_id = st.session_state.get("selected_kanban_task")
    valid_task_ids = {t["id"] for t in t_rows}
    if selected_task_id and selected_task_id in valid_task_ids:
        st.divider()
        col_t_head, col_t_close = st.columns([5, 1])
        col_t_head.markdown("#### Detalhes da Tarefa (Observações, Anexos e Responsáveis)")
        if col_t_close.button("Fechar Tarefa", use_container_width=True):
            st.session_state.pop("selected_kanban_task", None)
            st.rerun()
        render_task_detail_panel(user, selected_task_id)

    # Formulário para adicionar nova tarefa diretamente neste projeto (com obs e anexo)
    if has_permission(user, "tarefas:criar"):
        with st.expander("➕ Adicionar nova tarefa neste projeto", expanded=(len(t_rows) == 0)):
            users = list_users(user, only_active=True)
            user_map = {f"{u['nome_completo']} ({u['perfil']})": u["id"] for u in users}
            with st.form(f"quick_add_task_{proj['id']}", clear_on_submit=True):
                c_t1, c_t2 = st.columns([2.2, 1])
                titulo = c_t1.text_input("Título da tarefa *")
                prioridade = c_t2.selectbox("Prioridade", config.PRIORIDADES, index=1)

                c_t3, c_t4, c_t5 = st.columns(3)
                categoria = c_t3.selectbox("Categoria", config.CATEGORIAS_TAREFA)
                prazo = c_t4.date_input("Prazo previsto", value=date.today())
                devs_sel = c_t5.multiselect("Responsáveis (1 ou mais)", list(user_map.keys()))

                descricao = st.text_area("Descrição detalhada (opcional)", height=70)
                observacoes = st.text_area("Observações iniciais (opcional)", height=70)
                anexo_inicial = st.file_uploader(
                    "Anexar documento ou PDF (opcional)",
                    type=["pdf", "doc", "docx", "xls", "xlsx", "csv", "txt", "png", "jpg", "jpeg"],
                    key=f"quick_up_{proj['id']}",
                )

                if st.form_submit_button("Adicionar Tarefa ao Projeto", type="primary"):
                    try:
                        tid, code = create_task(
                            actor=user,
                            projeto_id=proj["id"],
                            titulo=titulo,
                            descricao=descricao,
                            solicitante=user["nome_completo"],
                            prioridade=prioridade,
                            categoria=categoria,
                            prazo_previsto=prazo.strftime("%Y-%m-%d"),
                            dev_ids=[user_map[d] for d in devs_sel],
                            etapa_inicial="PROJETO",
                            observacoes=observacoes,
                        )
                        if anexo_inicial is not None:
                            save_attachment(user, tid, anexo_inicial)
                        st.success(f"Tarefa {code} vinculada ao projeto!")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))


def render_kanban_page(user: dict) -> None:
    st.title("📋 Kanban de Projetos")
    st.caption("A evolução (%) e a coluna de cada projeto são calculadas automaticamente pelas tarefas vinculadas.")

    f1, f2 = st.columns([2.5, 1])
    with f1:
        search = st.text_input("Buscar projeto", placeholder="Código ou nome do projeto...")
    with f2:
        filtro_prio = st.selectbox("Prioridade", ["Todas"] + config.PRIORIDADES)

    projetos = list_projects(user)
    if search.strip():
        term = search.strip().lower()
        projetos = [
            p for p in projetos if term in p["nome"].lower() or term in p["codigo"].lower()
        ]
    if filtro_prio != "Todas":
        projetos = [p for p in projetos if p["prioridade"] == filtro_prio]

    if not projetos:
        st.info("Nenhum projeto encontrado. Cadastre um projeto na aba **Projetos**.")
        return

    with get_connection() as conn:
        enriched = [(p, _compute_project_kanban_data(p["id"], conn)) for p in projetos]

    cols = st.columns(3)
    stage_order = ["PROJETO", "DESENVOLVIMENTO", "FINALIZACAO"]

    for idx, stage in enumerate(stage_order):
        stage_items = [(p, s) for p, s in enriched if s["coluna"] == stage]
        color = STAGE_COLORS[stage]
        with cols[idx]:
            st.markdown(
                f"""
                <div class="kanban-header" style="background:{color};">
                    <span>{STAGE_LABELS[stage]}</span>
                    <span class="kanban-count">{len(stage_items)}</span>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if not stage_items:
                st.caption("Nenhum projeto nesta etapa.")
            else:
                for p, s in stage_items:
                    _render_project_card(p, s)

    selected_id = st.session_state.get("selected_kanban_project")
    if selected_id:
        match = next(((p, s) for p, s in enriched if p["id"] == selected_id), None)
        if match:
            _render_project_tasks_panel(user, match[0], match[1])