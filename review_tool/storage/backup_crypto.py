"""备份口令加密（P9.3 / L3）。

依赖 optional extra ``cryptography``。口令不落盘；密文带魔数头便于识别。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

MAGIC = b"DLENC1\n"
_SALT_LEN = 16
_ITERATIONS = 390_000


class CryptoUnavailable(RuntimeError):
    """未安装 cryptography optional extra。"""


def _fernet(passphrase: str, salt: bytes) -> Any:
    try:
        import base64

        from cryptography.fernet import Fernet
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    except ImportError as e:
        raise CryptoUnavailable(
            "备份加密需要 optional extra：uv sync --extra crypto（cryptography）"
        ) from e
    if not passphrase:
        raise ValueError("口令不能为空")
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=_ITERATIONS,
    )
    key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))
    return Fernet(key)


def is_encrypted_file(path: str | os.PathLike[str]) -> bool:
    p = Path(path)
    if not p.is_file() or p.stat().st_size < len(MAGIC) + _SALT_LEN + 16:
        return False
    with p.open("rb") as f:
        return f.read(len(MAGIC)) == MAGIC


def encrypt_file(
    src: str | os.PathLike[str],
    dst: str | os.PathLike[str],
    passphrase: str,
) -> str:
    """明文文件 → 密文；返回 dst 路径。"""
    salt = os.urandom(_SALT_LEN)
    f = _fernet(passphrase, salt)
    data = Path(src).read_bytes()
    token = f.encrypt(data)
    out = Path(dst)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(MAGIC + salt + token)
    return str(out)


def decrypt_file(
    src: str | os.PathLike[str],
    dst: str | os.PathLike[str],
    passphrase: str,
) -> str:
    """密文 → 明文；口令错误抛 ValueError。"""
    raw = Path(src).read_bytes()
    if not raw.startswith(MAGIC):
        raise ValueError("不是 DailyLumen 加密备份（缺魔数头）")
    salt = raw[len(MAGIC) : len(MAGIC) + _SALT_LEN]
    token = raw[len(MAGIC) + _SALT_LEN :]
    f = _fernet(passphrase, salt)
    try:
        from cryptography.fernet import InvalidToken
    except ImportError as e:
        raise CryptoUnavailable(
            "备份解密需要 optional extra：uv sync --extra crypto（cryptography）"
        ) from e
    try:
        plain = f.decrypt(token)
    except InvalidToken as e:
        raise ValueError("口令错误或密文损坏") from e
    out = Path(dst)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(plain)
    return str(out)
