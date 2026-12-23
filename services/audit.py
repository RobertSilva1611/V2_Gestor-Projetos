from datetime import datetime
from database.connection import get_connection
from database.security import encrypt_text, decrypt_text


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log_audit(
    acao: str,
    entidade: str,
    usuario_id: int | None = None,
    entidade_id: str | int | None = None,
    detalhes: str | None = None,
    conn=None,
) -> None:
    """Registra uma operação auditável em logs_auditoria (append-only)."""
    params = (
        usuario_id,
        acao,
        entidade,
        str(entidade_id) if entidade_id is not None else None,
        encrypt_text(detalhes) if detalhes else None,
        _now_iso(),
    )
    sql = """
        INSERT INTO logs_auditoria (usuario_id, acao, entidade, entidade_id, detalhes_enc, data_hora)
        VALUES (?, ?, ?, ?, ?, ?)
    """
    if conn is not None:
        conn.execute(sql, params)
        return

    with get_connection() as local_conn:
        local_conn.execute(sql, params)


def log_task_history(
    tarefa_id: int,
    usuario_id: int,
    tipo_movimentacao: str,
    descricao: str,
    etapa_anterior: str | None = None,
    nova_etapa: str | None = None,
    percentual: int | None = None,
    conn=None,
) -> None:
    """Registra um evento imutável na linha do tempo da tarefa."""
    params = (
        tarefa_id,
        usuario_id,
        tipo_movimentacao,
        etapa_anterior,
        nova_etapa,
        encrypt_text(descricao),
        percentual,
        _now_iso(),
    )
    sql = """
        INSERT INTO historico_tarefas
            (tarefa_id, usuario_id, tipo_movimentacao, etapa_anterior, nova_etapa, descricao_enc, percentual, registrado_em)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """
    if conn is not None:
        conn.execute(sql, params)
        return

    with get_connection() as local_conn:
        local_conn.execute(sql, params)


def get_audit_logs(limit: int = 200) -> list[dict]:
    """Consulta os logs de auditoria mais recentes já descriptografados."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                l.id,
                l.data_hora,
                COALESCE(u.nome_completo, 'Sistema') AS usuario,
                u.perfil,
                l.acao,
                l.entidade,
                l.entidade_id,
                l.detalhes_enc
            FROM logs_auditoria l
            LEFT JOIN usuarios u ON u.id = l.usuario_id
            ORDER BY l.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return [
        {
            "id": r["id"],
            "data_hora": r["data_hora"],
            "usuario": r["usuario"],
            "perfil": r["perfil"] or "-",
            "acao": r["acao"],
            "entidade": r["entidade"],
            "entidade_id": r["entidade_id"] or "-",
            "detalhes": decrypt_text(r["detalhes_enc"]) if r["detalhes_enc"] else "",
        }
        for r in rows
    ]