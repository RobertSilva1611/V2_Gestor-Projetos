import pandas as pd
import streamlit as st
import config
from auth.permissions import has_permission
from auth.users import list_users, create_user, set_user_active, admin_reset_password
from database.backup import create_backup, list_backups
from services.audit import get_audit_logs


def render_admin_page(user: dict) -> None:
    st.title("⚙️ Administração & Segurança")
    if not has_permission(user, "admin:configuracoes"):
        st.error("Acesso exclusivo ao perfil Administrador.")
        return

    tab_users, tab_backup, tab_audit = st.tabs(["Usuários & Permissões", "Backups", "Logs de Auditoria"])

    with tab_users:
        st.subheader("Novo Usuário")
        with st.form("form_novo_usuario", clear_on_submit=True):
            c1, c2 = st.columns(2)
            nome = c1.text_input("Nome completo *")
            email = c2.text_input("E-mail *")
            c3, c4 = st.columns(2)
            senha = c3.text_input("Senha inicial (mín. 8 caracteres) *", type="password")
            perfil = c4.selectbox("Perfil de acesso", config.PERFIS, index=2)
            if st.form_submit_button("Criar Usuário", type="primary"):
                try:
                    uid = create_user(user, nome, email, senha, perfil)
                    st.success(f"Usuário criado com sucesso! (ID #{uid})")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

        st.divider()
        st.subheader("Usuários Cadastrados")
        users = list_users(user, only_active=False)
        u_df = pd.DataFrame(users)
        if not u_df.empty:
            u_df["ativo"] = u_df["ativo"].map({1: "Ativo", 0: "Inativo"})
            u_df.columns = ["ID", "Nome", "E-mail", "Perfil", "Status", "Criado em", "Último acesso"]
            st.dataframe(u_df, use_container_width=True, hide_index=True)

            u_map = {f"{u['nome_completo']} ({u['email']})": u for u in users}
            sel_u_lbl = st.selectbox("Gerenciar usuário", list(u_map.keys()))
            sel_u = u_map[sel_u_lbl]

            col_a, col_b = st.columns(2)
            with col_a:
                if sel_u["ativo"]:
                    if st.button("Desativar Usuário", type="secondary"):
                        try:
                            set_user_active(user, sel_u["id"], False)
                            st.success("Usuário desativado.")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))
                else:
                    if st.button("Reativar Usuário", type="primary"):
                        try:
                            set_user_active(user, sel_u["id"], True)
                            st.success("Usuário reativado.")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

            with col_b:
                with st.form("form_reset_senha", clear_on_submit=True):
                    nova_s = st.text_input("Nova senha (mín. 8 caracteres)", type="password")
                    if st.form_submit_button("Redefinir Senha"):
                        try:
                            admin_reset_password(user, sel_u["id"], nova_s)
                            st.success("Senha redefinida com sucesso.")
                        except Exception as exc:
                            st.error(str(exc))

    with tab_backup:
        st.subheader("Backup do Banco de Dados")
        if st.button("Executar Backup Manual Agora", type="primary"):
            try:
                bpath = create_backup(label="manual")
                st.success(f"Backup gerado: `{bpath.name}`")
            except Exception as exc:
                st.error(str(exc))

        backups = list_backups()
        if backups:
            st.dataframe(pd.DataFrame(backups)[["arquivo", "tamanho_kb", "criado_em"]], use_container_width=True, hide_index=True)
        else:
            st.caption("Nenhum backup encontrado ainda.")

    with tab_audit:
        st.subheader("Trilha de Auditoria (últimos 200 eventos)")
        logs = get_audit_logs(limit=200)
        if logs:
            st.dataframe(pd.DataFrame(logs), use_container_width=True, hide_index=True)
        else:
            st.caption("Nenhum evento registrado ainda.")