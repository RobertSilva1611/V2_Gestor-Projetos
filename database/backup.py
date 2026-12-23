import sqlite3
from datetime import datetime
from pathlib import Path
import config


def create_backup(label: str = "auto") -> Path:
    """Gera backup consistente do banco SQLite e remove cópias antigas excedentes."""
    if not config.DB_PATH.exists():
        raise FileNotFoundError(f"Banco de dados não encontrado em: {config.DB_PATH}")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_label = "".join(ch for ch in label if ch.isalnum() or ch in ("_", "-")) or "auto"
    backup_path = config.BACKUP_DIR / f"gestor_projetos_{safe_label}_{timestamp}.db"

    source_conn = sqlite3.connect(str(config.DB_PATH), timeout=10.0)
    dest_conn = sqlite3.connect(str(backup_path), timeout=10.0)
    try:
        with dest_conn:
            source_conn.backup(dest_conn)
    finally:
        dest_conn.close()
        source_conn.close()

    _apply_retention_policy()
    return backup_path


def _apply_retention_policy() -> None:
    """Mantém apenas os N backups mais recentes definidos em config.BACKUP_RETENTION_COUNT."""
    backups = sorted(
        config.BACKUP_DIR.glob("gestor_projetos_*.db"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old_file in backups[config.BACKUP_RETENTION_COUNT :]:
        try:
            old_file.unlink()
        except OSError:
            pass


def list_backups() -> list[dict]:
    """Lista backups disponíveis ordenados do mais recente ao mais antigo."""
    backups = sorted(
        config.BACKUP_DIR.glob("gestor_projetos_*.db"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    result = []
    for path in backups:
        stat = path.stat()
        result.append(
            {
                "arquivo": path.name,
                "caminho": str(path),
                "tamanho_kb": round(stat.st_size / 1024, 2),
                "criado_em": datetime.fromtimestamp(stat.st_mtime).strftime("%d/%m/%Y %H:%M:%S"),
            }
        )
    return result