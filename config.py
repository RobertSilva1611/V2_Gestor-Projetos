import os
from pathlib import Path
try:
    import streamlit as st
except ImportError:
    st = None
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _get_secret(key: str, default: str = "") -> str:
    """Lê do Streamlit Secrets (quando online) ou do .env / variável de ambiente (local)."""
    try:
        if st is not None and key in st.secrets:
            return st.secrets[key]
    except Exception:
        pass
    return os.getenv(key, default).strip()


APP_NAME = _get_secret("APP_NAME", "FluxoBI — Gestão de Projetos e Tarefas")
ENV = _get_secret("ENV", "development")

# Diretórios obrigatórios
DATA_DIR = BASE_DIR / "data"
STORAGE_DIR = BASE_DIR / "storage"
BACKUP_DIR = BASE_DIR / "backups"

for directory in (DATA_DIR, STORAGE_DIR, BACKUP_DIR):
    directory.mkdir(parents=True, exist_ok=True)

# Banco de dados (se DATABASE_URL estiver preenchida, usa PostgreSQL; senão, SQLite local)
DB_PATH = DATA_DIR / "gestor_projetos.db"
DATABASE_URL = _get_secret("DATABASE_URL", "")

# Segurança e sessão
DATA_ENCRYPTION_KEY = _get_secret("DATA_ENCRYPTION_KEY", "")
SESSION_TIMEOUT_MINUTES = int(_get_secret("SESSION_TIMEOUT_MINUTES", "60"))
BACKUP_RETENTION_COUNT = int(_get_secret("BACKUP_RETENTION_COUNT", "15"))

# Admin inicial (usado apenas no primeiro boot se a tabela usuarios estiver vazia)
INITIAL_ADMIN_NAME = _get_secret("INITIAL_ADMIN_NAME", "Administrador")
INITIAL_ADMIN_EMAIL = _get_secret("INITIAL_ADMIN_EMAIL", "admin@empresa.local").lower()
INITIAL_ADMIN_PASSWORD = _get_secret("INITIAL_ADMIN_PASSWORD", "")

# Notificações por E-mail (SMTP)
EMAIL_ENABLED = _get_secret("EMAIL_ENABLED", "false").lower() == "true"
SMTP_HOST = _get_secret("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(_get_secret("SMTP_PORT", "587"))
SMTP_USE_TLS = _get_secret("SMTP_USE_TLS", "true").lower() == "true"
SMTP_USER = _get_secret("SMTP_USER", "")
SMTP_PASSWORD = _get_secret("SMTP_PASSWORD", "")
EMAIL_FROM_NAME = _get_secret("EMAIL_FROM_NAME", APP_NAME)
APP_URL = _get_secret("APP_URL", "http://localhost:8502")

# Domínios do sistema
PERFIS = ["ADMIN", "GESTOR", "DEV"]
STAGES = ["PROJETO", "DESENVOLVIMENTO", "FINALIZACAO", "CONCLUIDA"]
PRIORIDADES = ["Baixa", "Média", "Alta", "Urgente"]
CATEGORIAS_TAREFA = [
    "Power BI / Dashboard",
    "ETL / Pipeline de Dados",
    "SQL / Banco de Dados",
    "Python / Automação",
    "API / Integração",
    "Frontend / Interface",
    "Bug / Correção",
    "Documentação",
    "Outros",
]