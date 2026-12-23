import streamlit as st
import config
from database.migrations import init_database
from auth.session import get_current_user, start_session, end_session
from auth.users import authenticate_user
from auth.permissions import has_permission
from components.theme import apply_custom_theme
from modules.kanban_board import render_kanban_page
from modules.projects import render_projects_page
from modules.tasks import render_tasks_page
from modules.developers import render_developers_page
from modules.dashboard import render_dashboard_page
from modules.admin_settings import render_admin_page

st.set_page_config(
    page_title=config.APP_NAME,
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

apply_custom_theme()

# Inicializa banco, índices e Admin inicial de forma idempotente
try:
    init_database()
except Exception as exc:
    st.error(f"Erro ao inicializar o banco de dados: {exc}")
    st.stop()


def render_login_screen() -> None:
    _, center, _ = st.columns([1.2, 1.4, 1.2])
    with center:
        st.markdown(
            f"""
            <div style="text-align:center; padding: 1.5rem 0 1rem 0;">
                <h1 style="margin-bottom:0.2rem;">{config.APP_NAME}</h1>
                <p style="color:#64748B; font-size:0.95rem;">
                    Plataforma segura de gestão de projetos, tarefas e BI
                </p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        with st.form("login_form"):
            email = st.text_input("E-mail", placeholder="seu.email@empresa.local")
            password = st.text_input("Senha", type="password", placeholder="••••••••")
            submit = st.form_submit_button("Entrar", type="primary", use_container_width=True)
            if submit:
                user = authenticate_user(email, password)
                if user:
                    start_session(user)
                    st.rerun()
                else:
                    st.error("Credenciais inválidas ou usuário inativo.")


user = get_current_user()
if not user:
    render_login_screen()
    st.stop()

# Menu lateral dinâmico conforme RBAC
menu_options = ["Kanban", "Projetos", "Painel Desenvolvedor"]
if has_permission(user, "dashboard:executivo"):
    menu_options.insert(0, "Dashboard")
if has_permission(user, "admin:configuracoes"):
    menu_options.append("Administração")

with st.sidebar:
    st.markdown(f"### {config.APP_NAME.split('—')[0].strip()}")
    st.caption(f"👤 **{user['nome_completo']}**\n\nPerfil: `{user['perfil']}`")
    st.divider()
    page = st.radio("Navegação", menu_options, label_visibility="collapsed")
    st.divider()
    if st.button("Sair", use_container_width=True):
        end_session(reason="LOGOUT")
        st.rerun()

# Roteamento
if page == "Dashboard":
    render_dashboard_page(user)
elif page == "Kanban":
    render_kanban_page(user)
elif page == "Projetos":
    render_projects_page(user)
elif page == "Painel Desenvolvedor":
    render_developers_page(user)
elif page == "Administração":
    render_admin_page(user)