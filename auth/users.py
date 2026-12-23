from datetime import datetime
import config
from database.connection import get_connection
from database.security import hash_password, verify_password, needs_rehash
from auth.permissions import require_permission
from services.audit import log_audit


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def authenticate_user(email: str, password: str) -> dict | None:
    """Autentica usuário por e-mail/senha (Argon2id) e atualiza ultimo_acesso."""
    clean_email = (email or "").strip().lower()
    if not clean_email or not password:
        return None

    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT id, nome_completo, email, senha_hash, perfil, ativo
            FROM usuarios
            WHERE email = ?
            """,
            (clean_email,),
        ).fetchone()

        if not row or not row["ativo"]:
            log_audit(
                acao="LOGIN_FALHA",
                entidade="usuarios",
                detalhes=f"Tentativa falha para {clean_email}",
                conn=conn,
            )
            return None

        if not verify_password(password, row["senha_hash"]):
            log_audit(
                acao="LOGIN_FALHA",
                entidade="usuarios",
                usuario_id=row["id"],
                entidade_id=row["id"],
                detalhes=f"Senha incorreta para {clean_email}",
                conn=conn,
            )
            return None

        # Atualiza hash automaticamente caso os parâmetros Argon2 tenham evoluído
        if needs_rehash(row["senha_hash"]):
            conn.execute(
                "UPDATE usuarios SET senha_hash = ? WHERE id = ?",
                (hash_password(password), row["id"]),
            )

        conn.execute(
            "UPDATE usuarios SET ultimo_acesso = ? WHERE id = ?",
            (_now_iso(), row["id"]),
        )

        return {
            "id": row["id"],
            "nome_completo": row["nome_completo"],
            "email": row["email"],
            "perfil": row["perfil"],
            "ativo": bool(row["ativo"]),
        }


def list_users(actor: dict, only_active: bool = False) -> list[dict]:
    """Lista usuários cadastrados (requer permissão usuarios:listar)."""
    require_permission(actor, "usuarios:listar")
    sql = """
        SELECT id, nome_completo, email, perfil, ativo, criado_em, ultimo_acesso
        FROM usuarios
    """
    if only_active:
        sql += " WHERE ativo = 1"
    sql += " ORDER BY nome_completo ASC"

    with get_connection() as conn:
        rows = conn.execute(sql).fetchall()

    return [dict(r) for r in rows]


def create_user(
    actor: dict,
    nome_completo: str,
    email: str,
    password: str,
    perfil: str,
) -> int:
    """Cria novo usuário (somente ADMIN)."""
    require_permission(actor, "usuarios:gerenciar")

    clean_name = (nome_completo or "").strip()
    clean_email = (email or "").strip().lower()
    if not clean_name:
        raise ValueError("Informe o nome completo.")
    if "@" not in clean_email:
        raise ValueError("Informe um e-mail válido.")
    if perfil not in config.PERFIS:
        raise ValueError(f"Perfil inválido. Use: {', '.join(config.PERFIS)}")

    senha_hash = hash_password(password)
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO usuarios (nome_completo, email, senha_hash, perfil, ativo, criado_em)
            VALUES (?, ?, ?, ?, 1, ?)
            """,
            (clean_name, clean_email, senha_hash, perfil, _now_iso()),
        )
        new_id = cursor.lastrowid
        log_audit(
            acao="USUARIO_CRIADO",
            entidade="usuarios",
            usuario_id=actor["id"],
            entidade_id=new_id,
            detalhes=f"Usuário {clean_email} criado com perfil {perfil}",
            conn=conn,
        )
        return new_id


def set_user_active(actor: dict, user_id: int, ativo: bool) -> None:
    """Ativa ou desativa um usuário (somente ADMIN)."""
    require_permission(actor, "usuarios:gerenciar")
    if actor["id"] == user_id and not ativo:
        raise ValueError("Você não pode desativar sua própria conta.")

    with get_connection() as conn:
        conn.execute("UPDATE usuarios SET ativo = ? WHERE id = ?", (1 if ativo else 0, user_id))
        log_audit(
            acao="USUARIO_ATIVADO" if ativo else "USUARIO_DESATIVADO",
            entidade="usuarios",
            usuario_id=actor["id"],
            entidade_id=user_id,
            detalhes=f"Status ativo definido como {ativo}",
            conn=conn,
        )


def admin_reset_password(actor: dict, user_id: int, new_password: str) -> None:
    """Permite ao Administrador redefinir a senha de qualquer usuário."""
    require_permission(actor, "usuarios:gerenciar")
    senha_hash = hash_password(new_password)

    with get_connection() as conn:
        conn.execute("UPDATE usuarios SET senha_hash = ? WHERE id = ?", (senha_hash, user_id))
        log_audit(
            acao="SENHA_REDEFINIDA_ADMIN",
            entidade="usuarios",
            usuario_id=actor["id"],
            entidade_id=user_id,
            detalhes="Senha redefinida pelo administrador.",
            conn=conn,
        )