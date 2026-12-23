from functools import lru_cache
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError
from cryptography.fernet import Fernet, InvalidToken
import config

_ph = PasswordHasher(
    time_cost=2,
    memory_cost=65536,  # 64 MB
    parallelism=2,
)


class SecurityConfigError(RuntimeError):
    """Lançado quando a chave de criptografia não está configurada corretamente."""


@lru_cache(maxsize=1)
def _get_fernet() -> Fernet:
    key = config.DATA_ENCRYPTION_KEY
    if not key or "SUBSTITUA_POR" in key:
        raise SecurityConfigError(
            "DATA_ENCRYPTION_KEY não configurada no arquivo .env. "
            "Gere uma chave com: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
        )
    try:
        return Fernet(key.encode("utf-8"))
    except Exception as exc:
        raise SecurityConfigError(f"DATA_ENCRYPTION_KEY inválida: {exc}") from exc


def hash_password(plain_password: str) -> str:
    """Gera hash Argon2id seguro com salt único."""
    if not plain_password or len(plain_password) < 8:
        raise ValueError("A senha deve ter pelo menos 8 caracteres.")
    return _ph.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Valida senha em texto puro contra hash Argon2id armazenado."""
    if not plain_password or not password_hash:
        return False
    try:
        return _ph.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _ph.check_needs_rehash(password_hash)


def encrypt_text(value: str | None) -> str | None:
    """Criptografa texto sensível em repouso usando Fernet (AES-CBC + HMAC-SHA256)."""
    if value is None or value == "":
        return value
    token = _get_fernet().encrypt(value.encode("utf-8"))
    return token.decode("utf-8")


def decrypt_text(value: str | None) -> str | None:
    """Descriptografa texto sensível armazenado no banco."""
    if value is None or value == "":
        return value
    try:
        plain = _get_fernet().decrypt(value.encode("utf-8"))
        return plain.decode("utf-8")
    except InvalidToken:
        return "[ERRO: Conteúdo não pôde ser descriptografado — verifique DATA_ENCRYPTION_KEY]"