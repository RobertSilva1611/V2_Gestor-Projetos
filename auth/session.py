from datetime import datetime, timedelta
import streamlit as st
import config
from services.audit import log_audit

SESSION_USER_KEY = "auth_user"
SESSION_LAST_ACTIVITY_KEY = "auth_last_activity"


def start_session(user: dict) -> None:
    """Inicia sessão autenticada no estado do Streamlit."""
    st.session_state[SESSION_USER_KEY] = {
        "id": user["id"],
        "nome_completo": user["nome_completo"],
        "email": user["email"],
        "perfil": user["perfil"],
        "ativo": bool(user["ativo"]),
    }
    st.session_state[SESSION_LAST_ACTIVITY_KEY] = datetime.now()
    log_audit(
        acao="LOGIN",
        entidade="usuarios",
        usuario_id=user["id"],
        entidade_id=user["id"],
        detalhes=f"Login realizado por {user['email']}",
    )


def get_current_user() -> dict | None:
    """Retorna o usuário logado se a sessão for válida e não expirada."""
    user = st.session_state.get(SESSION_USER_KEY)
    last_activity = st.session_state.get(SESSION_LAST_ACTIVITY_KEY)

    if not user or not last_activity:
        return None

    timeout = timedelta(minutes=config.SESSION_TIMEOUT_MINUTES)
    if datetime.now() - last_activity > timeout:
        end_session(reason="TIMEOUT")
        return None

    st.session_state[SESSION_LAST_ACTIVITY_KEY] = datetime.now()
    return user


def end_session(reason: str = "LOGOUT") -> None:
    """Encerra a sessão atual e registra o evento de auditoria."""
    user = st.session_state.get(SESSION_USER_KEY)
    if user:
        log_audit(
            acao=reason,
            entidade="usuarios",
            usuario_id=user["id"],
            entidade_id=user["id"],
            detalhes=f"Sessão encerrada ({reason})",
        )
    st.session_state.pop(SESSION_USER_KEY, None)
    st.session_state.pop(SESSION_LAST_ACTIVITY_KEY, None)