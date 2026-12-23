import streamlit as st

PRIORITY_COLORS = {
    "Baixa": "#10B981",
    "Média": "#3B82F6",
    "Alta": "#F59E0B",
    "Urgente": "#EF4444",
}

STAGE_LABELS = {
    "PROJETO": "PROJETO",
    "DESENVOLVIMENTO": "DESENVOLVIMENTO",
    "FINALIZACAO": "FINALIZAÇÃO",
    "CONCLUIDA": "CONCLUÍDA",
}

STAGE_COLORS = {
    "PROJETO": "#64748B",
    "DESENVOLVIMENTO": "#2563EB",
    "FINALIZACAO": "#7C3AED",
    "CONCLUIDA": "#059669",
}


def apply_custom_theme() -> None:
    """Injeta CSS global profissional para substituir a aparência padrão do Streamlit."""
    st.markdown(
        """
        <style>
        /* Layout geral */
        .block-container {
            padding-top: 1.4rem;
            padding-bottom: 2.5rem;
            max-width: 1480px;
        }

        /* Sidebar refinada */
        section[data-testid="stSidebar"] {
            background: linear-gradient(180deg, #0F172A 0%, #1E293B 100%);
            border-right: 1px solid #334155;
        }
        section[data-testid="stSidebar"] * {
            color: #F1F5F9 !important;
        }
        section[data-testid="stSidebar"] .stRadio label:hover {
            background-color: rgba(59, 130, 246, 0.15);
            border-radius: 6px;
        }

        /* KPI Cards */
        .kpi-card {
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 12px;
            padding: 16px 18px;
            box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06);
            margin-bottom: 10px;
            border-left: 4px solid #2563EB;
        }
        .kpi-label {
            font-size: 0.78rem;
            font-weight: 600;
            color: #64748B;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            margin-bottom: 4px;
        }
        .kpi-value {
            font-size: 1.65rem;
            font-weight: 700;
            color: #0F172A;
            line-height: 1.15;
        }
        .kpi-sub {
            font-size: 0.76rem;
            color: #94A3B8;
            margin-top: 4px;
        }

        /* Cabeçalho de coluna Kanban */
        .kanban-header {
            padding: 10px 14px;
            border-radius: 10px;
            color: #FFFFFF;
            font-weight: 700;
            font-size: 0.90rem;
            letter-spacing: 0.03em;
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 12px;
        }
        .kanban-count {
            background: rgba(255, 255, 255, 0.22);
            padding: 2px 9px;
            border-radius: 999px;
            font-size: 0.78rem;
        }

        /* Card Kanban */
        .task-card {
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 10px;
            padding: 13px 14px;
            margin-bottom: 10px;
            box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05);
            transition: transform 0.12s ease, box-shadow 0.12s ease;
        }
        .task-card:hover {
            box-shadow: 0 4px 12px rgba(15, 23, 42, 0.10);
        }
        .task-card-overdue {
            border-left: 4px solid #EF4444;
        }
        .task-code {
            font-size: 0.73rem;
            font-weight: 700;
            color: #475569;
            font-family: monospace;
        }
        .task-title {
            font-size: 0.95rem;
            font-weight: 600;
            color: #0F172A;
            margin: 5px 0 6px 0;
            line-height: 1.3;
        }
        .task-meta {
            font-size: 0.76rem;
            color: #64748B;
            line-height: 1.5;
        }
        .badge {
            display: inline-block;
            padding: 2px 8px;
            border-radius: 999px;
            font-size: 0.70rem;
            font-weight: 700;
            color: #FFFFFF;
            margin-right: 4px;
        }
        .badge-overdue {
            background: #DC2626;
        }

        /* Linha do tempo */
        .timeline-item {
            border-left: 3px solid #2563EB;
            padding: 6px 0 10px 14px;
            margin-left: 6px;
            margin-bottom: 4px;
            background: #F8FAFC;
            border-radius: 0 8px 8px 0;
        }
        .timeline-date {
            font-size: 0.75rem;
            color: #64748B;
            font-weight: 600;
        }
        .timeline-body {
            font-size: 0.88rem;
            color: #0F172A;
            margin-top: 2px;
        }

        /* Barra de progresso fina */
        .mini-progress-bg {
            width: 100%;
            height: 6px;
            background: #E2E8F0;
            border-radius: 999px;
            overflow: hidden;
            margin: 6px 0;
        }
        .mini-progress-fill {
            height: 100%;
            background: #2563EB;
            border-radius: 999px;
        }
        section[data-testid="stSidebar"] button {
        background-color: #1E293B !important;
        border: 1px solid #475569 !important;
        color: #F8FAFC !important;
        }
        section[data-testid="stSidebar"] code {
        background-color: #334155 !important;
        color: #F8FAFC !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_kpi_card(label: str, value: str | int, sub: str = "", color: str = "#2563EB") -> None:
    st.markdown(
        f"""
        <div class="kpi-card" style="border-left-color:{color};">
            <div class="kpi-label">{label}</div>
            <div class="kpi-value">{value}</div>
            <div class="kpi-sub">{sub}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def priority_badge_html(prioridade: str) -> str:
    color = PRIORITY_COLORS.get(prioridade, "#64748B")
    return f'<span class="badge" style="background:{color};">{prioridade}</span>'