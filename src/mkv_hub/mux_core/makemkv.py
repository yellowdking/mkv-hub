"""MakeMKV default profile, settings.conf management, and beta key refresh."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import urllib.request
from pathlib import Path
from uuid import uuid4

MAKEMKV_BETA_KEY_URL = "https://forum.makemkv.com/forum/viewtopic.php?f=5&t=1053"
BUILTIN_ENCRYPTED_MAKEMKV_KEY = "v1$600000$a88c7d0cd8179d9dd2eaf11ce5d2423c$e4497f0f69b8177d1247a8f84e265ee1$a1b6772afbcfad3389cc446ecc64173cd6f758a1938e743af97e606ec078da1593415fd706f722704555871545fb98945f1dc60c57450e3f8750d5d754daa64d8f9bcf97$13607d6f487058551af775a546f8b0728c8c0828543f98c1c9b88c46b7b63c73"

_DEFAULT_NOCORE_PROFILE_XML = """<?xml version="1.0" encoding="utf-8"?>
<profile>
    <name lang="eng">NoCore</name>
    <mkvSettings
        ignoreForcedSubtitlesFlag="false"
        useISO639Type2T="false"
        setFirstAudioTrackAsDefault="true"
        setFirstSubtitleTrackAsDefault="false"
        setFirstForcedSubtitleTrackAsDefault="false"
        insertFirstChapterIfMissing="false"
    />
    <profileSettings
        app_DefaultSelectionString="-sel:all,+sel:(favlang|nolang|single),-sel:(havemulti|havecore),-sel:mvcvideo,=100:all,-10:favlang"
    />
</profile>
"""

_DEFAULT_SETTINGS_CONF = """# MakeMKV settings
app_DefaultProfileName = "NoCore"
"""

_KEY_LINE_RE = re.compile(r"^\s*app_Key\s*=")
_CODE_BETA_KEY_RE = re.compile(r"<code>\s*(T-[A-Za-z0-9@._\-]{20,120})\s*</code>")
_PLAIN_BETA_KEY_RE = re.compile(r"(?<![A-Za-z0-9])(T-[A-Za-z0-9@._\-]{20,120})(?![A-Za-z0-9])")
_DIRECT_MAKEMKV_KEY_RE = re.compile(r"^[A-Za-z]-[A-Za-z0-9@._\-]{16,128}$")
_BUILTIN_KEY_FINGERPRINT = "b61e3be9bdff5ebb534eed622657c7bf95a4bc023bafc4535c58e0f225f6f4cd"


def _write_text_atomic(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f"{target.name}.{uuid4().hex[:8]}.tmp")
    try:
        tmp_path.write_text(content, encoding="utf-8", newline="\n")
        os.replace(tmp_path, target)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def ensure_makemkv_defaults(config_dir: str | Path) -> tuple[Path, Path]:
    """Write nocore.mmcp.xml and default settings.conf in config_dir if missing."""
    root = Path(config_dir)
    root.mkdir(parents=True, exist_ok=True)

    profile_path = root / "nocore.mmcp.xml"
    if not profile_path.exists():
        _write_text_atomic(profile_path, _DEFAULT_NOCORE_PROFILE_XML)

    settings_path = root / "settings.conf"
    if not settings_path.exists():
        _write_text_atomic(settings_path, _DEFAULT_SETTINGS_CONF)

    return settings_path, profile_path


def set_makemkv_key(key: str, settings_conf: str | Path) -> Path:
    """Update or insert app_Key in MakeMKV settings.conf without touching other settings."""
    cleaned = key.strip()
    if not cleaned:
        raise ValueError("MakeMKV key cannot be empty")

    conf_path = Path(settings_conf)
    lines: list[str] = []
    if conf_path.exists():
        lines = conf_path.read_text(encoding="utf-8", errors="replace").splitlines()

    new_line = f'app_Key = "{cleaned}"'
    replaced = False
    updated_lines: list[str] = []
    for line in lines:
        if _KEY_LINE_RE.match(line):
            if not replaced:
                updated_lines.append(new_line)
                replaced = True
        else:
            updated_lines.append(line)

    if not replaced:
        updated_lines.append(new_line)

    _write_text_atomic(conf_path, "\n".join(updated_lines) + "\n")
    return conf_path


def extract_makemkv_beta_key(html: str) -> str:
    """Extract the MakeMKV beta registration key from forum topic HTML."""
    m = _CODE_BETA_KEY_RE.search(html)
    if m:
        return m.group(1).strip()
    m = _PLAIN_BETA_KEY_RE.search(html)
    if m:
        return m.group(1).strip()
    raise RuntimeError("未能从 MakeMKV 论坛页面解析到 Beta Key")


def refresh_makemkv_beta_key(
    settings_conf: str | Path,
    timeout: float = 10.0,
) -> str:
    """Fetch the current MakeMKV beta key from the official forum and write it to settings.conf."""
    req = urllib.request.Request(
        MAKEMKV_BETA_KEY_URL,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; mkv-hub/0.3.2)",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    html = raw.decode("utf-8", errors="replace")
    key = extract_makemkv_beta_key(html)
    set_makemkv_key(key, settings_conf)
    return key


def _xor_keystream(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    """XOR data with an HMAC-SHA256 counter-mode keystream."""
    if not data:
        return b""
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(data):
        keystream.extend(
            hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        )
        counter += 1
    return bytes(a ^ b for a, b in zip(data, keystream))


def encrypt_passcode_secret(
    plaintext: str,
    passcode: str,
    *,
    salt: bytes | None = None,
    nonce: bytes | None = None,
    rounds: int = 600_000,
) -> str:
    """Encrypt plaintext with a passcode using PBKDF2-HMAC-SHA256 and encrypt-then-MAC."""
    if rounds < 1000:
        raise ValueError("rounds must be at least 1000")
    salt_b = salt if salt is not None else secrets.token_bytes(16)
    nonce_b = nonce if nonce is not None else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", passcode.encode("utf-8"), salt_b, rounds, dklen=64)
    enc_key, mac_key = dk[:32], dk[32:]
    ct = _xor_keystream(enc_key, nonce_b, plaintext.encode("utf-8"))
    tag = hmac.new(
        mac_key,
        rounds.to_bytes(4, "big") + salt_b + nonce_b + ct,
        hashlib.sha256,
    ).digest()
    return f"v1${rounds}${salt_b.hex()}${nonce_b.hex()}${ct.hex()}${tag.hex()}"


def unlock_passcode_secret(passcode: str, token: str) -> str | None:
    """Verify MAC and decrypt a v1 passcode-protected token, returning None on failure."""
    parts = token.strip().split("$")
    if len(parts) != 6 or parts[0] != "v1":
        return None
    try:
        rounds = int(parts[1])
        salt = bytes.fromhex(parts[2])
        nonce = bytes.fromhex(parts[3])
        ct = bytes.fromhex(parts[4])
        expected_tag = bytes.fromhex(parts[5])
        rounds_bytes = rounds.to_bytes(4, "big")
    except (ValueError, OverflowError):
        return None

    if rounds < 1000 or len(salt) != 16 or len(nonce) != 16 or len(expected_tag) != 32:
        return None

    dk = hashlib.pbkdf2_hmac("sha256", passcode.encode("utf-8"), salt, rounds, dklen=64)
    enc_key, mac_key = dk[:32], dk[32:]
    actual_tag = hmac.new(mac_key, rounds_bytes + salt + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(actual_tag, expected_tag):
        return None

    plaintext_bytes = _xor_keystream(enc_key, nonce, ct)
    try:
        return plaintext_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return None


def unlock_builtin_makemkv_key(passcode: str) -> str | None:
    """Unlock the built-in encrypted MakeMKV key using the provided passcode."""
    cleaned = passcode.strip()
    if not cleaned:
        return None
    return unlock_passcode_secret(cleaned, BUILTIN_ENCRYPTED_MAKEMKV_KEY)


def is_builtin_makemkv_key(key: str) -> bool:
    """Return True if key matches the built-in MakeMKV key SHA-256 fingerprint."""
    cleaned = key.strip()
    if not cleaned:
        return False
    digest = hashlib.sha256(b"mkv-hub-builtin-v1:" + cleaned.encode("utf-8")).hexdigest()
    return hmac.compare_digest(digest, _BUILTIN_KEY_FINGERPRINT)


def is_direct_makemkv_key(value: str) -> bool:
    """Return True if value matches the MakeMKV registration key format."""
    return bool(_DIRECT_MAKEMKV_KEY_RE.match(value.strip()))


def validate_direct_makemkv_key(raw_value: str) -> tuple[str, str]:
    """Validate a direct MakeMKV registration key and return (cleaned_key, source)."""
    cleaned = raw_value.strip()
    if not cleaned:
        raise ValueError("请输入注册码")
    if not is_direct_makemkv_key(cleaned):
        raise ValueError("注册码无效")
    return (cleaned, "beta" if cleaned.lower().startswith("t-") else "registered")


def classify_makemkv_key(key: str, *, source: str = "") -> str:
    """Classify a MakeMKV key as 'builtin', 'beta', 'registered', or '' when empty."""
    cleaned = key.strip()
    if not cleaned:
        return ""
    if source in ("builtin", "beta", "registered"):
        return source
    if is_builtin_makemkv_key(cleaned):
        return "builtin"
    if cleaned.lower().startswith("t-"):
        return "beta"
    return "registered"


def mask_makemkv_key(key: str) -> str:
    """Mask a MakeMKV key for display while preserving prefix/suffix on long keys."""
    k = key.strip()
    if not k:
        return ""
    if len(k) > 10:
        return f"{k[:4]}****{k[-4:]}"
    return "****"


def read_makemkv_key(settings_conf: str | Path) -> str:
    """Read app_Key from MakeMKV settings.conf if present, otherwise return ''."""
    conf_path = Path(settings_conf)
    if not conf_path.is_file():
        return ""
    for line in conf_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if _KEY_LINE_RE.match(line):
            _, _, raw_val = line.partition("=")
            cleaned = raw_val.strip()
            if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
                cleaned = cleaned[1:-1]
            return cleaned.strip()
    return ""


def resolve_makemkv_key_input(raw_value: str) -> tuple[str, str]:
    """Resolve user input as either an unlock passcode or a direct MakeMKV key."""
    cleaned = raw_value.strip()
    if not cleaned:
        raise ValueError("请输入密钥或口令")
    if (unlocked := unlock_builtin_makemkv_key(cleaned)):
        return (unlocked, "builtin")
    if is_direct_makemkv_key(cleaned):
        return (cleaned, "beta" if cleaned.lower().startswith("t-") else "registered")
    raise ValueError("口令或密钥无效")
