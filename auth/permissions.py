from functools import wraps
from typing import Callable, Any


class PermissionDeniedError(PermissionError):
    """Exceção lançada quando o usuário não tem permissão para uma ação."""


PERMISSIONS_MATRIX: dict[str, set[str]] = {
    "ADMIN": {
        "usuarios:gerenciar",
        "usuarios:listar",
        "projetos:criar",
        "projetos:editar",
        "projetos:ver_todos",
        "tarefas:criar",
        "tarefas:editar_qualquer",
        "tarefas:ver_todas",
        "tarefas:movimentar",
        "tarefas:reabrir",
        "tarefas:excluir",
        "dashboard:executivo",
        "equipe:ver_painel",
        "admin:configuracoes",
        "admin:auditoria",
        "admin:backup",
    },
    "GESTOR": {
        "usuarios:listar",
        "projetos:criar",
        "projetos:editar",
        "projetos:ver_todos",
        "tarefas:criar",
        "tarefas:editar_qualquer",
        "tarefas:ver_todas",
        "tarefas:movimentar",
        "tarefas:reabrir",
        "dashboard:executivo",
        "equipe:ver_painel",
    },
    "DEV": {
        "tarefas:ver_atribuidas",
        "tarefas:atualizar_propria",
        "tarefas:movimentar",
        "tarefas:comentar",
        "painel:proprio",
    },
}


def has_permission(user: dict | None, permission: str) -> bool:
    if not user or not user.get("ativo", True):
        return False
    perfil = user.get("perfil", "")
    return permission in PERMISSIONS_MATRIX.get(perfil, set())


def require_permission(user: dict | None, permission: str) -> None:
    if not has_permission(user, permission):
        raise PermissionDeniedError(
            f"Acesso negado: perfil '{user.get('perfil') if user else 'ANÔNIMO'}' "
            f"não possui a permissão '{permission}'."
        )


def require_roles(user: dict | None, allowed_roles: tuple[str, ...]) -> None:
    if not user or user.get("perfil") not in allowed_roles:
        raise PermissionDeniedError(
            f"Acesso negado: requer perfil em {', '.join(allowed_roles)}."
        )


def guard(permission: str) -> Callable:
    """Decorator para funções de serviço que recebem `actor` (dict) como 1º arg ou kwarg."""
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            actor = kwargs.get("actor") or (args[0] if args else None)
            require_permission(actor, permission)
            return func(*args, **kwargs)
        return wrapper
    return decorator