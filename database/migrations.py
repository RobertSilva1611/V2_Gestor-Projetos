from datetime import datetime
import config
from database.connection import get_connection, is_postgres
from database.security import hash_password


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


_SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome_completo TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    senha_hash TEXT NOT NULL,
    perfil TEXT NOT NULL CHECK (perfil IN ('ADMIN', 'GESTOR', 'DEV')),
    ativo INTEGER NOT NULL DEFAULT 1,
    criado_em TEXT NOT NULL,
    ultimo_acesso TEXT
);

CREATE TABLE IF NOT EXISTS projetos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo TEXT NOT NULL UNIQUE,
    nome TEXT NOT NULL,
    descricao_enc TEXT,
    solicitante TEXT,
    gestor_id INTEGER,
    data_abertura TEXT NOT NULL,
    prazo_previsto TEXT,
    status TEXT NOT NULL DEFAULT 'Ativo',
    prioridade TEXT NOT NULL CHECK (prioridade IN ('Baixa', 'Média', 'Alta', 'Urgente')),
    criado_em TEXT NOT NULL,
    FOREIGN KEY (gestor_id) REFERENCES usuarios(id)
);

CREATE TABLE IF NOT EXISTS projetos_desenvolvedores (
    projeto_id INTEGER NOT NULL,
    usuario_id INTEGER NOT NULL,
    PRIMARY KEY (projeto_id, usuario_id),
    FOREIGN KEY (projeto_id) REFERENCES projetos(id) ON DELETE CASCADE,
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tarefas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo TEXT NOT NULL UNIQUE,
    projeto_id INTEGER NOT NULL,
    titulo TEXT NOT NULL,
    descricao_enc TEXT,
    solicitante TEXT,
    prioridade TEXT NOT NULL CHECK (prioridade IN ('Baixa', 'Média', 'Alta', 'Urgente')),
    categoria TEXT NOT NULL,
    etapa_atual TEXT NOT NULL CHECK (etapa_atual IN ('PROJETO', 'DESENVOLVIMENTO', 'FINALIZACAO', 'CONCLUIDA')),
    percentual_conclusao INTEGER NOT NULL DEFAULT 0 CHECK (percentual_conclusao BETWEEN 0 AND 100),
    etapa_tecnica TEXT,
    impedimento_enc TEXT,
    observacoes_enc TEXT,
    resultado_entrega_enc TEXT,
    validador_id INTEGER,
    ciclo_atual INTEGER NOT NULL DEFAULT 1,
    data_cadastro TEXT NOT NULL,
    data_entrada_dev TEXT,
    data_entrada_finalizacao TEXT,
    data_conclusao TEXT,
    prazo_previsto TEXT,
    ultima_atualizacao TEXT NOT NULL,
    criado_por INTEGER NOT NULL,
    FOREIGN KEY (projeto_id) REFERENCES projetos(id),
    FOREIGN KEY (validador_id) REFERENCES usuarios(id),
    FOREIGN KEY (criado_por) REFERENCES usuarios(id)
);

CREATE TABLE IF NOT EXISTS desenvolvedores_tarefas (
    tarefa_id INTEGER NOT NULL,
    usuario_id INTEGER NOT NULL,
    atribuido_em TEXT NOT NULL,
    PRIMARY KEY (tarefa_id, usuario_id),
    FOREIGN KEY (tarefa_id) REFERENCES tarefas(id) ON DELETE CASCADE,
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS historico_tarefas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tarefa_id INTEGER NOT NULL,
    usuario_id INTEGER NOT NULL,
    tipo_movimentacao TEXT NOT NULL,
    etapa_anterior TEXT,
    nova_etapa TEXT,
    descricao_enc TEXT NOT NULL,
    percentual INTEGER,
    registrado_em TEXT NOT NULL,
    FOREIGN KEY (tarefa_id) REFERENCES tarefas(id),
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
);

CREATE TABLE IF NOT EXISTS movimentacoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tarefa_id INTEGER NOT NULL,
    usuario_id INTEGER NOT NULL,
    etapa_origem TEXT,
    etapa_destino TEXT NOT NULL,
    ciclo INTEGER NOT NULL,
    motivo_enc TEXT,
    data_hora TEXT NOT NULL,
    FOREIGN KEY (tarefa_id) REFERENCES tarefas(id),
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
);

CREATE TABLE IF NOT EXISTS registros_tempo (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tarefa_id INTEGER NOT NULL,
    etapa TEXT NOT NULL CHECK (etapa IN ('PROJETO', 'DESENVOLVIMENTO', 'FINALIZACAO')),
    ciclo INTEGER NOT NULL DEFAULT 1,
    inicio_em TEXT NOT NULL,
    fim_em TEXT,
    duracao_segundos INTEGER,
    FOREIGN KEY (tarefa_id) REFERENCES tarefas(id)
);

CREATE TABLE IF NOT EXISTS comentarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tarefa_id INTEGER NOT NULL,
    usuario_id INTEGER NOT NULL,
    tipo TEXT NOT NULL DEFAULT 'COMENTARIO' CHECK (tipo IN ('COMENTARIO', 'IMPEDIMENTO', 'ATUALIZACAO')),
    conteudo_enc TEXT NOT NULL,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (tarefa_id) REFERENCES tarefas(id),
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
);

CREATE TABLE IF NOT EXISTS anexos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tarefa_id INTEGER NOT NULL,
    nome_original TEXT NOT NULL,
    nome_armazenado TEXT NOT NULL UNIQUE,
    tamanho_bytes INTEGER NOT NULL,
    sha256_hash TEXT NOT NULL,
    enviado_por INTEGER NOT NULL,
    enviado_em TEXT NOT NULL,
    FOREIGN KEY (tarefa_id) REFERENCES tarefas(id),
    FOREIGN KEY (enviado_por) REFERENCES usuarios(id)
);

CREATE TABLE IF NOT EXISTS configuracoes (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS logs_auditoria (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id INTEGER,
    acao TEXT NOT NULL,
    entidade TEXT NOT NULL,
    entidade_id TEXT,
    detalhes_enc TEXT,
    data_hora TEXT NOT NULL,
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
);
"""

_POSTGRES_SCHEMA = _SQLITE_SCHEMA.replace(
    "INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY"
)

_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_tarefas_projeto ON tarefas(projeto_id);
CREATE INDEX IF NOT EXISTS idx_tarefas_etapa ON tarefas(etapa_atual);
CREATE INDEX IF NOT EXISTS idx_tarefas_prioridade ON tarefas(prioridade);
CREATE INDEX IF NOT EXISTS idx_tarefas_cadastro ON tarefas(data_cadastro);
CREATE INDEX IF NOT EXISTS idx_historico_tarefa ON historico_tarefas(tarefa_id);
CREATE INDEX IF NOT EXISTS idx_tempo_tarefa ON registros_tempo(tarefa_id, etapa);
CREATE INDEX IF NOT EXISTS idx_auditoria_data ON logs_auditoria(data_hora);
"""


def init_database() -> None:
    """Cria tabelas, índices e administrador inicial no PostgreSQL ou SQLite."""
    schema = _POSTGRES_SCHEMA if is_postgres() else _SQLITE_SCHEMA

    with get_connection() as conn:
        conn.executescript(schema)
        conn.executescript(_INDEXES)

        row = conn.execute("SELECT COUNT(*) AS total FROM usuarios").fetchone()
        if row["total"] == 0:
            if not config.INITIAL_ADMIN_PASSWORD:
                raise RuntimeError(
                    "Defina INITIAL_ADMIN_PASSWORD no .env ou st.secrets para criar o administrador inicial."
                )
            conn.execute(
                """
                INSERT INTO usuarios (nome_completo, email, senha_hash, perfil, ativo, criado_em)
                VALUES (?, ?, ?, 'ADMIN', 1, ?)
                """,
                (
                    config.INITIAL_ADMIN_NAME,
                    config.INITIAL_ADMIN_EMAIL,
                    hash_password(config.INITIAL_ADMIN_PASSWORD),
                    _now_iso(),
                ),
            )