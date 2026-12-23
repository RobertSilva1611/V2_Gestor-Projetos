from datetime import date, timedelta
import pandas as pd
import plotly.express as px
import streamlit as st
import config
from database.connection import get_connection
from auth.permissions import has_permission
from auth.users import list_users
from modules.projects import list_projects
from services.time_calculation import calculate_task_times, format_duration
from components.theme import render_kpi_card, STAGE_COLORS, PRIORITY_COLORS


def _load_dashboard_dataframe(actor: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Retorna:
    - df_tasks: 1 linha por tarefa (garante contagem exata sem dupla contagem).
    - df_alloc: 1 linha por vínculo (tarefa x desenvolvedor) para gráficos por dev.
    """
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                t.id,
                t.codigo,
                t.titulo,
                t.projeto_id,
                p.codigo AS projeto_codigo,
                p.nome AS projeto_nome,
                COALESCE(NULLIF(TRIM(t.solicitante), ''), 'Não informado') AS solicitante,
                t.prioridade,
                t.categoria,
                t.etapa_atual,
                t.percentual_conclusao,
                t.data_cadastro,
                t.data_entrada_dev,
                t.data_entrada_finalizacao,
                t.data_conclusao,
                t.prazo_previsto
            FROM tarefas t
            JOIN projetos p ON p.id = t.projeto_id
            ORDER BY t.id DESC
            """
        ).fetchall()

        alloc_rows = conn.execute(
            """
            SELECT
                dt.tarefa_id,
                u.id AS dev_id,
                u.nome_completo AS dev_nome
            FROM desenvolvedores_tarefas dt
            JOIN usuarios u ON u.id = dt.usuario_id
            """
        ).fetchall()

        today_str = date.today().strftime("%Y-%m-%d")
        task_records = []
        for r in rows:
            item = dict(r)
            tempos = calculate_task_times(item["id"], conn=conn)
            item["tempo_projeto_h"] = tempos["PROJETO"]["horas"]
            item["tempo_dev_h"] = tempos["DESENVOLVIMENTO"]["horas"]
            item["tempo_fin_h"] = tempos["FINALIZACAO"]["horas"]
            item["tempo_total_h"] = tempos["TOTAL"]["horas"]
            item["tempo_total_d"] = tempos["TOTAL"]["dias"]
            item["tempo_total_s"] = tempos["TOTAL"]["segundos"]
            item["data_cad_date"] = pd.to_datetime(item["data_cadastro"]).date()
            item["mes_cadastro"] = item["data_cad_date"].strftime("%Y-%m")
            item["mes_conclusao"] = (
                pd.to_datetime(item["data_conclusao"]).strftime("%Y-%m")
                if item["data_conclusao"]
                else None
            )
            item["atrasada"] = bool(
                item["prazo_previsto"]
                and item["prazo_previsto"] < today_str
                and item["etapa_atual"] != "CONCLUIDA"
            )
            task_records.append(item)

    df_tasks = pd.DataFrame(task_records)
    df_alloc = pd.DataFrame([dict(r) for r in alloc_rows])

    if not df_tasks.empty:
        if not df_alloc.empty:
            devs_agg = (
                df_alloc.groupby("tarefa_id")["dev_nome"]
                .apply(lambda s: ", ".join(sorted(set(s))))
                .reset_index()
                .rename(columns={"dev_nome": "responsaveis"})
            )
            df_tasks = df_tasks.merge(devs_agg, left_on="id", right_on="tarefa_id", how="left")
            df_tasks["responsaveis"] = df_tasks["responsaveis"].fillna("Não atribuído")
        else:
            df_tasks["responsaveis"] = "Não atribuído"

    return df_tasks, df_alloc


def render_dashboard_page(user: dict) -> None:
    st.title("📊 Dashboard Executivo")
    if not has_permission(user, "dashboard:executivo"):
        st.warning("Acesso restrito a Gestores e Administradores.")
        return

    projetos = list_projects(user)
    df_tasks, df_alloc = _load_dashboard_dataframe(user)

    if df_tasks.empty:
        st.info("Ainda não há tarefas cadastradas para exibir indicadores.")
        return

    # Filtros dinâmicos
    with st.expander("Filtros Globais", expanded=True):
        c1, c2, c3 = st.columns(3)
        c4, c5, c6 = st.columns(3)

        min_d = df_tasks["data_cad_date"].min()
        max_d = max(df_tasks["data_cad_date"].max(), date.today())
        with c1:
            periodo = st.date_input(
                "Período de cadastro",
                value=(min_d, max_d),
                min_value=min_d - timedelta(days=365),
                max_value=max_d + timedelta(days=30),
            )
        with c2:
            proj_opts = ["Todos"] + [f"{p['codigo']} — {p['nome']}" for p in projetos]
            sel_proj = st.selectbox("Projeto", proj_opts)
        with c3:
            dev_users = list_users(user, only_active=False)
            dev_opts = ["Todos"] + [u["nome_completo"] for u in dev_users]
            sel_dev = st.selectbox("Desenvolvedor", dev_opts)
        with c4:
            sol_opts = ["Todos"] + sorted(df_tasks["solicitante"].unique().tolist())
            sel_sol = st.selectbox("Solicitante", sol_opts)
        with c5:
            sel_prio = st.multiselect("Prioridade", config.PRIORIDADES, default=config.PRIORIDADES)
        with c6:
            sel_stage = st.multiselect("Etapa / Status", config.STAGES, default=config.STAGES)

    # Aplicação dos filtros
    filtered = df_tasks.copy()
    if isinstance(periodo, (list, tuple)) and len(periodo) == 2:
        filtered = filtered[
            (filtered["data_cad_date"] >= periodo[0]) & (filtered["data_cad_date"] <= periodo[1])
        ]
    if sel_proj != "Todos":
        proj_code = sel_proj.split(" — ")[0]
        filtered = filtered[filtered["projeto_codigo"] == proj_code]
    if sel_sol != "Todos":
        filtered = filtered[filtered["solicitante"] == sel_sol]
    if sel_prio:
        filtered = filtered[filtered["prioridade"].isin(sel_prio)]
    if sel_stage:
        filtered = filtered[filtered["etapa_atual"].isin(sel_stage)]
    if sel_dev != "Todos" and not df_alloc.empty:
        valid_ids = df_alloc[df_alloc["dev_nome"] == sel_dev]["tarefa_id"].unique()
        filtered = filtered[filtered["id"].isin(valid_ids)]

    if filtered.empty:
        st.warning("Nenhuma tarefa encontrada para os filtros selecionados.")
        return

    # KPIs principais (contagem distinta por tarefa)
    total_projetos = filtered["projeto_id"].nunique()
    total_tarefas = filtered["id"].nunique()
    qtd_proj = int((filtered["etapa_atual"] == "PROJETO").sum())
    qtd_dev = int((filtered["etapa_atual"] == "DESENVOLVIMENTO").sum())
    qtd_fin = int((filtered["etapa_atual"] == "FINALIZACAO").sum())
    qtd_done = int((filtered["etapa_atual"] == "CONCLUIDA").sum())
    qtd_late = int(filtered["atrasada"].sum())

    done_df = filtered[filtered["etapa_atual"] == "CONCLUIDA"]
    avg_sec = done_df["tempo_total_s"].mean() if not done_df.empty else filtered["tempo_total_s"].mean()
    avg_txt = format_duration(avg_sec) if pd.notna(avg_sec) else "00h 00m"

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_kpi_card("Projetos (no filtro)", total_projetos, "Iniciativas distintas", "#0F172A")
    with k2:
        render_kpi_card("Total de Tarefas", total_tarefas, f"Concluídas: {qtd_done}", "#2563EB")
    with k3:
        render_kpi_card("Em Desenvolvimento", qtd_dev, f"Fila: {qtd_proj} | Validação: {qtd_fin}", "#7C3AED")
    with k4:
        render_kpi_card("Atrasadas / Tempo Médio", f"{qtd_late}", f"Média: {avg_txt}", "#EF4444" if qtd_late else "#059669")

    st.divider()

    # Linha 1 de gráficos
    g1, g2 = st.columns(2)
    with g1:
        stage_df = filtered["etapa_atual"].value_counts().reset_index()
        stage_df.columns = ["Etapa", "Quantidade"]
        fig_stage = px.bar(
            stage_df,
            x="Etapa",
            y="Quantidade",
            color="Etapa",
            color_discrete_map=STAGE_COLORS,
            text_auto=True,
            title="Tarefas por Etapa",
        )
        fig_stage.update_layout(showlegend=False, height=340, margin=dict(t=45, b=20, l=10, r=10))
        st.plotly_chart(fig_stage, use_container_width=True)

    with g2:
        prio_df = filtered["prioridade"].value_counts().reset_index()
        prio_df.columns = ["Prioridade", "Quantidade"]
        fig_prio = px.pie(
            prio_df,
            names="Prioridade",
            values="Quantidade",
            color="Prioridade",
            color_discrete_map=PRIORITY_COLORS,
            hole=0.45,
            title="Distribuição por Prioridade",
        )
        fig_prio.update_layout(height=340, margin=dict(t=45, b=20, l=10, r=10))
        st.plotly_chart(fig_prio, use_container_width=True)

    # Linha 2 de gráficos
    g3, g4 = st.columns(2)
    with g3:
        if not df_alloc.empty:
            alloc_f = df_alloc[df_alloc["tarefa_id"].isin(filtered["id"])]
            dev_count = alloc_f.groupby("dev_nome")["tarefa_id"].nunique().reset_index()
            dev_count.columns = ["Desenvolvedor", "Tarefas"]
            dev_count = dev_count.sort_values("Tarefas", ascending=True)
            fig_dev = px.bar(
                dev_count,
                x="Tarefas",
                y="Desenvolvedor",
                orientation="h",
                text_auto=True,
                title="Tarefas por Desenvolvedor (Alocações Únicas)",
            )
            fig_dev.update_layout(height=350, margin=dict(t=45, b=20, l=10, r=10))
            st.plotly_chart(fig_dev, use_container_width=True)