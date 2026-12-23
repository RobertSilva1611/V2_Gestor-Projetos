import re
from datetime import datetime, date
import streamlit as st
import pandas as pd
import config
from database.connection import get_connection, is_postgres
from database.security import encrypt_text, decrypt_text
from auth.permissions import require_permission, has_permission
from auth.users import list_users
from services.audit import log_audit
from services.notifications import notify_project_assigned
from components.theme import render_kpi_card

PROJECT_PREFIXES = {
    "Power BI": "BI",
    "Automação": "AUT",
    "Office/Excel": "EXC",
}


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def generate_project_code(conn, prefix: str = "BI") -> str:
    """Gera o próximo código sequencial no formato PREFIX-001 (ex: BI-003)."""
    prefix = (prefix or "BI").strip().upper()
    rows = conn.execute("SELECT codigo FROM projetos").fetchall()

    max_num = 0
    pattern = re.compile(rf"^{re.escape(prefix)}\s*-\s*(\d+)$", re.IGNORECASE)
    for r in rows:
        codigo = (r["codigo"] or "").strip()
        match = pattern.match(codigo)
        if match:
            num = int(match.group(1))
            if num > max_num:
                max_num = num

    return f"{prefix}-{max_num + 1:03d}"


def _insert_project_dev(conn, projeto_id: int, usuario_id: int) -> None:
    if is_postgres():
        conn.execute(
            """
            INSERT INTO projetos_desenvolvedores (projeto_id, usuario_id)
            VALUES (?, ?)
            ON CONFLICT DO NOTHING
            """,
            (projeto_id, usuario_id),
        )
    else:
        conn.execute(
            """
            INSERT OR IGNORE INTO projetos_desenvolvedores (projeto_id, usuario_id)
            VALUES (?, ?)
            """,
            (projeto_id, usuario_id),
        )


def create_project(
    actor: dict,
    nome: str,
    prefixo: str,
    descricao: str,
    solicitante: str,
    gestor_id: int | None,
    data_abertura: str,
    prazo_previsto: str | None,
    status: str,
    prioridade: str,
    dev_ids: list[int],
) -> int:
    require_permission(actor, "projetos:criar")
    if not nome.strip():
        raise ValueError("Informe o nome do projeto.")

    emails: list[str] = []
    with get_connection() as conn:
        final_code = generate_project_code(conn, prefixo)
        cursor = conn.execute(
            """
            INSERT INTO projetos
                (codigo, nome, descricao_enc, solicitante, gestor_id, data_abertura,
                 prazo_previsto, status, prioridade, criado_em)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                final_code,
                nome.strip(),
                encrypt_text(descricao.strip()) if descricao else None,
                solicitante.strip() if solicitante else None,
                gestor_id,
                data_abertura,
                prazo_previsto,
                status,
                prioridade,
                _now_iso(),
            ),
        )
        projeto_id = cursor.lastrowid

        for uid in set(dev_ids):
            _insert_project_dev(conn, projeto_id, uid)

        log_audit(
            acao="PROJETO_CRIADO",
            entidade="projetos",
            usuario_id=actor["id"],
            entidade_id=projeto_id,
            detalhes=f"Projeto {final_code} - {nome.strip()} criado.",
            conn=conn,
        )

        notify_ids = set(dev_ids)
        if gestor_id:
            notify_ids.add(gestor_id)
        if notify_ids:
            placeholders = ",".join("?" for _ in notify_ids)
            emails = [
                r["email"]
                for r in conn.execute(
                    f"SELECT email FROM usuarios WHERE id IN ({placeholders}) AND ativo = 1",
                    list(notify_ids),
                ).fetchall()
            ]

    if emails:
        notify_project_assigned(
            recipients=emails,
            projeto_codigo=final_code,
            projeto_nome=nome.strip(),
            descricao=descricao.strip() if descricao else "",
            prioridade=prioridade,
            prazo_previsto=prazo_previsto,
            atribuido_por=actor["nome_completo"],
            actor_id=actor["id"],
            projeto_id=projeto_id,
        )

    return projeto_id


def update_project(
    actor: dict,
    projeto_id: int,
    nome: str,
    descricao: str,
    solicitante: str,
    gestor_id: int | None,
    prazo_previsto: str | None,
    status: str,
    prioridade: str,
    dev_ids: list[int],
) -> None:
    require_permission(actor, "projetos:editar")
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE projetos
            SET nome = ?, descricao_enc = ?, solicitante = ?, gestor_id = ?,
                prazo_previsto = ?, status = ?, prioridade = ?
            WHERE id = ?
            """,
            (
                nome.strip(),
                encrypt_text(descricao.strip()) if descricao else None,
                solicitante.strip() if solicitante else None,
                gestor_id,
                prazo_previsto,
                status,
                prioridade,
                projeto_id,
            ),
        )
        conn.execute(
            "DELETE FROM projetos_desenvolvedores WHERE projeto_id = ?",
            (projeto_id,),
        )
        for uid in set(dev_ids):
            _insert_project_dev(conn, projeto_id, uid)

        log_audit(
            acao="PROJETO_ATUALIZADO",
            entidade="projetos",
            usuario_id=actor["id"],
            entidade_id=projeto_id,
            detalhes=f"Projeto #{projeto_id} atualizado (status={status}, prioridade={prioridade}).",
            conn=conn,
        )


def list_projects(actor: dict) -> list[dict]:
    agg_devs = (
        "STRING_AGG(DISTINCT ud.nome_completo, ', ')"
        if is_postgres()
        else "GROUP_CONCAT(DISTINCT ud.nome_completo)"
    )

    with get_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT
                p.*,
                u.nome_completo AS gestor_nome,
                COUNT(DISTINCT t.id) AS total_tarefas,
                COUNT(DISTINCT CASE WHEN t.etapa_atual = 'CONCLUIDA' THEN t.id END) AS tarefas_concluidas,
                {agg_devs} AS desenvolvedores
            FROM projetos p
            LEFT JOIN usuarios u ON u.id = p.gestor_id
            LEFT JOIN tarefas t ON t.projeto_id = p.id
            LEFT JOIN projetos_desenvolvedores pd ON pd.projeto_id = p.id
            LEFT JOIN usuarios ud ON ud.id = pd.usuario_id
            GROUP BY p.id, u.nome_completo
            ORDER BY p.id DESC
            """
        ).fetchall()

    results = []
    for r in rows:
        item = dict(r)
        item["descricao"] = decrypt_text(item.pop("descricao_enc", None)) or ""
        total = item["total_tarefas"] or 0
        done = item["tarefas_concluidas"] or 0
        item["progresso_pct"] = round((done / total) * 100, 1) if total > 0 else 0.0
        results.append(item)
    return results


def render_projects_page(user: dict) -> None:
    st.title("📁 Gestão de Projetos")
    can_manage = has_permission(user, "projetos:criar")
    projetos = list_projects(user)

    tabs = ["Lista & Detalhes"]
    if can_manage:
        tabs.append("Novo Projeto")
    tab_objs = st.tabs(tabs)

    with tab_objs[0]:
        if not projetos:
            st.info("Nenhum projeto cadastrado ainda.")
        else:
            df = pd.DataFrame(projetos)[
                [
                    "codigo",
                    "nome",
                    "status",
                    "prioridade",
                    "gestor_nome",
                    "prazo_previsto",
                    "total_tarefas",
                    "tarefas_concluidas",
                    "progresso_pct",
                ]
            ]
            df.columns = [
                "Código",
                "Projeto",
                "Status",
                "Prioridade",
                "Gestor",
                "Prazo",
                "Tarefas",
                "Concluídas",
                "Progresso (%)",
            ]
            st.dataframe(df, use_container_width=True, hide_index=True)

            st.subheader("Detalhes do Projeto")
            options = {f"{p['codigo']} — {p['nome']}": p for p in projetos}
            selected_label = st.selectbox("Selecione um projeto", list(options.keys()))
            proj = options[selected_label]

            c1, c2, c3, c4 = st.columns(4)
            with c1:
                render_kpi_card("Status", proj["status"], f"Prioridade: {proj['prioridade']}")
            with c2:
                render_kpi_card(
                    "Tarefas Totais",
                    proj["total_tarefas"],
                    f"Concluídas: {proj['tarefas_concluidas']}",
                    "#059669",
                )
            with c3:
                render_kpi_card(
                    "Progresso",
                    f"{proj['progresso_pct']}%",
                    "Conclusão do projeto",
                    "#7C3AED",
                )
            with c4:
                render_kpi_card(
                    "Prazo Previsto",
                    proj["prazo_previsto"] or "Não definido",
                    f"Abertura: {proj['data_abertura']}",
                    "#F59E0B",
                )

            st.markdown(
                f"**Solicitante:** {proj['solicitante'] or '-'}  |  **Gestor:** {proj['gestor_nome'] or '-'}"
            )
            st.markdown(
                f"**Desenvolvedores envolvidos:** {proj['desenvolvedores'] or 'Nenhum vinculado'}"
            )
            st.write(proj["descricao"] or "*Sem descrição cadastrada.*")

            # Tarefas relacionadas ao projeto
            agg_devs = (
                "STRING_AGG(DISTINCT u.nome_completo, ', ')"
                if is_postgres()
                else "GROUP_CONCAT(DISTINCT u.nome_completo)"
            )

            with get_connection() as conn:
                t_rows = conn.execute(
                    f"""
                    SELECT
                        t.codigo, t.titulo, t.etapa_atual, t.prioridade,
                        t.percentual_conclusao, t.prazo_previsto,
                        {agg_devs} AS responsaveis
                    FROM tarefas t
                    LEFT JOIN desenvolvedores_tarefas dt ON dt.tarefa_id = t.id
                    LEFT JOIN usuarios u ON u.id = dt.usuario_id
                    WHERE t.projeto_id = ?
                    GROUP BY t.id
                    ORDER BY t.id DESC
                    """,
                    (proj["id"],),
                ).fetchall()

            st.markdown("#### Tarefas do Projeto")
            if t_rows:
                t_df = pd.DataFrame([dict(r) for r in t_rows])
                t_df.columns = [
                    "Código",
                    "Título",
                    "Etapa",
                    "Prioridade",
                    "%",
                    "Prazo",
                    "Responsáveis",
                ]
                st.dataframe(t_df, use_container_width=True, hide_index=True)
            else:
                st.caption("Nenhuma tarefa vinculada a este projeto ainda.")

    if can_manage and len(tab_objs) > 1:
        with tab_objs[1]:
            users = list_users(user, only_active=True)
            user_map = {f"{u['nome_completo']} ({u['perfil']})": u["id"] for u in users}
            with st.form("form_novo_projeto", clear_on_submit=True):
                col1, col2 = st.columns([2, 1])
                with col1:
                    nome = st.text_input("Nome do Projeto *")
                with col2:
                    tipo_projeto = st.selectbox(
                        "Tipo do Projeto *",
                        list(PROJECT_PREFIXES.keys()),
                    )
                    prefixo = PROJECT_PREFIXES[tipo_projeto]
                descricao = st.text_area("Descrição detalhada", height=110)

                col3, col4, col5 = st.columns(3)
                with col3:
                    solicitante = st.text_input("Solicitante")
                with col4:
                    gestor_lbl = st.selectbox(
                        "Gestor Responsável", ["(Nenhum)"] + list(user_map.keys())
                    )
                with col5:
                    prioridade = st.selectbox("Prioridade", config.PRIORIDADES, index=1)

                col6, col7, col8 = st.columns(3)
                with col6:
                    data_abertura = st.date_input("Data de Abertura", value=date.today())
                with col7:
                    prazo_previsto = st.date_input("Prazo Previsto", value=date.today())
                with col8:
                    status = st.selectbox(
                        "Status",
                        ["Planejamento", "Ativo", "Em Pausa", "Concluído", "Cancelado"],
                        index=1,
                    )

                devs_sel = st.multiselect("Desenvolvedores envolvidos", list(user_map.keys()))
                submitted = st.form_submit_button("Cadastrar Projeto", type="primary")
                if submitted:
                    try:
                        gestor_id = None if gestor_lbl == "(Nenhum)" else user_map[gestor_lbl]
                        dev_ids = [user_map[d] for d in devs_sel]
                        pid = create_project(
                            actor=user,
                            nome=nome,
                            prefixo=prefixo,
                            descricao=descricao,
                            solicitante=solicitante,
                            gestor_id=gestor_id,
                            data_abertura=data_abertura.strftime("%Y-%m-%d"),
                            prazo_previsto=prazo_previsto.strftime("%Y-%m-%d"),
                            status=status,
                            prioridade=prioridade,
                            dev_ids=dev_ids,
                        )
                        st.success(f"Projeto cadastrado com sucesso! (ID #{pid})")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Erro ao cadastrar projeto: {exc}")