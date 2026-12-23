from datetime import date
import pandas as pd
import streamlit as st
from database.connection import get_connection
from database.security import decrypt_text
from auth.permissions import has_permission
from auth.users import list_users
from services.time_calculation import calculate_task_times, format_duration
from components.theme import render_kpi_card


def render_developers_page(user: dict) -> None:
    st.title("👨‍💻 Painel do Desenvolvedor")

    if has_permission(user, "equipe:ver_painel"):
        users = list_users(user, only_active=False)
        options = {f"{u['nome_completo']} ({u['perfil']})": u for u in users}
        default_idx = next(
            (i for i, u in enumerate(users) if u["id"] == user["id"]),
            0,
        )
        sel_lbl = st.selectbox("Selecionar integrante", list(options.keys()), index=default_idx)
        target_user = options[sel_lbl]
    else:
        target_user = user

    st.caption(f"Exibindo painel de **{target_user['nome_completo']}** ({target_user['email']})")

    today_str = date.today().strftime("%Y-%m-%d")
    with get_connection() as conn:
        t_rows = conn.execute(
            """
            SELECT
                t.id, t.codigo, t.titulo, p.codigo AS projeto_codigo, p.nome AS projeto_nome,
                t.prioridade, t.etapa_atual, t.percentual_conclusao, t.prazo_previsto, t.ultima_atualizacao
            FROM tarefas t
            JOIN projetos p ON p.id = t.projeto_id
            JOIN desenvolvedores_tarefas dt ON dt.tarefa_id = t.id
            WHERE dt.usuario_id = ?
            ORDER BY t.ultima_atualizacao DESC
            """,
            (target_user["id"],),
        ).fetchall()

        tasks = []
        dev_seconds = []
        for r in t_rows:
            item = dict(r)
            tempos = calculate_task_times(item["id"], conn=conn)
            item["tempo_dev_s"] = tempos["DESENVOLVIMENTO"]["segundos"]
            item["tempo_dev_txt"] = tempos["DESENVOLVIMENTO"]["texto"]
            item["atrasada"] = bool(
                item["prazo_previsto"]
                and item["prazo_previsto"] < today_str
                and item["etapa_atual"] != "CONCLUIDA"
            )
            if item["tempo_dev_s"] > 0:
                dev_seconds.append(item["tempo_dev_s"])
            tasks.append(item)

        hist_rows = conn.execute(
            """
            SELECT h.registrado_em, t.codigo, h.tipo_movimentacao, h.descricao_enc, h.percentual
            FROM historico_tarefas h
            JOIN tarefas t ON t.id = h.tarefa_id
            WHERE h.usuario_id = ?
            ORDER BY h.id DESC
            LIMIT 30
            """,
            (target_user["id"],),
        ).fetchall()

    total = len(tasks)
    em_dev = sum(1 for t in tasks if t["etapa_atual"] == "DESENVOLVIMENTO")
    em_fin = sum(1 for t in tasks if t["etapa_atual"] == "FINALIZACAO")
    concluidas = sum(1 for t in tasks if t["etapa_atual"] == "CONCLUIDA")
    atrasadas = sum(1 for t in tasks if t["atrasada"])
    media_dev = format_duration(sum(dev_seconds) / len(dev_seconds)) if dev_seconds else "00h 00m"

    c1, c2, c3, c4, c5 = st.columns(5)
    with c1:
        render_kpi_card("Minhas Tarefas", total, "Total atribuídas", "#0F172A")
    with c2:
        render_kpi_card("Em Andamento", em_dev, "Desenvolvimento", "#2563EB")
    with c3:
        render_kpi_card("Validação", em_fin, "Finalização", "#7C3AED")
    with c4:
        render_kpi_card("Entregues", concluidas, "Concluídas", "#059669")
    with c5:
        render_kpi_card("Atrasadas", atrasadas, f"Tempo médio dev: {media_dev}", "#EF4444" if atrasadas else "#64748B")

    t_list, t_hist = st.tabs(["Tarefas Atribuídas", "Histórico de Atividades"])
    with t_list:
        if not tasks:
            st.info("Nenhuma tarefa atribuída a este integrante.")
        else:
            df = pd.DataFrame(tasks)[
                [
                    "codigo",
                    "projeto_codigo",
                    "titulo",
                    "prioridade",
                    "etapa_atual",
                    "percentual_conclusao",
                    "prazo_previsto",
                    "tempo_dev_txt",
                    "atrasada",
                ]
            ]
            df.columns = [
                "Código",
                "Projeto",
                "Título",
                "Prioridade",
                "Etapa",
                "%",
                "Prazo",
                "Tempo Dev",
                "Atrasada",
            ]
            st.dataframe(df, use_container_width=True, hide_index=True)

    with t_hist:
        if not hist_rows:
            st.caption("Sem atividades registradas ainda.")
        else:
            for h in hist_rows:
                pct = f" • {h['percentual']}%" if h["percentual"] is not None else ""
                desc = decrypt_text(h["descricao_enc"]) or ""
                st.markdown(
                    f"""
                    <div class="timeline-item">
                        <div class="timeline-date">{h['registrado_em']} — {h['codigo']} ({h['tipo_movimentacao']}{pct})</div>
                        <div class="timeline-body">{desc}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )