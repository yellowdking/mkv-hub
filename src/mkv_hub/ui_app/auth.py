"""Password hashing, session cookie signing, and auth status helpers."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time

from mkv_hub.contracts import AppSettings

SESSION_COOKIE_NAME = "mkv_hub_session"
_PBKDF2_SCHEME = "pbkdf2_sha256"
_PBKDF2_ITERATIONS = 200_000
_DEFAULT_SESSION_TTL_SECONDS = 7 * 24 * 3600


def hash_password(password: str) -> str:
    """Hash a plaintext password using PBKDF2-HMAC-SHA256."""
    if not password:
        raise ValueError("密码不能为空")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"{_PBKDF2_SCHEME}${_PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2-HMAC-SHA256 hash."""
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != _PBKDF2_SCHEME:
        return False
    try:
        iterations = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected_dk = bytes.fromhex(parts[3])
    except ValueError:
        return False
    if iterations <= 0 or not salt or not expected_dk:
        return False
    actual_dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual_dk, expected_dk)


def is_cookie_secure() -> bool:
    """Return True when SESSION_COOKIE_SECURE enables the Secure cookie flag."""
    raw = os.environ.get("SESSION_COOKIE_SECURE", "").strip().lower()
    return raw in ("1", "true", "yes")


class AuthManager:
    """Manages password verification and HMAC-SHA256 session cookies."""

    def __init__(
        self,
        *,
        secret: bytes | None = None,
        session_ttl_seconds: int = _DEFAULT_SESSION_TTL_SECONDS,
    ) -> None:
        self._secret = secret if secret is not None else secrets.token_bytes(32)
        self._ttl_seconds = max(60, int(session_ttl_seconds))

    @staticmethod
    def _env_password(settings: AppSettings) -> str:
        if settings.password_hash or settings.auth_setup_done:
            return ""
        return os.environ.get("APP_PASSWORD", "")

    def is_auth_required(self, settings: AppSettings) -> bool:
        if settings.password_hash:
            return True
        return bool(self._env_password(settings))

    def is_setup_pending(self, settings: AppSettings) -> bool:
        if self.is_auth_required(settings):
            return False
        return not settings.auth_setup_done

    def password_fingerprint(self, settings: AppSettings) -> str:
        if settings.password_hash:
            raw = f"hash:{settings.password_hash}"
        else:
            env_pw = self._env_password(settings)
            if not env_pw:
                return ""
            raw = f"env:{env_pw}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def verify_active_password(self, password: str, settings: AppSettings) -> bool:
        if settings.password_hash:
            return verify_password(password, settings.password_hash)
        env_pw = self._env_password(settings)
        if env_pw:
            return hmac.compare_digest(password.encode("utf-8"), env_pw.encode("utf-8"))
        return False

    def create_session_token(
        self, settings: AppSettings, *, now: int | None = None
    ) -> str:
        ts = int(time.time()) if now is None else int(now)
        exp = ts + self._ttl_seconds
        fp = self.password_fingerprint(settings)
        payload = f"{exp}.{fp}"
        sig = hmac.new(
            self._secret, payload.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return f"{payload}.{sig}"

    def verify_session_token(
        self, token: str | None, settings: AppSettings, *, now: int | None = None
    ) -> bool:
        if not self.is_auth_required(settings):
            return True
        if not token:
            return False
        parts = token.strip().split(".")
        if len(parts) != 3:
            return False
        exp_str, fp, sig = parts
        try:
            exp = int(exp_str)
        except ValueError:
            return False
        current_ts = int(time.time()) if now is None else int(now)
        if current_ts >= exp:
            return False
        expected_fp = self.password_fingerprint(settings)
        if not expected_fp or not hmac.compare_digest(fp, expected_fp):
            return False
        payload = f"{exp}.{fp}"
        expected_sig = hmac.new(
            self._secret, payload.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(sig, expected_sig)

    def get_status(
        self,
        settings: AppSettings,
        token: str | None = None,
        *,
        authenticated: bool | None = None,
    ) -> dict[str, bool]:
        auth_required = self.is_auth_required(settings)
        setup_pending = False if auth_required else (not settings.auth_setup_done)
        if not auth_required:
            is_authed = True
        elif authenticated is not None:
            is_authed = bool(authenticated)
        else:
            is_authed = self.verify_session_token(token, settings)
        return {
            "auth_required": auth_required,
            "authenticated": is_authed,
            "setup_pending": setup_pending,
        }

    def build_set_cookie_header(self, settings: AppSettings) -> str:
        token = self.create_session_token(settings)
        parts = [
            f"{SESSION_COOKIE_NAME}={token}",
            "Path=/",
            "HttpOnly",
            "SameSite=Lax",
            f"Max-Age={self._ttl_seconds}",
        ]
        if is_cookie_secure():
            parts.append("Secure")
        return "; ".join(parts)

    @staticmethod
    def build_clear_cookie_header() -> str:
        parts = [
            f"{SESSION_COOKIE_NAME}=",
            "Path=/",
            "HttpOnly",
            "SameSite=Lax",
            "Max-Age=0",
        ]
        if is_cookie_secure():
            parts.append("Secure")
        return "; ".join(parts)
