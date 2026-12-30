"""公開リポジトリの外に出せないデータを、暗号化して持つ。

**このリポジトリは公開されている。** Actions のログも成果物（artifact）も、
GitHub にログインしている人なら誰でも取れる。WhoisXML API（DRS）の規約は、
取得したデータとその派生物を契約者の組織の外に出すことを禁じているので
（社内利用のみ）、DRS の結果をそのまま成果物やキャッシュに置けない。

そこで、置くものはすべてこのモジュールで暗号化する。鍵は GitHub secret の
`MAILAUTH_WHOISXML_API_KEY` から HKDF で導く。**別の secret を増やさない**
（運営者の作業を1つにするため。運営者の判断、2026-12-30）。

- API キーを取り替えると、前に暗号化したものは読めなくなる。そのときは
  DRS を引き直せばよい（クレジットは運営者が十分に持っている）
- 暗号は AES-256-GCM。改ざんされた・別の鍵で作られたファイルは読まずに止める
- 鍵の値はどこにも書かない。例外の文言にも入れない
"""

from __future__ import annotations

import os
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

#: 暗号化したファイルの先頭。**版を変えたら値も変える**（古い形式を黙って読まない）
MAGIC = b"MAOSEAL1"
NONCE_BYTES = 12
#: HKDF の用途ラベル。同じ API キーから、用途の違う鍵を作れるようにしておく
INFO = b"mailauth-observatory/drs-sealed/v1"
SALT = b"mailauth-observatory"

#: 鍵のもとにする環境変数（GitHub secret と同じ名前）
KEY_ENV = "MAILAUTH_WHOISXML_API_KEY"


class SealedError(RuntimeError):
    """読めない。鍵が違うか、ファイルが壊れているか、形式が違う。"""


def derive_key(secret: str) -> bytes:
    if not secret or not secret.strip():
        raise SealedError(f"鍵のもとが空（{KEY_ENV} が設定されていない）")
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=SALT, info=INFO)
    return hkdf.derive(secret.strip().encode("utf-8"))


def key_from_env(env: dict[str, str] | None = None) -> bytes | None:
    """環境変数から鍵を作る。**無ければ None**（呼び出し側が理由を書いて止める）。"""
    value = (env if env is not None else os.environ).get(KEY_ENV, "")
    return derive_key(value) if value.strip() else None


def seal(data: bytes, key: bytes) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return MAGIC + nonce + AESGCM(key).encrypt(nonce, data, MAGIC)


def unseal(blob: bytes, key: bytes) -> bytes:
    if not blob.startswith(MAGIC):
        raise SealedError("暗号化したファイルの形式ではない（先頭が違う）")
    nonce = blob[len(MAGIC) : len(MAGIC) + NONCE_BYTES]
    body = blob[len(MAGIC) + NONCE_BYTES :]
    try:
        return AESGCM(key).decrypt(nonce, body, MAGIC)
    except InvalidTag:
        raise SealedError(
            "復号できない。鍵が違う（API キーを取り替えた）か、ファイルが壊れている"
        ) from None


def write_sealed(path: Path, data: bytes, key: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(seal(data, key))
    tmp.replace(path)


def read_sealed(path: Path, key: bytes) -> bytes:
    return unseal(path.read_bytes(), key)
