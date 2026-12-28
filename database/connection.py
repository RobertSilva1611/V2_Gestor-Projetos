import sqlite3
import threading
from contextlib import contextmanager
from typing import Iterator
import config

try:
    import psycopg2
    from psycopg2 import pool
    from psycopg2.extras import RealDictCursor
except ImportError:
    psycopg2 = None
    pool = None
    RealDictCursor = None

_pg_pool = None
_pg_pool_lock = threading.Lock()


def is_postgres() -> bool:
    """Retorna True quando DATABASE_URL está configurada para PostgreSQL."""
    url = (config.DATABASE_URL or "").strip()
    return url.startswith("postgres://") or url.startswith("postgresql://")


def _normalize_pg_url(url: str) -> str:
    # Alguns provedores ainda fornecem 'postgres://', que o psycopg2 prefere como 'postgresql://'
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


def _get_pg_pool():
    """Inicializa e reutiliza um pool de conexões thread-safe para o PostgreSQL."""
    global _pg_pool
    if _pg_pool is None:
        with _pg_pool_lock:
            if _pg_pool is None:
                _pg_pool = pool.ThreadedConnectionPool(
                    minconn=1,
                    maxconn=10,
                    dsn=_normalize_pg_url(config.DATABASE_URL),
                    connect_timeout=10,
                    keepalives=1,
                    keepalives_idle=30,
                    keepalives_interval=10,
                    keepalives_count=5,
                )
    return _pg_pool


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
    """Context manager unificado: PostgreSQL com pool (nuvem) ou SQLite (local)."""
    if is_postgres():
        if psycopg2 is None:
            raise RuntimeError(
                "psycopg2-binary não instalado. Execute: pip install psycopg2-binary"
            )
        pg_pool = _get_pg_pool()
        raw_conn = None

        # Tenta obter uma conexão viva (até 2 tentativas caso o Neon tenha derrubado a ociosa)
        for _ in range(2):
            candidate = pg_pool.getconn()
            if candidate.closed:
                pg_pool.putconn(candidate, close=True)
                continue
            try:
                with candidate.cursor() as cur:
                    cur.execute("SELECT 1")
                raw_conn = candidate
                break
            except (psycopg2.OperationalError, psycopg2.InterfaceError):
                pg_pool.putconn(candidate, close=True)

        if raw_conn is None:
            raw_conn = pg_pool.getconn()

        conn = _PostgresConnWrapper(raw_conn)
        discard = False
        try:
            yield conn
            conn.commit()
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            discard = True
            raise
        except Exception:
            if not raw_conn.closed:
                conn.rollback()
            raise
        finally:
            pg_pool.putconn(raw_conn, close=discard or bool(raw_conn.closed))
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