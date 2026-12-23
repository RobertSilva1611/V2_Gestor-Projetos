import sqlite3
from contextlib import contextmanager
from typing import Iterator
import config

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except ImportError:
    psycopg2 = None
    RealDictCursor = None


def is_postgres() -> bool:
    """Retorna True quando DATABASE_URL está configurada para PostgreSQL."""
    url = (config.DATABASE_URL or "").strip()
    return url.startswith("postgres://") or url.startswith("postgresql://")


def _normalize_pg_url(url: str) -> str:
    # Alguns provedores ainda fornecem 'postgres://', que o psycopg2 prefere como 'postgresql://'
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


def _translate_sql(sql: str) -> str:
    """Converte placeholders '?' (SQLite) para '%s' (PostgreSQL)."""
    return sql.replace("?", "%s")


class _PostgresCursorWrapper:
    def __init__(self, cursor):
        self._cur = cursor
        self._lastrowid = None

    @property
    def lastrowid(self):
        if self._lastrowid is not None:
            return self._lastrowid
        return getattr(self._cur, "lastrowid", None)

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def __iter__(self):
        return iter(self._cur)


class _PostgresConnWrapper:
    """Wrapper leve para manter a mesma interface do sqlite3.Connection."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql: str, params=()):
        translated = _translate_sql(sql)
        cur = self._conn.cursor(cursor_factory=RealDictCursor)

        # Em PostgreSQL, 'lastrowid' exige RETURNING id em INSERTs
        sql_upper = translated.strip().upper()
        needs_id = (
            sql_upper.startswith("INSERT INTO ")
            and "RETURNING " not in sql_upper
            and "ON CONFLICT" not in sql_upper
            and "CONFIGURACOES" not in sql_upper.split("(")[0]
            and "DESENVOLVEDORES_TAREFAS" not in sql_upper.split("(")[0]
            and "PROJETOS_DESENVOLVEDORES" not in sql_upper.split("(")[0]
        )

        if needs_id:
            try:
                cur.execute(translated.rstrip(";") + " RETURNING id", params or ())
                wrapper = _PostgresCursorWrapper(cur)
                row = cur.fetchone()
                if row and "id" in row:
                    wrapper._lastrowid = row["id"]
                return wrapper
            except psycopg2.Error:
                self._conn.rollback()
                raise

        cur.execute(translated, params or ())
        return _PostgresCursorWrapper(cur)

    def executescript(self, script: str):
        cur = self._conn.cursor()
        cur.execute(script)
        return cur

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def _configure_sqlite(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")


@contextmanager
def get_connection() -> Iterator:
    """Context manager unificado: PostgreSQL (nuvem) ou SQLite (local)."""
    if is_postgres():
        if psycopg2 is None:
            raise RuntimeError(
                "psycopg2-binary não instalado. Execute: pip install psycopg2-binary"
            )
        raw_conn = psycopg2.connect(
            _normalize_pg_url(config.DATABASE_URL),
            connect_timeout=10,
        )
        conn = _PostgresConnWrapper(raw_conn)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        conn = sqlite3.connect(str(config.DB_PATH), timeout=10.0)
        try:
            _configure_sqlite(conn)
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()