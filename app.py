"""NorthStar Procurement Consultants - FastAPI backend with three-portal auth.

Customers and employees register and sign in with a unique username or
registered email address, plus password (minimum 8 characters). Administrators
use a separate portal and are provisioned from the server environment. Sessions
are signed, HttpOnly cookies.

Run locally:
    uvicorn app:app --host 0.0.0.0 --port 8000 --env-file
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from ipaddress import ip_address
from pathlib import Path
from threading import Lock
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode, urlsplit
from urllib.request import Request as UrlRequest, urlopen

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
import bcrypt
from fastapi import (
    BackgroundTasks,
    Body,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from pydantic import BaseModel, EmailStr, Field, field_validator

from ai_engine import MemorySafetyError, OrchestrationError, build_orchestrator
from business_os import BusinessStore, automation_enabled, kill_switch_active
from voice import VoiceAssistant

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
# Source checkouts serve public/; generated flat deployments serve BASE_DIR.
PUBLIC_DIR = (
    BASE_DIR / "public"
    if (BASE_DIR / "public" / "index.html").is_file()
    else BASE_DIR
)
DATA_DIR = Path(os.environ.get("DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = DATA_DIR / "northstar.db"
SESSION_COOKIE = "ns_session"
SESSION_MAX_AGE = 7 * 24 * 60 * 60  # 7 days
# Administrator sessions are intentionally short: a stolen admin cookie stops
# working after half a day, and every sign-in must be repeated daily.
ADMIN_SESSION_MAX_AGE = 12 * 60 * 60
SITE_VERSION = "1.1.0"

MAX_MESSAGE = 4000

# Enquiry reference codes are short, human-readable and unambiguous when read
# aloud or typed from a screenshot: no 0/O or 1/I/L look-alikes.
ENQUIRY_CODE_PREFIX = "NS-"
ENQUIRY_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"

# Static files the public site may expose. Everything else (Python source,
# the SQLite database, dotfiles, deploy configs) is blocked in middleware.
SAFE_STATIC_EXTENSIONS = {
    ".html", ".css", ".js", ".mjs", ".map",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".bmp",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".webmanifest", ".xml", ".txt",
}
PRIVATE_PATH_PREFIXES = (
    "/data", "/src", "/tests", "/__pycache__",
    "/.venv", "/.git", "/deploy-flat",
)
EXTENSIONLESS_PRIVATE = {
    "/procfile", "/license", "/licence", "/dockerfile", "/makefile",
}


def is_private_path(raw_path: str) -> bool:
    """True when a request path must never be served as a static file."""
    path = unquote(raw_path).replace("\\", "/").lower()
    if "\x00" in path:
        return True
    segments = [segment for segment in path.split("/") if segment]
    # Dotfiles / dot directories: .env, .gitignore, .git/config, ...
    if any(segment.startswith(".") for segment in segments):
        return True
    stripped = path.rstrip("/") or "/"
    if stripped in EXTENSIONLESS_PRIVATE:
        return True
    if any(
        stripped == prefix or stripped.startswith(prefix + "/")
        for prefix in PRIVATE_PATH_PREFIXES
    ):
        return True
    last = segments[-1] if segments else ""
    if "." in last:
        extension = "." + last.rsplit(".", 1)[1]
        if extension not in SAFE_STATIC_EXTENSIONS:
            return True
    return False

ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "").strip()
ADMIN_INVITE_CODE = os.environ.get("ADMIN_INVITE_CODE", "").strip()
ADMIN_INVITE_CODE_FROM_ENV = bool(ADMIN_INVITE_CODE)
IS_PRODUCTION = os.environ.get("ENV", "").lower() == "production" or bool(
    os.environ.get("RENDER")
)
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")
# When the operator supplies ADMIN_PASSWORD explicitly, keep the provisioned
# administrator account in step with it on every start. Without an explicit
# value a development password is generated and only used to seed the account.
ADMIN_PASSWORD_FROM_ENV = bool(ADMIN_PASSWORD)


def _load_or_create_session_secret() -> str:
    """Prefer the SESSION_SECRET env var; otherwise keep a private random
    secret in the data directory so sessions survive restarts. The data
    directory is never served publicly (see is_private_path)."""
    env_secret = os.environ.get("SESSION_SECRET")
    if env_secret:
        return env_secret
    secret_path = DATA_DIR / ".session_secret"
    try:
        if secret_path.exists():
            existing = secret_path.read_text(encoding="utf-8").strip()
            if existing:
                return existing
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_urlsafe(48)
        secret_path.write_text(generated, encoding="utf-8")
        return generated
    except OSError:
        return secrets.token_urlsafe(48)


SESSION_SECRET = _load_or_create_session_secret()
IP_SALT = os.environ.get("IP_SALT") or secrets.token_hex(16)

if not ADMIN_PASSWORD:
    ADMIN_PASSWORD = (
        secrets.token_urlsafe(12)
        if IS_PRODUCTION
        else "northstar-dev"
    )
    if IS_PRODUCTION:
        print(
            "[northstar] No ADMIN_PASSWORD set. A temporary value was "
            "generated but not printed; set ADMIN_PASSWORD for recoverable "
            "administrator access."
        )
    else:
        print("[northstar] Development admin ready; ADMIN_PASSWORD was not set.")

EMPLOYEE_INVITE_CODE = os.environ.get("EMPLOYEE_INVITE_CODE", "").strip()
serializer = URLSafeTimedSerializer(SESSION_SECRET, salt="northstar-session")


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


OTP_ENABLED = os.environ.get("OTP_ENABLED", "").lower() in {
    "1", "true", "yes", "on",
}
OTP_TTL_SECONDS = _env_int("OTP_TTL_SECONDS", 600, 120, 1800)
OTP_MAX_ATTEMPTS = _env_int("OTP_MAX_ATTEMPTS", 5, 3, 10)
OTP_RESEND_SECONDS = _env_int("OTP_RESEND_SECONDS", 60, 30, 300)

SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
SMTP_PORT = _env_int("SMTP_PORT", 587, 1, 65535)
SMTP_USER = os.environ.get("SMTP_USER", "").strip()
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("SMTP_FROM", "").strip() or SMTP_USER
SMTP_SECURITY = os.environ.get("SMTP_SECURITY", "").strip().lower()

# HTTPS email delivery. Render blocks outbound SMTP ports, so the recommended
# production path is an API-based sender such as Resend.
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "").strip()
EMAIL_FROM = (
    os.environ.get("EMAIL_FROM", "").strip()
    or os.environ.get("SMTP_FROM", "").strip()
    or "NorthStar Website <onboarding@resend.dev>"
)

# Where new consultation requests are emailed. This is the address shown on
# the website, and can be overridden without a code change.
NOTIFY_EMAIL = (
    os.environ.get("NOTIFY_EMAIL", "").strip()
    or "northstarconsultantske@gmail.com"
)

TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
TWILIO_FROM_NUMBER = os.environ.get("TWILIO_FROM_NUMBER", "").strip()

AFRICASTALKING_USERNAME = os.environ.get(
    "AFRICASTALKING_USERNAME", ""
).strip()
AFRICASTALKING_API_KEY = os.environ.get("AFRICASTALKING_API_KEY", "").strip()
AFRICASTALKING_FROM = os.environ.get("AFRICASTALKING_FROM", "").strip()


def email_configured() -> bool:
    return bool(RESEND_API_KEY or (SMTP_HOST and SMTP_FROM))


def sms_configured() -> bool:
    twilio = bool(
        TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_FROM_NUMBER
    )
    africas_talking = bool(
        AFRICASTALKING_USERNAME and AFRICASTALKING_API_KEY
    )
    return twilio or africas_talking


OTP_ACTIVE = OTP_ENABLED and (email_configured() or sms_configured())
if OTP_ENABLED and not OTP_ACTIVE:
    print(
        "[northstar] OTP_ENABLED is set but no email/SMS provider is "
        "configured. Login codes are disabled."
    )


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

class ClosingConnection(sqlite3.Connection):
    """sqlite3's transactional context manager plus reliable close-on-exit."""

    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        DB_PATH, timeout=10, factory=ClosingConnection
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _users_table_sql(name: str = "users") -> str:
    return f"""
    CREATE TABLE IF NOT EXISTS {name} (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        username        TEXT,
        email           TEXT UNIQUE,
        phone           TEXT UNIQUE,
        country_code    TEXT,
        password_hash   TEXT NOT NULL,
        role            TEXT NOT NULL
                        CHECK (role IN ('customer', 'employee', 'admin')),
        is_active       INTEGER NOT NULL DEFAULT 1,
        created_at      TEXT NOT NULL,
        last_login      TEXT,
        session_version INTEGER NOT NULL DEFAULT 1
    );
    """


def generate_enquiry_code(length: int = 6) -> str:
    """Return a new random enquiry reference such as NS-7K4Q2M."""
    body = "".join(
        secrets.choice(ENQUIRY_CODE_ALPHABET) for _ in range(length)
    )
    return f"{ENQUIRY_CODE_PREFIX}{body}"


def _unique_enquiry_code(conn: sqlite3.Connection) -> str:
    """Generate a code that is not already used by another enquiry."""
    while True:
        code = generate_enquiry_code()
        exists = conn.execute(
            "SELECT 1 FROM enquiries WHERE code = ?", (code,)
        ).fetchone()
        if not exists:
            return code


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            _users_table_sql()
            + """
            CREATE TABLE IF NOT EXISTS portal_codes (
                role          TEXT PRIMARY KEY
                              CHECK (role IN ('employee', 'admin')),
                code          TEXT NOT NULL,
                updated_at    TEXT NOT NULL,
                updated_by    TEXT
            );

            CREATE TABLE IF NOT EXISTS password_reset_tokens (
                token_hash    TEXT PRIMARY KEY,
                user_id       INTEGER NOT NULL,
                created_at    TEXT NOT NULL,
                expires_at    TEXT NOT NULL,
                used_at       TEXT,
                FOREIGN KEY (user_id) REFERENCES users(id)
            );

            CREATE TABLE IF NOT EXISTS enquiries (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id       INTEGER,
                name          TEXT NOT NULL,
                email         TEXT NOT NULL,
                organisation  TEXT,
                service       TEXT,
                message       TEXT NOT NULL,
                status        TEXT NOT NULL DEFAULT 'new'
                              CHECK (status IN ('new', 'contacted', 'closed')),
                ip_hash       TEXT,
                created_at    TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
            );

            CREATE TABLE IF NOT EXISTS otp_challenges (
                id            TEXT PRIMARY KEY,
                user_id       INTEGER NOT NULL,
                role          TEXT NOT NULL,
                code_hash     TEXT NOT NULL,
                channel       TEXT NOT NULL
                              CHECK (channel IN ('email', 'sms')),
                destination   TEXT NOT NULL,
                attempts      INTEGER NOT NULL DEFAULT 0,
                consumed      INTEGER NOT NULL DEFAULT 0,
                created_at    TEXT NOT NULL,
                expires_at    TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
            );

            CREATE TABLE IF NOT EXISTS activity_log (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at    TEXT NOT NULL,
                user_id       INTEGER,
                actor         TEXT,
                role          TEXT,
                portal        TEXT,
                event_type    TEXT NOT NULL,
                summary       TEXT NOT NULL,
                entity_type   TEXT,
                entity_id     INTEGER,
                FOREIGN KEY (user_id) REFERENCES users(id)
            );
            """
        )
        # Reference codes were added after launch. Add the column, backfill any
        # enquiries that predate it, then make the column unique. Each client
        # can quote this code when contacting us about an enquiry.
        enquiry_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(enquiries)")
        }
        if "code" not in enquiry_columns:
            conn.execute("ALTER TABLE enquiries ADD COLUMN code TEXT")
        missing_codes = conn.execute(
            "SELECT id FROM enquiries WHERE code IS NULL OR code = ''"
        ).fetchall()
        for row in missing_codes:
            conn.execute(
                "UPDATE enquiries SET code = ? WHERE id = ?",
                (_unique_enquiry_code(conn), row["id"]),
            )

        # Existing databases predate usernames. Add the column in place and
        # enforce uniqueness with an index so two accounts can never share a
        # username (case-insensitively). Null usernames remain allowed for
        # legacy accounts that still sign in with email or phone.
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(users)")
        }
        if "username" not in columns:
            conn.execute("ALTER TABLE users ADD COLUMN username TEXT")
        if "session_version" not in columns:
            conn.execute(
                "ALTER TABLE users ADD COLUMN session_version "
                "INTEGER NOT NULL DEFAULT 1"
            )
            columns.add("session_version")

        # Databases created before the administrator portal existed carry a
        # CHECK constraint that only allows customer/employee. Rebuild the
        # table in place so the new role can be stored, preserving every row.
        schema_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'"
        ).fetchone()
        schema_sql = (schema_row["sql"] or "") if schema_row else ""
        if "'admin'" not in schema_sql:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("DROP TABLE IF EXISTS users_new")
            conn.executescript(
                _users_table_sql("users_new")
                + """
                INSERT INTO users_new
                    (id, username, email, phone, country_code, password_hash,
                     role, is_active, created_at, last_login, session_version)
                SELECT id, username, email, phone, country_code, password_hash,
                       role, is_active, created_at, last_login, session_version
                FROM users;

                DROP TABLE users;
                ALTER TABLE users_new RENAME TO users;
                """
            )
            print(
                "[northstar] Upgraded the users table to support "
                "administrator accounts."
            )

        conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_users_email    ON users(email);
            CREATE INDEX IF NOT EXISTS idx_users_phone    ON users(phone);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username
                ON users(username COLLATE NOCASE)
                WHERE username IS NOT NULL;
            CREATE INDEX IF NOT EXISTS idx_enquiries_user ON enquiries(user_id);
            CREATE INDEX IF NOT EXISTS idx_enquiries_created
                ON enquiries (created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_enquiries_status
                ON enquiries (status);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_enquiries_code
                ON enquiries (code)
                WHERE code IS NOT NULL;
            CREATE UNIQUE INDEX IF NOT EXISTS idx_portal_codes_value
                ON portal_codes (code COLLATE NOCASE);
            CREATE INDEX IF NOT EXISTS idx_otp_expires
                ON otp_challenges (expires_at);
            CREATE INDEX IF NOT EXISTS idx_password_reset_user
                ON password_reset_tokens (user_id);
            CREATE INDEX IF NOT EXISTS idx_password_reset_expires
                ON password_reset_tokens (expires_at);
            CREATE INDEX IF NOT EXISTS idx_activity_created
                ON activity_log(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_activity_user
                ON activity_log(user_id);
            CREATE INDEX IF NOT EXISTS idx_activity_portal
                ON activity_log(portal);
            """
        )


def hash_ip(ip: str) -> str:
    return hashlib.sha256((IP_SALT + ip).encode("utf-8")).hexdigest()[:16]


USERNAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9._-]{1,28}[a-z0-9])?$")
RESERVED_USERNAMES = {
    "admin",
    "administrator",
    "employee",
    "customer",
    "northstar",
    "root",
    "support",
}


def normalise_username(value: str) -> str:
    """Validate and canonicalise a username.

    Usernames are stored in lowercase so uniqueness and sign-in are
    case-insensitive. They must contain at least one letter so an all-digit
    username can never be confused with a legacy phone-number login.
    """
    username = (value or "").strip().lower()
    if (
        not (3 <= len(username) <= 30)
        or not USERNAME_RE.fullmatch(username)
        or not re.search(r"[a-z]", username)
    ):
        raise ValueError(
            "Username must be 3-30 characters using letters, numbers, "
            "dots, underscores or hyphens, and include at least one letter."
        )
    if username in RESERVED_USERNAMES:
        raise ValueError("That username is reserved. Choose another one.")
    return username


def username_base(email: str | None, phone: str | None) -> str:
    """Build a readable fallback username for older API clients."""
    if email:
        local = email.split("@", 1)[0].lower()
        base = re.sub(r"[^a-z0-9._-]+", "", local).strip("._-")
    else:
        digits = re.sub(r"\D", "", phone or "")
        base = ("user" + digits[-6:]) if digits else "user"
    if not re.search(r"[a-z]", base):
        base = "user" + base
    if len(base) < 3:
        base = "user" + base
    return (base[:30].strip("._-") or "user")


def unique_username(conn: sqlite3.Connection, base: str) -> str:
    """Return the first available username derived from *base*."""
    base = (base[:30].strip("._-") or "user")
    if len(base) < 3:
        base = "user" + base
    candidate = base
    for _ in range(50):
        row = conn.execute(
            "SELECT 1 FROM users WHERE username = ?", (candidate,)
        ).fetchone()
        if not row:
            return candidate
        suffix = "-" + secrets.token_hex(2)
        candidate = base[: 30 - len(suffix)].rstrip("._-") + suffix
    raise HTTPException(
        status_code=409,
        detail="Could not allocate a username. Please choose one manually.",
    )


def username_suggestions(
    conn: sqlite3.Connection, base: str | None, limit: int = 3
) -> list[str]:
    """Return a few available usernames close to *base*.

    Used when a registration request collides with an existing username so
    the form can offer a one-click alternative instead of a dead end.
    """
    base = (base or "user").strip().lower().strip("._-")
    base = re.sub(r"[^a-z0-9._-]+", "", base) or "user"
    if len(base) < 3:
        base = "user" + base
    suggestions: list[str] = []
    for suffix in ("1", "2", "3", "4", "5"):
        candidate = base[: 30 - len(suffix)].rstrip("._-") + suffix
        if candidate in suggestions or candidate == base:
            continue
        row = conn.execute(
            "SELECT 1 FROM users WHERE username = ?", (candidate,)
        ).fetchone()
        if row:
            continue
        suggestions.append(candidate)
        if len(suggestions) >= limit:
            break
    return suggestions


def _password_digest(password: str) -> bytes:
    """SHA-256 then base64 so bcrypt always gets a fixed 44-byte input.

    bcrypt only considers the first 72 bytes and recent releases reject
    longer inputs, so hashing first keeps any password length safe.
    """
    return base64.b64encode(hashlib.sha256(password.encode("utf-8")).digest())


def hash_password(password: str) -> str:
    return "$sha256$" + bcrypt.hashpw(
        _password_digest(password), bcrypt.gensalt(rounds=12)
    ).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        if hashed.startswith("$sha256$"):
            return bcrypt.checkpw(
                _password_digest(plain),
                hashed[len("$sha256$") :].encode("utf-8"),
            )
        # Legacy passlib hashes stored the raw password.
        return bcrypt.checkpw(
            plain.encode("utf-8")[:72], hashed.encode("utf-8")
        )
    except (ValueError, TypeError):
        return False


# A real hash checked when the account does not exist, so a missing account and
# a wrong password take the same time to answer. Without it the response speed
# would tell an attacker which usernames are registered.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(24))


def seed_admin_account() -> None:
    """Create or refresh the operator-provisioned administrator account.

    Administrators are not self-service: the account exists because the
    server environment supplies ADMIN_USER and ADMIN_PASSWORD. When an
    explicit ADMIN_PASSWORD is configured the password is kept in step with
    it, so the admin portal remains recoverable after a database reset.
    """
    desired = (ADMIN_USER or "admin").strip().lower()
    if not (
        3 <= len(desired) <= 30
        and USERNAME_RE.fullmatch(desired)
        and re.search(r"[a-z]", desired)
    ):
        desired = "admin"

    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? COLLATE NOCASE", (desired,)
        ).fetchone()
        if row and row["role"] != "admin":
            # Never take over an existing customer or employee account.
            base = desired
            counter = 1
            while True:
                candidate = (base + str(counter))[:30]
                taken = conn.execute(
                    "SELECT id FROM users WHERE username = ? COLLATE NOCASE",
                    (candidate,),
                ).fetchone()
                if not taken:
                    desired = candidate
                    row = None
                    break
                counter += 1

        if row:
            if ADMIN_PASSWORD_FROM_ENV and not verify_password(
                ADMIN_PASSWORD, row["password_hash"]
            ):
                conn.execute(
                    "UPDATE users SET password_hash = ?, is_active = 1, "
                    "session_version = session_version + 1 WHERE id = ?",
                    (hash_password(ADMIN_PASSWORD), row["id"]),
                )
                print(
                    "[northstar] Administrator password synchronised from "
                    "ADMIN_PASSWORD."
                )
            return

        if conn.execute(
            "SELECT 1 FROM users WHERE role = 'admin'"
        ).fetchone():
            # An administrator-created replacement already protects access;
            # do not resurrect a deleted environment-seeded account.
            return

        email = ADMIN_EMAIL or f"{desired}@northstar.local"
        if conn.execute(
            "SELECT id FROM users WHERE email = ? COLLATE NOCASE", (email,)
        ).fetchone():
            email = f"{desired}.{secrets.token_hex(3)}@northstar.local"
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        cursor = conn.execute(
            """
            INSERT INTO users
                (username, email, phone, country_code, password_hash,
                 role, is_active, created_at)
            VALUES (?, ?, NULL, NULL, ?, 'admin', 1, ?)
            """,
            (desired, email, hash_password(ADMIN_PASSWORD), created_at),
        )
        admin_id = cursor.lastrowid
        conn.execute(
            """
            INSERT INTO activity_log
                (created_at, user_id, actor, role, portal, event_type,
                 summary, entity_type, entity_id)
            VALUES (?, ?, ?, 'admin', 'admin', 'registration', ?, 'user', ?)
            """,
            (
                created_at,
                admin_id,
                desired,
                f"{desired} provisioned as administrator",
                admin_id,
            ),
        )
        print(f"[northstar] Administrator account ready: {desired}")


# ---------------------------------------------------------------------------
# Session helpers
# ---------------------------------------------------------------------------


def make_session_token(
    user_id: int, role: str, session_version: int = 1
) -> str:
    return serializer.dumps(
        {"uid": user_id, "role": role, "sv": session_version}
    )


def parse_session_token(token: str | None) -> tuple[dict, float] | None:
    if not token:
        return None
    try:
        data, issued = serializer.loads(
            token, max_age=SESSION_MAX_AGE, return_timestamp=True
        )
    except (SignatureExpired, BadSignature):
        return None
    if not isinstance(data, dict) or "uid" not in data or "role" not in data:
        return None
    return data, issued.timestamp()


def get_current_user(
    request: Request,
) -> dict | None:
    token = request.cookies.get(SESSION_COOKIE)
    parsed = parse_session_token(token) if token else None
    if not parsed:
        return None
    data, issued_at = parsed
    with connect() as conn:
        row = conn.execute(
            "SELECT id, username, email, phone, country_code, role, is_active, "
            "session_version FROM users WHERE id = ?",
            (data["uid"],),
        ).fetchone()
    if not row or not row["is_active"]:
        return None
    if row["role"] == "admin" and (time.time() - issued_at) > ADMIN_SESSION_MAX_AGE:
        return None
    session_version = int(row["session_version"] or 1)
    if data.get("sv") is None:
        return None
    try:
        if int(data["sv"]) != session_version:
            return None
    except (TypeError, ValueError):
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "email": row["email"],
        "phone": row["phone"],
        "country_code": row["country_code"],
        "role": row["role"],
    }


def require_user(request: Request) -> dict:
    user = get_current_user(request)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in required.",
            headers={"WWW-Authenticate": 'Bearer realm="NorthStar"'},
        )
    return user


def require_role(allowed: tuple[str, ...]):
    def dependency(request: Request) -> dict:
        user = require_user(request)
        if user["role"] not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions.",
            )
        return user
    return dependency


def require_admin(
    credentials: HTTPBasicCredentials | None = None,
) -> str:
    # credentials param kept optional for compatibility with existing callers
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": 'Basic realm="NorthStar Admin"'},
        )
    user_ok = secrets.compare_digest(credentials.username, ADMIN_USER)
    pass_ok = secrets.compare_digest(credentials.password, ADMIN_PASSWORD)
    if not (user_ok and pass_ok):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials.",
            headers={"WWW-Authenticate": 'Basic realm="NorthStar Admin"'},
        )
    return credentials.username


def same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        # Non-browser API clients need not send Origin. Browser cross-site
        # requests still carry Origin, which is checked strictly when present;
        # session cookies are SameSite=Lax and mutating routes require JSON.
        return True
    try:
        parsed = urlsplit(origin.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return False
    host = request.headers.get("host", "").rstrip("/").lower()
    if parsed.netloc.rstrip("/").lower() != host:
        return False
    forwarded_proto = request.headers.get("x-forwarded-proto", "")
    request_scheme = (
        forwarded_proto.split(",")[0].strip().lower()
        or request.url.scheme.lower()
    )
    return parsed.scheme.lower() == request_scheme


def get_client_ip(request: Request) -> str:
    """Best-effort real client IP behind Render's reverse proxy.

    Render appends the connecting address to X-Forwarded-For. Use the last
    entry (the address added by the proxy) so a spoofed prefix cannot evade
    rate limiting, and fall back to the socket address locally.
    """
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        candidate = forwarded.split(",")[-1].strip()
        try:
            ip_address(candidate)
            return candidate
        except ValueError:
            pass
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class RegisterIn(BaseModel):
    username: str | None = Field(default=None, max_length=30)
    email: EmailStr | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=32)
    country_code: str | None = Field(default=None, max_length=10)
    password: str = Field(min_length=8, max_length=128)
    role: Literal["customer", "employee"] = "customer"
    employee_code: str | None = Field(default=None, max_length=64)
    terms: bool
    remember: bool = False

    @field_validator("terms")
    @classmethod
    def must_accept_terms(cls, value: bool) -> bool:
        if not value:
            raise ValueError("You must accept the terms to register.")
        return value

    @field_validator("username", mode="before")
    @classmethod
    def clean_username(cls, value):
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return None
        return normalise_username(text)

    @field_validator("email", mode="before")
    @classmethod
    def clean_email(cls, value):
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @field_validator("phone", mode="before")
    @classmethod
    def clean_phone(cls, value):
        if value is None:
            return None
        digits = re.sub(r"[^\d+]", "", str(value))
        return digits or None

    @field_validator("email")
    @classmethod
    def normalise_email(cls, value):
        if value is None:
            return None
        return value.strip().lower()

    @field_validator("country_code")
    @classmethod
    def normalise_country_code(cls, value):
        if value is None:
            return None
        cc = value.strip()
        if not cc.startswith("+"):
            cc = "+" + cc
        return cc

    @field_validator("role")
    @classmethod
    def valid_role(cls, value):
        if value not in ("customer", "employee"):
            raise ValueError("role must be 'customer' or 'employee'")
        return value


class LoginIn(BaseModel):
    identifier: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=128)
    invitation_code: str | None = Field(default=None, max_length=64)
    remember: bool = False

    @field_validator("identifier")
    @classmethod
    def clean_identifier(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Enter your username or email address.")
        return value


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class PasswordResetRequestIn(BaseModel):
    email: EmailStr

    @field_validator("email", mode="before")
    @classmethod
    def clean_reset_email(cls, value):
        if value is None:
            return value
        return str(value).strip()


class PasswordResetConfirmIn(BaseModel):
    token: str = Field(min_length=16, max_length=256)
    new_password: str = Field(min_length=8, max_length=128)


class InvitationCodesUpdate(BaseModel):
    employee_code: str | None = Field(default=None, max_length=64)
    admin_code: str | None = Field(default=None, max_length=64)


class MemoryIn(BaseModel):
    content: str = Field(min_length=1, max_length=4_000)
    source_type: str = Field(min_length=1, max_length=80)
    source_reference: str = Field(min_length=1, max_length=500)
    memory_type: Literal[
        "fact", "preference", "evidence", "summary", "event", "correction"
    ] = "fact"
    source_excerpt: str = Field(default="", max_length=4_000)
    evidence: str = Field(default="", max_length=4_000)
    subject_id: str = Field(default="", max_length=200)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    verification_status: Literal[
        "unverified", "observed", "verified", "inferred", "contradicted",
        "superseded",
    ] = "unverified"
    tags: list[str] = Field(default_factory=list, max_length=30)
    retention_days: int | None = Field(default=None, ge=1, le=3650)


class MemoryCorrectionIn(BaseModel):
    corrected_content: str = Field(min_length=1, max_length=4_000)
    source_reference: str = Field(min_length=1, max_length=500)
    evidence: str = Field(default="", max_length=4_000)
    verification_status: Literal[
        "unverified", "observed", "verified", "inferred", "contradicted",
    ] = "verified"


class AgentRestrictionIn(BaseModel):
    allowed_memory_scopes: list[str] | None = Field(default=None, max_length=30)
    allowed_tools: list[str] | None = Field(default=None, max_length=30)
    allowed_outputs: list[str] | None = Field(default=None, max_length=30)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1500)

    @field_validator("message", mode="before")
    @classmethod
    def clean_message(cls, value):
        if value is None:
            return ""
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(value))
        return re.sub(r"[ \t]+", " ", text).strip()


class ChatHandoffIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    message: str = Field(min_length=10, max_length=2500)
    consent: bool
    transcript: str | None = Field(default=None, max_length=4000)

    @field_validator("name", "message", "transcript", mode="before")
    @classmethod
    def clean_chat_text(cls, value):
        if value is None:
            return None
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(value))
        return re.sub(r"[ \t]+", " ", text).strip()

    @field_validator("consent")
    @classmethod
    def must_consent(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Consent is required to contact an agent.")
        return value


class StatusUpdate(BaseModel):
    status: Literal["new", "contacted", "closed"]


class AdminUserUpdate(BaseModel):
    role: Literal["customer", "employee", "admin"] | None = None
    is_active: bool | None = None


class AdminCreateIn(BaseModel):
    """A new employee or administrator created by a signed-in administrator."""

    username: str = Field(min_length=1, max_length=30)
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=8, max_length=128)
    role: Literal["employee", "admin"] = "admin"

    @field_validator("username", mode="before")
    @classmethod
    def clean_username(cls, value):
        return normalise_username(str(value).strip())

    @field_validator("email", mode="before")
    @classmethod
    def clean_email(cls, value):
        return str(value).strip().lower()


class AdminRegisterIn(BaseModel):
    """Self-registration for administrators, gated by the invitation code."""

    username: str = Field(min_length=1, max_length=30)
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=8, max_length=128)
    invitation_code: str = Field(min_length=1, max_length=64)
    terms: bool

    @field_validator("terms")
    @classmethod
    def must_accept_terms(cls, value: bool) -> bool:
        if not value:
            raise ValueError("You must accept the terms to register.")
        return value

    @field_validator("username", mode="before")
    @classmethod
    def clean_username(cls, value):
        return normalise_username(str(value).strip())

    @field_validator("email", mode="before")
    @classmethod
    def clean_email(cls, value):
        return str(value).strip().lower()

    @field_validator("invitation_code", mode="before")
    @classmethod
    def clean_code(cls, value):
        return str(value).strip()


class EnquiryIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    organisation: str | None = Field(default=None, max_length=160)
    service: str | None = Field(default=None, max_length=120)
    message: str = Field(min_length=10, max_length=MAX_MESSAGE)
    consent: bool
    website: str | None = Field(default=None, max_length=200)  # honeypot

    @field_validator("name", "organisation", "service", "message", mode="before")
    @classmethod
    def clean_text(cls, value: object) -> object:
        if value is None:
            return None
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(value))
        return re.sub(r"[ \t]+", " ", text).strip()

    @field_validator("consent")
    @classmethod
    def must_consent(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Consent is required to submit an enquiry.")
        return value


class OtpVerifyIn(BaseModel):
    challenge: str = Field(min_length=16, max_length=128)
    code: str = Field(min_length=6, max_length=6)
    remember: bool = False

    @field_validator("code")
    @classmethod
    def digits_only(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"\d{6}", value):
            raise ValueError("Enter the 6-digit verification code.")
        return value


class OtpResendIn(BaseModel):
    challenge: str = Field(min_length=16, max_length=128)


EnquiryIn.model_rebuild()


# ---------------------------------------------------------------------------
# Rate limiter
# ---------------------------------------------------------------------------


class RateLimiter:
    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window = window_seconds
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        self.lock = Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self.lock:
            # Bound memory: drop idle keys if the map grows large.
            if len(self.hits) > 10_000:
                stale = [
                    stored
                    for stored, bucket in self.hits.items()
                    if not bucket or now - bucket[-1] > self.window
                ]
                for stored in stale:
                    del self.hits[stored]
            bucket = self.hits[key]
            while bucket and now - bucket[0] > self.window:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return False
            bucket.append(now)
            return True


enquiry_limiter = RateLimiter(limit=5, window_seconds=600)
chat_limiter = RateLimiter(limit=30, window_seconds=300)
auth_limiter = RateLimiter(limit=10, window_seconds=300)
otp_limiter = RateLimiter(limit=20, window_seconds=600)
# Repeat submissions from the same address or email are the common spam
# pattern; these caps leave normal use untouched.
enquiry_email_limiter = RateLimiter(limit=3, window_seconds=3600)
reset_email_limiter = RateLimiter(limit=3, window_seconds=3600)


class FailureTracker:
    """Counts failed sign-ins per account identifier.

    The per-address limiter above can be weakened when the app sits behind a
    proxy that rewrites the client address. This tracker keys on the account
    being attacked instead, so password guessing is stopped even when the
    source address varies between attempts.
    """

    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window = window_seconds
        self.failures: dict[str, deque[float]] = defaultdict(deque)
        self.lock = Lock()

    def _prune(self, now: float) -> None:
        if len(self.failures) <= 10_000:
            return
        stale = [
            stored
            for stored, bucket in self.failures.items()
            if not bucket or now - bucket[-1] > self.window
        ]
        for stored in stale:
            del self.failures[stored]

    def blocked(self, key: str) -> bool:
        now = time.monotonic()
        with self.lock:
            bucket = self.failures.get(key)
            if not bucket:
                return False
            while bucket and now - bucket[0] > self.window:
                bucket.popleft()
            if not bucket:
                self.failures.pop(key, None)
                return False
            return len(bucket) >= self.limit

    def record(self, key: str) -> None:
        now = time.monotonic()
        with self.lock:
            self._prune(now)
            self.failures.setdefault(key, deque()).append(now)

    def clear(self, key: str) -> None:
        with self.lock:
            self.failures.pop(key, None)


login_failures = FailureTracker(limit=8, window_seconds=900)


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------


async def _safe_internal_scheduler(stop_event: asyncio.Event) -> None:
    """Opt-in single-process scheduler; only BusinessStore SAFE_JOB_TYPES run."""
    while not stop_event.is_set():
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            break
        if stop_event.is_set():
            break
        if not automation_enabled() or kill_switch_active():
            continue
        try:
            northstar_business.run_due_jobs(limit=20)
        except Exception as exc:
            # Never print payload/secrets; no external retry outside BusinessStore.
            print(f"[northstar] Safe scheduler error ({type(exc).__name__}).")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    seed_admin_account()
    seed_invitation_codes()
    stop_event = asyncio.Event()
    scheduler_task = asyncio.create_task(_safe_internal_scheduler(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="NorthStar Procurement Consultants",
    version=SITE_VERSION,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> Response:
    """Serve a branded 404 page for browsers, JSON for API clients."""
    if exc.status_code == 404 and not request.url.path.startswith("/api/"):
        page = PUBLIC_DIR / "404.html"
        if page.is_file():
            return FileResponse(page, status_code=404, media_type="text/html")
    headers = getattr(exc, "headers", None) or None
    return JSONResponse(
        {"detail": exc.detail}, status_code=exc.status_code, headers=headers
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon_ico() -> FileResponse:
    return FileResponse(PUBLIC_DIR / "favicon.png", media_type="image/png")


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    mutating_api = (
        request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
        and request.url.path.startswith("/api/")
    )
    if mutating_api and not same_origin(request):
        # Defence in depth: every state-changing API call is rejected when a
        # browser announces a different origin, even if a route forgets its
        # own check. Clients that send no Origin (curl, monitors) still work.
        response = JSONResponse(
            status_code=403, content={"detail": "Origin not allowed."}
        )
    elif is_private_path(request.url.path):
        response = JSONResponse(
            status_code=404, content={"detail": "Not found."}
        )
    else:
        response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault(
        "Referrer-Policy", "strict-origin-when-cross-origin"
    )
    voice_paths = {
        "/northstar", "/dashboard/customer", "/dashboard/employee", "/admin",
        "/customer-dashboard", "/employee-dashboard",
    }
    microphone = (
        "microphone=(self)"
        if request.url.path.lower() in voice_paths
        else "microphone=()"
    )
    response.headers["Permissions-Policy"] = (
        f"camera=(), {microphone}, geolocation=()"
    )
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    if IS_PRODUCTION:
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains",
        )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'",
    )
    path = request.url.path
    if path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    elif path == "/" or path.endswith(
        (".html", ".css", ".js", ".mjs", ".json", ".xml", ".txt")
    ):
        # Revalidate markup, styles and scripts on every visit so a returning
        # visitor picks up a security fix immediately instead of waiting for a
        # heuristic cache lifetime to expire.
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


# ---------------------------------------------------------------------------
# OTP delivery
# ---------------------------------------------------------------------------


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _parse_iso(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _mask_destination(destination: str) -> str:
    destination = destination.strip()
    if "@" in destination:
        local, _, domain = destination.partition("@")
        shown = local[:1] + "***" if local else "***"
        return f"{shown}@{domain}"
    digits = re.sub(r"[^\d+]", "", destination)
    if len(digits) > 7:
        return f"{digits[:4]}***{digits[-3:]}"
    return "your phone number"


def _otp_digest(challenge_id: str, code: str) -> str:
    return hmac.new(
        SESSION_SECRET.encode("utf-8"),
        f"{challenge_id}:{code}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _send_email_otp(destination: str, code: str, portal: str) -> None:
    if not email_configured():
        raise RuntimeError("Email delivery is not configured.")
    destination = destination.replace("\r", "").replace("\n", "").strip()
    minutes = max(1, OTP_TTL_SECONDS // 60)
    message = EmailMessage()
    message["Subject"] = "Your NorthStar verification code"
    message["From"] = SMTP_FROM
    message["To"] = destination
    message.set_content(
        (
            f"Your NorthStar {portal} sign-in code is {code}.\n\n"
            f"It expires in {minutes} minutes. If you did not try to sign in, "
            "someone may know your password - change it and contact NorthStar.\n"
        )
    )
    _deliver_email(message)


def _deliver_email(message: EmailMessage) -> None:
    """Send a prepared email via Resend (HTTPS) or the configured SMTP relay."""
    if RESEND_API_KEY:
        _deliver_via_resend(message)
        return
    if not email_configured():
        raise RuntimeError("Email delivery is not configured.")
    security = SMTP_SECURITY or ("ssl" if SMTP_PORT == 465 else "starttls")
    if security == "ssl":
        smtp = smtplib.SMTP_SSL(
            SMTP_HOST,
            SMTP_PORT,
            timeout=15,
            context=ssl.create_default_context(),
        )
    else:
        smtp = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15)
        smtp.ehlo()
        if security != "none":
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
    try:
        if SMTP_USER:
            smtp.login(SMTP_USER, SMTP_PASSWORD)
        smtp.send_message(message)
    finally:
        try:
            smtp.quit()
        except Exception:
            pass


def _deliver_via_resend(message: EmailMessage) -> None:
    payload = {
        "from": EMAIL_FROM,
        "to": [message["To"]],
        "subject": message["Subject"],
        "text": message.get_content(),
    }
    if message["Reply-To"]:
        payload["reply_to"] = message["Reply-To"]
    request = UrlRequest(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {RESEND_API_KEY}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "NorthStarWebsite/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=15) as response:
            if response.status >= 300:
                raise RuntimeError(
                    f"Resend returned HTTP {response.status}."
                )
    except HTTPError as exc:
        raise RuntimeError("Resend rejected the email.") from exc


def _send_enquiry_notification(
    enquiry_id: int,
    code: str,
    name: str,
    email: str,
    organisation: str | None,
    service: str | None,
    message: str,
    created_at: str,
) -> None:
    """Email the business inbox when a consultation request arrives."""
    if not email_configured():
        print(
            "[northstar] Enquiry notification skipped: "
            "email delivery is not configured."
        )
        return
    safe_name = re.sub(r"[\r\n]+", " ", name).strip()[:80]
    notification = EmailMessage()
    notification["Subject"] = (
        f"New consultation request {code} from {safe_name}"
    )
    notification["From"] = SMTP_FROM
    notification["To"] = NOTIFY_EMAIL
    notification["Reply-To"] = email
    notification.set_content(
        f"""New consultation request {code} (#{enquiry_id})

Reference:    {code}
Name:         {name}
Email:        {email}
Organisation: {organisation or "-"}
Service:      {service or "-"}
Received:     {created_at}

Message:
{message}

Reply directly to this email to reach the client.
"""
    )
    _deliver_email(notification)
    print("[northstar] Enquiry notification sent.")


def _send_sms_otp(destination: str, code: str, portal: str) -> None:
    if not sms_configured():
        raise RuntimeError("SMS delivery is not configured.")
    to = re.sub(r"[^\d+]", "", destination)
    if to.startswith("00"):
        to = "+" + to[2:]
    elif not to.startswith("+"):
        to = "+" + to
    minutes = max(1, OTP_TTL_SECONDS // 60)
    body = (
        f"NorthStar {portal} sign-in code: {code}. "
        f"Expires in {minutes} minutes."
    )

    # Prefer Africa's Talking for Kenyan numbers, then fall back to Twilio.
    if AFRICASTALKING_USERNAME and AFRICASTALKING_API_KEY:
        payload = {
            "username": AFRICASTALKING_USERNAME,
            "to": to,
            "message": body,
        }
        if AFRICASTALKING_FROM:
            payload["from"] = AFRICASTALKING_FROM
        request = UrlRequest(
            "https://api.africastalking.com/version1/messaging",
            data=urlencode(payload).encode("utf-8"),
            method="POST",
        )
        request.add_header("apiKey", AFRICASTALKING_API_KEY)
        request.add_header(
            "Content-Type", "application/x-www-form-urlencoded"
        )
        request.add_header("Accept", "application/json")
        try:
            with urlopen(request, timeout=15) as response:
                raw = response.read(2000).decode("utf-8", "replace")
            parsed = json.loads(raw or "{}")
            recipients = (
                parsed.get("SMSMessageData", {}).get("Recipients") or []
            )
            if not recipients:
                raise RuntimeError("Africa's Talking rejected the message.")
            status = str(recipients[0].get("status", ""))
            if status.lower() not in {"success", "sent", "queued"}:
                raise RuntimeError(
                    f"Africa's Talking returned status {status!r}."
                )
        except HTTPError as exc:
            print(f"[northstar] SMS delivery failed ({exc.code}).")
            raise RuntimeError("SMS delivery failed.") from exc
        except (URLError, ValueError) as exc:
            print(
                "[northstar] SMS delivery failed "
                f"({type(exc).__name__})."
            )
            raise RuntimeError("SMS delivery failed.") from exc
        return

    url = (
        "https://api.twilio.com/2010-04-01/Accounts/"
        f"{TWILIO_ACCOUNT_SID}/Messages.json"
    )
    data = urlencode(
        {"To": to, "From": TWILIO_FROM_NUMBER, "Body": body}
    ).encode("utf-8")
    request = UrlRequest(url, data=data, method="POST")
    token = base64.b64encode(
        f"{TWILIO_ACCOUNT_SID}:{TWILIO_AUTH_TOKEN}".encode("utf-8")
    ).decode("ascii")
    request.add_header("Authorization", f"Basic {token}")
    request.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urlopen(request, timeout=15) as response:
            if response.status >= 300:
                raise RuntimeError(f"SMS provider returned {response.status}.")
    except HTTPError as exc:
        print(f"[northstar] SMS delivery failed ({exc.code}).")
        raise RuntimeError("SMS delivery failed.") from exc
    except URLError as exc:
        print(
            "[northstar] SMS delivery failed "
            f"({type(exc).__name__})."
        )
        raise RuntimeError("SMS delivery failed.") from exc


def _deliver_otp(
    user: sqlite3.Row, code: str, portal: str
) -> tuple[str, str]:
    """Send the code to the best available channel, with SMS fallback."""
    email = (user["email"] or "").strip()
    phone = (user["phone"] or "").strip()
    errors: list[str] = []

    if email and email_configured():
        try:
            _send_email_otp(email, code, portal)
            return "email", email
        except Exception as exc:
            errors.append(f"email: {exc}")
            print(
                "[northstar] Email OTP delivery failed "
                f"({type(exc).__name__})."
            )

    if phone and sms_configured():
        try:
            _send_sms_otp(phone, code, portal)
            return "sms", phone
        except Exception as exc:
            errors.append(f"sms: {exc}")
            print(
                "[northstar] SMS OTP delivery failed "
                f"({type(exc).__name__})."
            )

    if not errors:
        if not email and not phone:
            reason = "the account has no email address or phone number"
        elif not email_configured() and not sms_configured():
            reason = "no email or SMS provider is configured"
        else:
            reason = "no usable delivery channel for this account"
        print(f"[northstar] OTP not sent: {reason}")
    raise HTTPException(
        status_code=503,
        detail=(
            "We could not send a verification code right now. "
            "Please try again later or contact NorthStar support."
        ),
    )


def _create_otp_challenge(
    user: sqlite3.Row, portal: str
) -> dict[str, str]:
    code = f"{secrets.randbelow(1_000_000):06d}"
    challenge_id = secrets.token_urlsafe(32)
    now = _utc_now()
    expires = now + timedelta(seconds=OTP_TTL_SECONDS)
    created_at = _iso(now)
    expires_at = _iso(expires)

    channel, destination = _deliver_otp(user, code, portal)
    with connect() as conn:
        conn.execute(
            "DELETE FROM otp_challenges WHERE expires_at < ? OR consumed = 1",
            (created_at,),
        )
        conn.execute(
            """
            INSERT INTO otp_challenges
                (id, user_id, role, code_hash, channel, destination,
                 attempts, consumed, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
            """,
            (
                challenge_id,
                user["id"],
                user["role"],
                _otp_digest(challenge_id, code),
                channel,
                destination,
                created_at,
                expires_at,
            ),
        )
    return {
        "challenge": challenge_id,
        "channel": channel,
        "destination": _mask_destination(destination),
        "message": (
            f"We sent a 6-digit code to {_mask_destination(destination)}."
        ),
    }


# ---------------------------------------------------------------------------
# Auth API
# ---------------------------------------------------------------------------


def _compare_secret(left: str, right: str) -> bool:
    """Constant-time comparison that safely accepts Unicode without 500s."""
    return hmac.compare_digest(
        left.encode("utf-8"), right.encode("utf-8")
    )


def _invitation_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _levenshtein(left: str, right: str) -> int:
    """Small edit-distance helper used to reject confusingly similar codes."""
    if left == right:
        return 0
    if not left:
        return len(right)
    if not right:
        return len(left)
    previous = list(range(len(right) + 1))
    for i, left_char in enumerate(left, 1):
        current = [i]
        for j, right_char in enumerate(right, 1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[j] + 1,
                    previous[j - 1] + (left_char != right_char),
                )
            )
        previous = current
    return previous[-1]


def _codes_too_similar(left: str | None, right: str | None) -> bool:
    """Reject equality, case/punctuation variants, containment, or one typo."""
    if not left or not right:
        return False
    a = left.strip().casefold()
    b = right.strip().casefold()
    if not a or not b:
        return False
    if a == b:
        return True
    a_key = _invitation_key(a)
    b_key = _invitation_key(b)
    if not a_key or not b_key:
        return a == b
    if a_key == b_key:
        return True
    if min(len(a_key), len(b_key)) >= 4 and (
        a_key in b_key or b_key in a_key
    ):
        return True
    threshold = 1 if min(len(a_key), len(b_key)) < 8 else 2
    return _levenshtein(a_key, b_key) <= threshold


def _get_invitation_code(
    conn: sqlite3.Connection, role: Literal["employee", "admin"]
) -> str:
    row = conn.execute(
        "SELECT code FROM portal_codes WHERE role = ?", (role,)
    ).fetchone()
    return (row["code"] if row else "").strip()


def _validate_invitation_code(value: str | None) -> str:
    code = (value or "").strip()
    if len(code) < 6:
        raise HTTPException(
            status_code=422,
            detail="Invitation codes must be at least 6 characters.",
        )
    if len(code) > 64:
        raise HTTPException(
            status_code=422,
            detail="Invitation codes must be 64 characters or fewer.",
        )
    if "\r" in code or "\n" in code:
        raise HTTPException(
            status_code=422,
            detail="Invitation codes cannot contain line breaks.",
        )
    return code


def _generate_distinct_invitation_code(existing: list[str]) -> str:
    taken = [value for value in existing if value]
    for _ in range(100):
        candidate = secrets.token_urlsafe(12)
        if not any(_codes_too_similar(candidate, value) for value in taken):
            return candidate
    raise RuntimeError("Could not generate a distinct invitation code.")


def seed_invitation_codes() -> None:
    """Seed employee/admin portal codes once; never reset admin-changed codes."""
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with connect() as conn:
        current = {
            row["role"]: row["code"]
            for row in conn.execute(
                "SELECT role, code FROM portal_codes"
            ).fetchall()
        }
        if len(current) == 2:
            employee_code = current["employee"]
            admin_code = current["admin"]
            if _codes_too_similar(employee_code, admin_code):
                raise RuntimeError(
                    "Employee and administrator invitation codes are not distinct."
                )
            return

        employee_code = current.get("employee") or EMPLOYEE_INVITE_CODE
        if not employee_code:
            employee_code = _generate_distinct_invitation_code(
                [current.get("admin", "")]
            )

        admin_code = current.get("admin", "")
        if not admin_code:
            requested_admin_code = ADMIN_INVITE_CODE
            if requested_admin_code and _codes_too_similar(
                requested_admin_code, employee_code
            ):
                if ADMIN_INVITE_CODE_FROM_ENV:
                    raise RuntimeError(
                        "ADMIN_INVITE_CODE must be unique and not similar "
                        "to EMPLOYEE_INVITE_CODE."
                    )
                requested_admin_code = ""
            admin_code = requested_admin_code or _generate_distinct_invitation_code(
                [employee_code]
            )

        if _codes_too_similar(employee_code, admin_code):
            raise RuntimeError(
                "Employee and administrator invitation codes must not be similar."
            )

        if "employee" not in current:
            conn.execute(
                """
                INSERT INTO portal_codes (role, code, updated_at, updated_by)
                VALUES ('employee', ?, ?, 'system')
                """,
                (employee_code, created_at),
            )
        if "admin" not in current:
            conn.execute(
                """
                INSERT INTO portal_codes (role, code, updated_at, updated_by)
                VALUES ('admin', ?, ?, 'system')
                """,
                (admin_code, created_at),
            )
        print(
            "[northstar] Portal invitation codes ready. "
            "An administrator can view only that they are set, and can replace them."
        )



def record_activity(
    conn: sqlite3.Connection,
    *,
    event_type: str,
    summary: str,
    portal: str = "customer",
    user_id: int | None = None,
    actor: str | None = None,
    role: str | None = None,
    entity_type: str | None = None,
    entity_id: int | None = None,
) -> None:
    """Append a privacy-safe event for the admin activity monitor."""
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn.execute(
        """
        INSERT INTO activity_log
            (created_at, user_id, actor, role, portal, event_type,
             summary, entity_type, entity_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            created_at,
            user_id,
            (actor or "Anonymous")[:120],
            (role or "anonymous")[:30],
            (portal or "customer")[:30],
            event_type[:60],
            summary[:300],
            entity_type,
            entity_id,
        ),
    )


def chat_reply(message: str) -> dict[str, object]:
    """Answer common enquiries honestly; hand off rather than inventing facts."""
    text = re.sub(r"\s+", " ", message.strip().lower())
    book = {"label": "Book a consultation", "href": "/contact#book"}
    agent = {"label": "Talk to an agent", "action": "handoff"}
    services = {"label": "Explore services", "href": "/services"}
    contact = {"label": "Contact details", "href": "/contact#book"}
    customer = {"label": "Customer portal", "href": "/login"}

    if not text:
        return {
            "reply": "Tell me what you need help with.",
            "actions": [book, agent],
            "handoff_recommended": False,
        }

    dissatisfied = any(
        phrase in text
        for phrase in (
            "not satisfied", "dissatisfied", "not satisfied", "unsatisfied",
            "not happy", "unhappy", "frustrated", "frustrating", "angry",
            "complaint", "complain", "not helpful", "didn't help",
            "did not help", "not answer", "not answered", "wrong answer",
            "not what i asked", "not what i need", "try again", "no good",
            "unsatisfactory", "not working", "doesn't work", "does not work",
        )
    ) or (
        "satisfied" in text
        and any(word in text for word in ("not", "un", "no", "don't", "do not"))
    ) or (
        "satisfied" in text and "feel" in text and "not" in text
    )
    asks_agent = any(
        phrase in text
        for phrase in (
            "human", "agent", "person", "speak to", "speak with", "talk to",
            "talk with", "representative", "real person",
            "manager", "supervisor", "someone", "somebody", "help me with",
        )
    )

    if dissatisfied or asks_agent:
        return {
            "reply": (
                "I'm sorry this hasn't helped. I can pass you to a NorthStar "
                "agent. Choose Talk to an agent and share your name, email and "
                "what you need; a staff member will review your request. You "
                "can also email northstarconsultantske@gmail.com or call "
                "+254 701 076 202."
            ),
            "actions": [agent, book, contact],
            "handoff_recommended": True,
        }

    if any(word in text for word in ("thank", "thanks", "that helped", "satisfied", "great")):
        return {
            "reply": "You're welcome. If you need anything else, ask away or contact a NorthStar agent.",
            "actions": [book, agent],
            "handoff_recommended": False,
        }

    if any(word in text for word in ("book", "booking", "consultation", "appointment", "schedule", "meeting", "discovery call")):
        return {
            "reply": (
                "You can book a 30-minute consultation. The form asks for "
                "your name, email, what is not working, service interest, "
                "and permission to respond; organisation is optional. "
                "Choose Book a consultation below."
            ),
            "actions": [book, agent],
            "handoff_recommended": False,
        }

    if any(word in text for word in ("price", "pricing", "cost", "quote", "fee", "fees", "how much", "budget", "proposal")):
        return {
            "reply": (
                "Public prices are not listed because scope affects the "
                "recommendation. A diagnostic can clarify priorities and a "
                "fixed-scope proposal follows if NorthStar can help. Book a "
                "consultation or share details with an agent."
            ),
            "actions": [book, agent, services],
            "handoff_recommended": False,
        }

    if any(word in text for word in ("what services", "services", "what do you offer", "what can you help", "procurement strategy", "sourcing", "tender", "supplier", "contract", "spend analytics", "compliance", "governance", "training")):
        return {
            "reply": (
                "NorthStar offers procurement strategy and diagnostics, "
                "strategic sourcing and tendering, contract and supplier "
                "management, spend analytics, compliance/governance/risk, "
                "and capability building and training. Suggested next steps "
                "are available on the services page; a discovery call can "
                "narrow what fits."
            ),
            "actions": [services, book, agent],
            "handoff_recommended": False,
        }

    if any(word in text for word in ("contact", "email", "phone", "call", "whatsapp", "location", "office", "where are you")):
        return {
            "reply": (
                "Email NorthStar at northstarconsultantske@gmail.com or "
                "call +254 701 076 202. The business is based in Nairobi, "
                "Kenya, working remotely and in person. You can also send "
                "an enquiry through the booking form."
            ),
            "actions": [contact, book, agent],
            "handoff_recommended": False,
        }

    if any(word in text for word in ("customer login", "customer portal", "my enquiry", "my enquiries", "track", "status")) or (
        "login" in text and "employee" not in text and "admin" not in text
    ):
        return {
            "reply": (
                "Customers can register or sign in at /register and /login "
                "with a unique username, registered email and password. "
                "Sign in with either username or email. Your portal shows "
                "your enquiries and status updates, and every enquiry has a "
                "reference code (for example NS-7K4Q2M) that you can quote "
                "when you contact us. You can also change your password."
            ),
            "actions": [customer, book, agent],
            "handoff_recommended": False,
        }

    if any(word in text for word in ("employee", "staff")) and any(word in text for word in ("login", "register", "portal", "sign in")):
        return {
            "reply": (
                "Employees use /employee/register or /employee/login. "
                "Registration is invite-gated and requires a unique username, "
                "email, password and invite code. Employees can update "
                "enquiries, use filters and export CSV, and change password. "
                "The administrator portal is separate and is not used by "
                "employees."
            ),
            "actions": [{"label": "Employee login", "href": "/employee/login"}, agent],
            "handoff_recommended": False,
        }

    if "admin" in text or "monitor" in text:
        return {
            "reply": (
                "Administrators have their own portal at /admin with a "
                "separate sign-in page, /admin/login. Administrators can see "
                "customer and employee activity, manage every account, update "
                "or delete enquiries, export CSV, and review chat handoffs. "
                "Employee accounts cannot open the admin portal."
            ),
            "actions": [
                {"label": "Admin sign in", "href": "/admin/login"},
                agent,
            ],
            "handoff_recommended": False,
        }

    if any(word in text for word in ("hello", "hi", "hey", "good morning", "good afternoon", "good evening")):
        return {
            "reply": "Hi. Ask me about NorthStar services, booking, contact details, your enquiry, or a human agent.",
            "actions": [book, services, agent],
            "handoff_recommended": False,
        }

    return {
        "reply": (
            "I can help with NorthStar services, procurement advice, booking, "
            "contact details and portal navigation. If this needs a detailed "
            "answer, share a little more context or send your question to a "
            "NorthStar agent."
        ),
        "actions": [book, agent, services],
        "handoff_recommended": False,
    }


def _register_account(
    payload: RegisterIn, request: Request, portal: str
) -> JSONResponse:
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    client_ip = get_client_ip(request)
    if not auth_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Too many requests.")

    if portal == "customer" and payload.role == "employee":
        raise HTTPException(
            status_code=400,
            detail="Employee accounts must be created through the employee portal.",
        )

    employee_supplied = (payload.employee_code or "").strip()
    role = "employee" if portal == "employee" else "customer"

    with connect() as conn:
        if portal == "employee":
            employee_code = _get_invitation_code(conn, "employee")
            if not employee_code:
                raise HTTPException(
                    status_code=403,
                    detail=(
                        "Employee registration is closed. Contact NorthStar "
                        "management for access."
                    ),
                )
            if not employee_supplied or not _compare_secret(
                employee_supplied, employee_code
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Invalid employee invite code.",
                )

        username = payload.username
        email = payload.email
        phone = payload.phone

        if not username:
            raise HTTPException(
                status_code=400,
                detail="Choose a username. It is required to create an account.",
            )
        if not email:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Enter your email address. It is required to create an "
                    "account."
                ),
            )

        existing_username = conn.execute(
            "SELECT id FROM users WHERE username = ? COLLATE NOCASE",
            (username,),
        ).fetchone()
        if existing_username:
            alternatives = username_suggestions(conn, username)
            detail = "That username is already taken."
            if alternatives:
                detail += " Try one of the suggestions below."
            else:
                detail += " Choose another one."
            return JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "detail": detail,
                    "field": "username",
                    "suggestions": alternatives,
                },
            )

        existing_email = conn.execute(
            "SELECT id FROM users WHERE email = ? COLLATE NOCASE", (email,)
        ).fetchone()
        if existing_email:
            return JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "detail": (
                        "That email address is already registered. Sign in "
                        "instead, or use a different email address."
                    ),
                    "field": "email",
                },
            )

        if phone:
            existing_phone = conn.execute(
                "SELECT id FROM users WHERE phone = ?", (phone,)
            ).fetchone()
            if existing_phone:
                return JSONResponse(
                    status_code=409,
                    content={
                        "ok": False,
                        "detail": "That phone number is already registered.",
                        "field": "phone",
                    },
                )

        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            cursor = conn.execute(
                """
                INSERT INTO users
                    (username, email, phone, country_code, password_hash,
                     role, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    username,
                    str(email),
                    phone,
                    payload.country_code,
                    hash_password(payload.password),
                    role,
                    created_at,
                ),
            )
        except sqlite3.IntegrityError as exc:
            message = str(exc)
            if "username" in message:
                alternatives = username_suggestions(conn, username)
                return JSONResponse(
                    status_code=409,
                    content={
                        "ok": False,
                        "detail": (
                            "That username is already taken. Choose another "
                            "one."
                        ),
                        "field": "username",
                        "suggestions": alternatives,
                    },
                )
            if "email" in message:
                return JSONResponse(
                    status_code=409,
                    content={
                        "ok": False,
                        "detail": (
                            "That email address is already registered. Sign "
                            "in instead, or use a different email address."
                        ),
                        "field": "email",
                    },
                )
            if "phone" in message:
                return JSONResponse(
                    status_code=409,
                    content={
                        "ok": False,
                        "detail": "That phone number is already registered.",
                        "field": "phone",
                    },
                )
            raise HTTPException(
                status_code=409,
                detail="That account could not be created.",
            ) from exc
        user_id = cursor.lastrowid
        record_activity(
            conn,
            event_type="registration",
            summary=f"{username} created a {role} account",
            portal=role,
            user_id=user_id,
            actor=username,
            role=role,
            entity_type="user",
            entity_id=user_id,
        )

    user_payload = {
        "id": user_id,
        "username": username,
        "email": str(email),
        "phone": phone,
        "role": role,
    }

    # When login codes are active, registration does not create a session:
    # the new account holder signs in normally and verifies the code.
    if OTP_ACTIVE:
        return JSONResponse(
            status_code=201,
            content={
                "ok": True,
                "login_required": True,
                "user": user_payload,
            },
        )

    token = make_session_token(user_id, role)
    max_age = SESSION_MAX_AGE if payload.remember else None
    response = JSONResponse(
        status_code=201,
        content={"ok": True, "user": user_payload},
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        secure=IS_PRODUCTION,
        samesite="lax",
        path="/",
    )
    return response


@app.post("/api/auth/register", status_code=status.HTTP_201_CREATED)
def register_customer(payload: RegisterIn, request: Request):
    return _register_account(payload, request, "customer")


@app.post(
    "/api/auth/employee/register", status_code=status.HTTP_201_CREATED
)
def register_employee(payload: RegisterIn, request: Request):
    return _register_account(payload, request, "employee")


@app.post(
    "/api/auth/admin/register", status_code=status.HTTP_201_CREATED
)
def register_admin(payload: AdminRegisterIn, request: Request):
    """Create an administrator account before sign-in.

    The administrator invitation code is the gate. No session is created: the
    new administrator signs in at /admin/login with that code and the password
    chosen here.
    """
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    client_ip = get_client_ip(request)
    if not auth_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Too many requests.")

    with connect() as conn:
        required_invitation = _get_invitation_code(conn, "admin")
        if not required_invitation:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Administrator registration is closed. Contact NorthStar "
                    "management for access."
                ),
            )
        if not _compare_secret(
            payload.invitation_code, required_invitation
        ):
            raise HTTPException(
                status_code=403,
                detail="Invalid administrator invitation code.",
            )

        existing_username = conn.execute(
            "SELECT id FROM users WHERE username = ? COLLATE NOCASE",
            (payload.username,),
        ).fetchone()
        if existing_username:
            alternatives = username_suggestions(conn, payload.username)
            detail = "That username is already taken."
            if alternatives:
                detail += " Try one of the suggestions below."
            else:
                detail += " Choose another one."
            return JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "detail": detail,
                    "field": "username",
                    "suggestions": alternatives,
                },
            )

        existing_email = conn.execute(
            "SELECT id FROM users WHERE email = ? COLLATE NOCASE",
            (str(payload.email),),
        ).fetchone()
        if existing_email:
            return JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "detail": (
                        "That email address is already registered. Sign in "
                        "instead, or use a different email address."
                    ),
                    "field": "email",
                },
            )

        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            cursor = conn.execute(
                """
                INSERT INTO users
                    (username, email, password_hash, role, is_active, created_at)
                VALUES (?, ?, ?, 'admin', 1, ?)
                """,
                (
                    payload.username,
                    str(payload.email),
                    hash_password(payload.password),
                    created_at,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail="That account could not be created.",
            ) from exc

        user_id = cursor.lastrowid
        record_activity(
            conn,
            event_type="registration",
            summary=f"{payload.username} created an administrator account",
            portal="admin",
            user_id=user_id,
            actor=payload.username,
            role="admin",
            entity_type="user",
            entity_id=user_id,
        )

    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content={
            "ok": True,
            "login_required": True,
            "user": {
                "id": user_id,
                "username": payload.username,
                "email": str(payload.email),
                "role": "admin",
            },
        },
    )


def _login_account(payload: LoginIn, request: Request, portal: str) -> JSONResponse:
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    client_ip = get_client_ip(request)
    if not auth_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Too many requests.")

    if portal in ("employee", "admin"):
        supplied_invitation = (payload.invitation_code or "").strip()
        with connect() as conn:
            required_invitation = _get_invitation_code(conn, portal)
        portal_name = "employee" if portal == "employee" else "administrator"
        if not required_invitation:
            raise HTTPException(
                status_code=403,
                detail=f"{portal_name.title()} invitation code is not configured.",
            )
        if not supplied_invitation:
            raise HTTPException(
                status_code=403,
                detail=f"Enter the {portal_name} invitation code.",
            )
        if not _compare_secret(supplied_invitation, required_invitation):
            raise HTTPException(
                status_code=403,
                detail=f"Invalid {portal_name} invitation code.",
            )

    identifier = payload.identifier.strip()
    throttle_key = identifier.casefold()[:120]
    if login_failures.blocked(throttle_key):
        raise HTTPException(
            status_code=429,
            detail=(
                "Too many failed sign-in attempts for this account. "
                "Try again in a few minutes."
            ),
        )
    with connect() as conn:
        # Sign-in accepts the username or the registered email address.
        # Phone lookups remain for accounts created before usernames existed.
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? COLLATE NOCASE",
            (identifier,),
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT * FROM users WHERE email = ? COLLATE NOCASE",
                (identifier,),
            ).fetchone()
        if row is None:
            # Try phone with country code normalisation
            digits = re.sub(r"[^\d+]", "", identifier)
            if digits:
                row = conn.execute(
                    "SELECT * FROM users WHERE phone = ?", (digits,)
                ).fetchone()

    if not row or not row["is_active"]:
        verify_password(payload.password, _DUMMY_PASSWORD_HASH)
        login_failures.record(throttle_key)
        raise HTTPException(status_code=401, detail="Invalid credentials.")
    if not verify_password(payload.password, row["password_hash"]):
        login_failures.record(throttle_key)
        raise HTTPException(status_code=401, detail="Invalid credentials.")

    if row["role"] != portal:
        if row["role"] == "admin":
            detail = (
                "This is an administrator account. Please use the "
                "administrator portal at /admin/login."
            )
        elif portal == "admin":
            detail = (
                f"This is a {row['role']} account. Please use the "
                f"{row['role']} portal."
            )
        elif portal == "customer":
            detail = (
                "This is an employee account. Please use the employee portal."
            )
        else:
            detail = (
                "This is a customer account. Please use the customer portal."
            )
        raise HTTPException(status_code=403, detail=detail)

    # When a delivery provider is configured, the password alone is not
    # enough: the account holder must also prove control of the registered
    # email address or phone number with a one-time code.
    if OTP_ACTIVE:
        challenge = _create_otp_challenge(row, portal)
        return JSONResponse(
            status_code=200,
            content={
                "ok": True,
                "otp_required": True,
                "challenge": challenge["challenge"],
                "channel": challenge["channel"],
                "destination": challenge["destination"],
                "message": challenge["message"],
                "remember": payload.remember,
            },
        )

    with connect() as conn:
        conn.execute(
            "UPDATE users SET last_login = ? WHERE id = ?",
            (datetime.now(timezone.utc).isoformat(timespec="seconds"), row["id"]),
        )
        record_activity(
            conn,
            event_type="login",
            summary=(
                (row["username"] or row["email"] or row["phone"] or "user")
                + " signed in"
            ),
            portal=row["role"],
            user_id=row["id"],
            actor=row["username"] or row["email"] or row["phone"] or "user",
            role=row["role"],
            entity_type="user",
            entity_id=row["id"],
        )

    token = make_session_token(
        row["id"], row["role"], int(row["session_version"] or 1)
    )
    if row["role"] == "admin":
        # Administrators get a short, persistent session regardless of the
        # remember flag.
        max_age = ADMIN_SESSION_MAX_AGE
    else:
        max_age = SESSION_MAX_AGE if payload.remember else None
    login_failures.clear(throttle_key)
    response = JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "user": {
                "id": row["id"],
                "username": row["username"],
                "email": row["email"],
                "phone": row["phone"],
                "role": row["role"],
            },
        },
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        secure=IS_PRODUCTION,
        samesite="lax",
        path="/",
    )
    return response


@app.post("/api/auth/login")
def login(payload: LoginIn, request: Request):
    return _login_account(payload, request, "customer")


@app.post("/api/auth/employee/login")
def employee_login(payload: LoginIn, request: Request):
    return _login_account(payload, request, "employee")


@app.post("/api/auth/admin/login")
def admin_login(payload: LoginIn, request: Request):
    return _login_account(payload, request, "admin")


@app.post("/api/auth/otp/verify")
def otp_verify(payload: OtpVerifyIn, request: Request):
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    client_ip = get_client_ip(request)
    if not otp_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Too many requests.")
    if not OTP_ACTIVE:
        raise HTTPException(
            status_code=400, detail="Login codes are not enabled."
        )

    now = _utc_now()
    with connect() as conn:
        challenge = conn.execute(
            "SELECT * FROM otp_challenges WHERE id = ?", (payload.challenge,)
        ).fetchone()
    if not challenge or challenge["consumed"]:
        raise HTTPException(
            status_code=401,
            detail="That code has expired. Please sign in again.",
        )
    expires = _parse_iso(challenge["expires_at"])
    if not expires or expires <= now:
        raise HTTPException(
            status_code=401,
            detail="That code has expired. Please sign in again.",
        )
    if challenge["attempts"] >= OTP_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=429,
            detail="Too many incorrect codes. Please sign in again.",
        )
    if not hmac.compare_digest(
        challenge["code_hash"], _otp_digest(challenge["id"], payload.code)
    ):
        # Commit the failed attempt in its own transaction so the limit
        # cannot be bypassed by the exception that follows.
        with connect() as conn:
            conn.execute(
                "UPDATE otp_challenges SET attempts = attempts + 1 WHERE id = ?",
                (challenge["id"],),
            )
        remaining = OTP_MAX_ATTEMPTS - (challenge["attempts"] + 1)
        detail = "That code is not correct."
        if remaining <= 0:
            detail = "Too many incorrect codes. Please sign in again."
        raise HTTPException(status_code=401, detail=detail)

    with connect() as conn:
        claimed = conn.execute(
            "UPDATE otp_challenges SET consumed = 1 "
            "WHERE id = ? AND consumed = 0",
            (challenge["id"],),
        ).rowcount
        if claimed != 1:
            raise HTTPException(
                status_code=401,
                detail="That code has expired. Please sign in again.",
            )
        user = conn.execute(
            "SELECT * FROM users WHERE id = ? AND is_active = 1",
            (challenge["user_id"],),
        ).fetchone()
        if not user:
            raise HTTPException(
                status_code=401, detail="Invalid credentials."
            )
        conn.execute(
            "UPDATE users SET last_login = ? WHERE id = ?",
            (_iso(now), user["id"]),
        )
        record_activity(
            conn,
            event_type="login",
            summary=(
                (user["username"] or user["email"] or user["phone"] or "user")
                + " signed in"
            ),
            portal=user["role"],
            user_id=user["id"],
            actor=user["username"] or user["email"] or user["phone"] or "user",
            role=user["role"],
            entity_type="user",
            entity_id=user["id"],
        )

    token = make_session_token(
        user["id"], user["role"], int(user["session_version"] or 1)
    )
    max_age = SESSION_MAX_AGE if payload.remember else None
    response = JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "user": {
                "id": user["id"],
                "username": user["username"],
                "email": user["email"],
                "phone": user["phone"],
                "role": user["role"],
            },
        },
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        secure=IS_PRODUCTION,
        samesite="lax",
        path="/",
    )
    return response


@app.post("/api/auth/otp/resend")
def otp_resend(payload: OtpResendIn, request: Request):
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    client_ip = get_client_ip(request)
    if not otp_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Too many requests.")
    if not OTP_ACTIVE:
        raise HTTPException(
            status_code=400, detail="Login codes are not enabled."
        )

    now = _utc_now()
    with connect() as conn:
        challenge = conn.execute(
            "SELECT * FROM otp_challenges WHERE id = ?", (payload.challenge,)
        ).fetchone()
        if not challenge or challenge["consumed"]:
            raise HTTPException(
                status_code=401, detail="Please sign in again."
            )
        expires = _parse_iso(challenge["expires_at"])
        if not expires or expires <= now:
            raise HTTPException(
                status_code=401, detail="Please sign in again."
            )
        created = _parse_iso(challenge["created_at"])
        if created:
            elapsed = (now - created).total_seconds()
            if elapsed < OTP_RESEND_SECONDS:
                wait = int(OTP_RESEND_SECONDS - elapsed) + 1
                raise HTTPException(
                    status_code=429,
                    detail=f"Please wait {wait} seconds before requesting a new code.",
                )
        user = conn.execute(
            "SELECT * FROM users WHERE id = ? AND is_active = 1",
            (challenge["user_id"],),
        ).fetchone()
        if not user:
            raise HTTPException(
                status_code=401, detail="Invalid credentials."
            )

    # Send first, then retire the previous code so a delivery failure does
    # not leave the account holder with no usable challenge.
    fresh = _create_otp_challenge(user, user["role"])
    with connect() as conn:
        conn.execute(
            "UPDATE otp_challenges SET consumed = 1 WHERE id = ?",
            (challenge["id"],),
        )
    return {
        "ok": True,
        "challenge": fresh["challenge"],
        "channel": fresh["channel"],
        "destination": fresh["destination"],
        "message": fresh["message"],
    }


@app.post("/api/auth/logout")
def logout(request: Request):
    user = get_current_user(request)
    if user:
        actor = user.get("username") or user.get("email") or user.get("phone") or "user"
        role = user.get("role") or "customer"
        with connect() as conn:
            record_activity(
                conn,
                event_type="logout",
                summary=actor + " signed out",
                portal=role,
                user_id=user["id"],
                actor=actor,
                role=role,
                entity_type="user",
                entity_id=user["id"],
            )
    response = JSONResponse(content={"ok": True})
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


@app.get("/api/auth/me")
def me(request: Request) -> dict | None:
    user = get_current_user(request)
    if not user:
        return JSONResponse(status_code=401, content={"ok": False})
    return {"ok": True, "user": user}


PASSWORD_RESET_TTL_SECONDS = _env_int(
    "PASSWORD_RESET_TTL_SECONDS", 3600, 300, 86400
)
PASSWORD_RESET_MESSAGE = (
    "If an account exists for that email address, we sent a password reset link."
)


def _password_reset_digest(token: str) -> str:
    return hmac.new(
        SESSION_SECRET.encode("utf-8"),
        token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _public_base_url(request: Request) -> str:
    """Build reset links from trusted origin configuration, never Host injection."""
    configured = (
        os.environ.get("PUBLIC_BASE_URL", "").strip()
        or os.environ.get("SITE_URL", "").strip()
        or os.environ.get("BASE_URL", "").strip()
    )
    if configured:
        return configured.rstrip("/")
    render_external = os.environ.get("RENDER_EXTERNAL_URL", "").strip()
    if render_external:
        return render_external.rstrip("/")
    if IS_PRODUCTION:
        return "https://northstar-consultants.onrender.com"
    return str(request.base_url).rstrip("/")


def _send_password_reset_email(destination: str, reset_url: str) -> None:
    message = EmailMessage()
    message["Subject"] = "Reset your NorthStar password"
    message["From"] = SMTP_FROM or EMAIL_FROM
    message["To"] = destination.replace("\r", "").replace("\n", "").strip()
    minutes = max(1, PASSWORD_RESET_TTL_SECONDS // 60)
    message.set_content(
        "A password reset was requested for your NorthStar customer account.\n\n"
        f"Open this link to choose a new password: {reset_url}\n\n"
        f"The link expires in {minutes} minutes and can be used once. "
        "If you did not request this, you can ignore this email."
    )
    _deliver_email(message)


@app.post("/api/auth/password-reset/request")
def request_password_reset(
    payload: PasswordResetRequestIn,
    request: Request,
    background: BackgroundTasks,
):
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    client_ip = get_client_ip(request)
    if not auth_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Too many requests.")

    email = str(payload.email).strip().lower()
    if not reset_email_limiter.allow(email):
        # Identical reply to the normal path: neither the account existence nor
        # the per-address throttle is visible to the caller.
        return {"ok": True, "message": PASSWORD_RESET_MESSAGE}
    token = secrets.token_urlsafe(32)
    token_hash = _password_reset_digest(token)
    now = _utc_now()
    created_at = _iso(now)
    expires_at = _iso(now + timedelta(seconds=PASSWORD_RESET_TTL_SECONDS))
    should_send = False

    with connect() as conn:
        user = conn.execute(
            """
            SELECT id, email FROM users
            WHERE email = ? COLLATE NOCASE
              AND role = 'customer'
              AND is_active = 1
            """,
            (email,),
        ).fetchone()
        if user:
            conn.execute(
                """
                UPDATE password_reset_tokens
                SET used_at = ?
                WHERE user_id = ? AND used_at IS NULL
                """,
                (created_at, user["id"]),
            )
            conn.execute(
                """
                INSERT INTO password_reset_tokens
                    (token_hash, user_id, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (token_hash, user["id"], created_at, expires_at),
            )
            should_send = True
            destination = user["email"] or email

    if should_send:
        reset_url = _public_base_url(request) + "/reset-password?" + urlencode(
            {"token": token}
        )
        # Sent after the response so delivery time cannot reveal whether the
        # address belongs to an account.
        background.add_task(
            _deliver_password_reset,
            token_hash,
            destination,
            reset_url,
        )

    return {"ok": True, "message": PASSWORD_RESET_MESSAGE}


def _deliver_password_reset(
    token_hash: str, destination: str, reset_url: str
) -> None:
    try:
        _send_password_reset_email(destination, reset_url)
    except Exception as exc:
        # A failed send must not reveal whether an account exists. Retire the
        # token that cannot be delivered.
        print(
            "[northstar] Password reset email could not be sent: "
            + type(exc).__name__
        )
        with connect() as conn:
            conn.execute(
                "DELETE FROM password_reset_tokens WHERE token_hash = ?",
                (token_hash,),
            )


@app.post("/api/auth/password-reset/confirm")
def confirm_password_reset(payload: PasswordResetConfirmIn, request: Request):
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    client_ip = get_client_ip(request)
    if not auth_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Too many requests.")

    invalid = HTTPException(
        status_code=400,
        detail="This reset link is invalid or has expired. Request a new one.",
    )
    token = payload.token.strip()
    token_hash = _password_reset_digest(token)
    now = _utc_now()
    now_iso = _iso(now)

    with connect() as conn:
        reset = conn.execute(
            "SELECT * FROM password_reset_tokens WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
        if not reset or reset["used_at"]:
            raise invalid
        expires = _parse_iso(reset["expires_at"])
        if not expires or expires <= now:
            raise invalid
        user = conn.execute(
            """
            SELECT id, username, email, role FROM users
            WHERE id = ? AND role = 'customer' AND is_active = 1
            """,
            (reset["user_id"],),
        ).fetchone()
        if not user:
            raise invalid

        conn.execute(
            """
            UPDATE users
            SET password_hash = ?, session_version = session_version + 1
            WHERE id = ?
            """,
            (hash_password(payload.new_password), user["id"]),
        )
        claimed = conn.execute(
            """
            UPDATE password_reset_tokens SET used_at = ?
            WHERE token_hash = ? AND used_at IS NULL
            """,
            (now_iso, token_hash),
        ).rowcount
        if claimed != 1:
            raise invalid
        conn.execute(
            """
            UPDATE password_reset_tokens SET used_at = ?
            WHERE user_id = ? AND token_hash != ? AND used_at IS NULL
            """,
            (now_iso, user["id"], token_hash),
        )
        actor = user["username"] or user["email"] or "customer"
        record_activity(
            conn,
            event_type="password_change",
            summary=actor + " reset their password by email",
            portal="customer",
            user_id=user["id"],
            actor=actor,
            role="customer",
            entity_type="user",
            entity_id=user["id"],
        )

    return {"ok": True, "message": "Your password has been reset."}


@app.post("/api/auth/password")
def change_password(payload: PasswordChangeIn, request: Request):
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    client_ip = get_client_ip(request)
    if not auth_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Too many requests.")

    user = require_user(request)
    with connect() as conn:
        row = conn.execute(
            "SELECT password_hash FROM users WHERE id = ?", (user["id"],)
        ).fetchone()
    if not row or not verify_password(
        payload.current_password, row["password_hash"]
    ):
        raise HTTPException(
            status_code=400,
            detail="Your current password is not correct.",
        )
    if payload.current_password == payload.new_password:
        raise HTTPException(
            status_code=400,
            detail="Your new password must be different from your current one.",
        )

    with connect() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, "
            "session_version = session_version + 1 WHERE id = ?",
            (hash_password(payload.new_password), user["id"]),
        )
        session_version_row = conn.execute(
            "SELECT session_version FROM users WHERE id = ?", (user["id"],)
        ).fetchone()
        session_version = int(
            (session_version_row["session_version"] if session_version_row else 1)
            or 1
        )
        actor = user.get("username") or user.get("email") or user.get("phone") or "user"
        record_activity(
            conn,
            event_type="password_change",
            summary=actor + " changed their password",
            portal=user["role"],
            user_id=user["id"],
            actor=actor,
            role=user["role"],
            entity_type="user",
            entity_id=user["id"],
        )
    print(f"[northstar] Password changed for user #{user['id']}")

    # Revoke every older session, then re-authenticate only this browser.
    response = JSONResponse(
        content={"ok": True, "message": "Your password has been updated."}
    )
    response.set_cookie(
        SESSION_COOKIE,
        make_session_token(user["id"], user["role"], session_version),
        httponly=True,
        secure=IS_PRODUCTION,
        samesite="lax",
        path="/",
    )
    return response


# ---------------------------------------------------------------------------
# Central AI orchestration + persistent memory + live bot chat
# ---------------------------------------------------------------------------

northstar_orchestrator = build_orchestrator(
    DATA_DIR / "ai_memory", chat_reply
)

# Phase 4-12 additive real business records; existing northstar.db is untouched.
northstar_business = BusinessStore(DATA_DIR / "northstar_business.db")
northstar_voice = VoiceAssistant(northstar_business)


def _origin_checked(request: Request) -> None:
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")


def _memory_api_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc)[:300])


@app.get("/api/agents")
def list_agents(user: dict = Depends(require_role(("admin",)))) -> dict[str, object]:
    return {"ok": True, "agents": [agent.__dict__ for agent in northstar_orchestrator.registry.list()]}


@app.get("/api/orchestrator/status")
def orchestrator_status(user: dict = Depends(require_role(("admin",)))) -> dict[str, object]:
    return {"ok": True, **northstar_orchestrator.status()}


@app.get("/api/orchestrator/budget")
def orchestrator_budget(user: dict = Depends(require_role(("admin",)))) -> dict[str, object]:
    return {"ok": True, **northstar_orchestrator.budget.snapshot()}


@app.post("/api/orchestrator/stop")
def orchestrator_stop(
    request: Request, user: dict = Depends(require_role(("admin",)))
) -> dict[str, object]:
    _origin_checked(request)
    northstar_orchestrator.stop_all()
    return {"ok": True, "kill_switch_active": True}


@app.post("/api/orchestrator/resume")
def orchestrator_resume(
    request: Request, user: dict = Depends(require_role(("admin",)))
) -> dict[str, object]:
    _origin_checked(request)
    northstar_orchestrator.resume_all()
    return {
        "ok": True,
        "kill_switch_active": northstar_orchestrator.kill_switch_active,
        "note": "Disabled agents remain disabled; environment kill switch cannot be cleared by API.",
    }


@app.post("/api/agents/{agent_name}/pause")
def agent_pause(
    agent_name: str, request: Request,
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    _origin_checked(request)
    try:
        agent = northstar_orchestrator.pause_agent(agent_name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown agent.") from exc
    return {"ok": True, "agent": agent.__dict__}


@app.post("/api/agents/{agent_name}/stop")
def agent_stop(
    agent_name: str, request: Request,
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    _origin_checked(request)
    try:
        agent = northstar_orchestrator.stop_agent(agent_name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown agent.") from exc
    return {"ok": True, "agent": agent.__dict__}


@app.post("/api/agents/{agent_name}/resume")
def agent_resume(
    agent_name: str, request: Request,
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    _origin_checked(request)
    try:
        agent = northstar_orchestrator.resume_agent(agent_name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown agent.") from exc
    return {"ok": True, "agent": agent.__dict__}


@app.post("/api/agents/{agent_name}/restrict")
def agent_restrict(
    agent_name: str, payload: AgentRestrictionIn, request: Request,
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    _origin_checked(request)
    try:
        agent = northstar_orchestrator.restrict_agent(
            agent_name,
            allowed_memory_scopes=payload.allowed_memory_scopes,
            allowed_tools=payload.allowed_tools,
            allowed_outputs=payload.allowed_outputs,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown agent.") from exc
    return {"ok": True, "agent": agent.__dict__}


@app.get("/api/memory")
def list_memory(
    verification_status: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=50, ge=1, le=200),
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    entries = northstar_orchestrator.memory.list(
        user_scope=str(user["id"]), role=user["role"],
        agent="orchestrator", verification_status=verification_status, limit=limit,
    )
    return {"ok": True, "items": [entry.__dict__ for entry in entries]}


@app.post("/api/memory", status_code=status.HTTP_201_CREATED)
def create_memory(
    payload: MemoryIn, request: Request,
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    _origin_checked(request)
    try:
        entry = northstar_orchestrator.memory.add(
            content=payload.content,
            source_type=payload.source_type,
            source_reference=payload.source_reference,
            memory_type=payload.memory_type,
            source_excerpt=payload.source_excerpt,
            evidence=payload.evidence,
            subject_id=payload.subject_id,
            confidence=payload.confidence,
            verification_status=payload.verification_status,
            user_scope=str(user["id"]),
            role_scope=[user["role"], "admin"],
            agent_scope=[],
            tags=payload.tags,
            retention_days=payload.retention_days,
        )
    except (ValueError, MemorySafetyError) as exc:
        raise _memory_api_error(exc) from exc
    return {"ok": True, "item": entry.__dict__}


@app.post("/api/memory/{memory_id}/correct", status_code=status.HTTP_201_CREATED)
def correct_memory(
    memory_id: str, payload: MemoryCorrectionIn, request: Request,
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    _origin_checked(request)
    try:
        entry = northstar_orchestrator.memory.correct(
            memory_id,
            payload.corrected_content,
            source_reference=payload.source_reference,
            evidence=payload.evidence,
            verification_status=payload.verification_status,
            user_scope=str(user["id"]),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Memory entry not found.") from exc
    except (ValueError, MemorySafetyError) as exc:
        raise _memory_api_error(exc) from exc
    return {"ok": True, "item": entry.__dict__}


@app.post("/api/memory/{memory_id}/delete")
def delete_memory(
    memory_id: str, request: Request,
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    _origin_checked(request)
    try:
        northstar_orchestrator.memory.delete(memory_id, reason="user_request")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Memory entry not found.") from exc
    return {"ok": True, "id": memory_id, "deleted": True}


@app.post("/api/chat")
def chat(payload: ChatIn, request: Request) -> dict[str, object]:
    _origin_checked(request)
    client_ip = get_client_ip(request)
    if not chat_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Too many chat messages. Please try again shortly.")

    message = payload.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="Type a message first.")

    user = get_current_user(request)
    actor = (
        user.get("username") or user.get("email") or user.get("phone") or "Visitor"
        if user
        else "Visitor"
    )
    portal = user.get("role") or "customer" if user else "customer"
    user_scope = str(user["id"]) if user else "anonymous"
    try:
        answer = northstar_orchestrator.customer_service(
            message, user_scope=user_scope, requested_by=actor
        )
    except OrchestrationError as exc:
        # Safe deterministic fallback? Kill switch/disabled must not be bypassed.
        if northstar_orchestrator.kill_switch_active:
            raise HTTPException(status_code=503, detail="AI kill switch is active.") from exc
        # Preserve currently working chat only when no paid provider is involved;
        # central validation failures return honest error, never invented output.
        raise HTTPException(status_code=503, detail="AI orchestration is unavailable.") from exc

    with connect() as conn:
        record_activity(
            conn,
            event_type="chat_message",
            summary="Chat inquiry received; no raw message retained in activity log.",
            portal=portal,
            user_id=user["id"] if user else None,
            actor=actor,
            role=user["role"] if user else "anonymous",
            entity_type="chat",
        )
    return {"ok": True, **answer}


@app.post("/api/chat/handoff", status_code=status.HTTP_201_CREATED)
def chat_handoff(payload: ChatHandoffIn, request: Request):
    """Turn an unsatisfied bot conversation into a human-staff enquiry."""
    transcript = (payload.transcript or "").strip()
    message = payload.message.strip()
    if transcript:
        message += "\n\nRecent chat transcript:\n" + transcript[-3000:]
    message = message[:MAX_MESSAGE]

    enquiry = EnquiryIn(
        name=payload.name,
        email=payload.email,
        organisation=None,
        service="Human agent request",
        message=message,
        consent=payload.consent,
    )
    response = create_enquiry(request, enquiry)
    if response.status_code != 201:
        return response

    entity_id = None
    try:
        entity_id = json.loads(response.body.decode("utf-8")).get("id")
    except (ValueError, UnicodeDecodeError):
        pass

    user = get_current_user(request)
    actor = payload.name
    role = user["role"] if user else "anonymous"
    portal = user["role"] if user else "customer"
    with connect() as conn:
        record_activity(
            conn,
            event_type="chat_handoff",
            summary=payload.name + " asked for a human agent",
            portal=portal,
            user_id=user["id"] if user else None,
            actor=actor,
            role=role,
            entity_type="enquiry",
            entity_id=entity_id,
        )
    return response


# ---------------------------------------------------------------------------
# Admin overview
# ---------------------------------------------------------------------------


@app.get("/api/admin/overview")
def admin_overview(
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    """Full monitoring view for administrators only."""
    now = datetime.now(timezone.utc)
    today = now.isoformat(timespec="seconds")
    today_date = today[:10]

    def scalar(conn: sqlite3.Connection, sql: str, params=()) -> int:
        row = conn.execute(sql, params).fetchone()
        if not row or row[0] is None:
            return 0
        return int(row[0])

    with connect() as conn:
        customers = [
            dict(row)
            for row in conn.execute(
                """
                SELECT u.id, u.username, u.email, u.role, u.is_active,
                       u.created_at, u.last_login,
                       COUNT(e.id) AS enquiries_count,
                       MAX(e.created_at) AS last_enquiry_at,
                       (SELECT MAX(a.created_at)
                        FROM activity_log a
                        WHERE a.user_id = u.id) AS last_activity_at
                FROM users u
                LEFT JOIN enquiries e ON e.user_id = u.id
                WHERE u.role = 'customer'
                GROUP BY u.id
                ORDER BY datetime(u.created_at) DESC, u.id DESC
                LIMIT 100
                """
            ).fetchall()
        ]
        employees = [
            dict(row)
            for row in conn.execute(
                """
                SELECT u.id, u.username, u.email, u.role, u.is_active,
                       u.created_at, u.last_login,
                       (SELECT MAX(a.created_at)
                        FROM activity_log a
                        WHERE a.user_id = u.id) AS last_activity_at
                FROM users u
                WHERE u.role = 'employee'
                ORDER BY datetime(u.created_at) DESC, u.id DESC
                LIMIT 100
                """
            ).fetchall()
        ]
        admins = [
            dict(row)
            for row in conn.execute(
                """
                SELECT u.id, u.username, u.email, u.role, u.is_active,
                       u.created_at, u.last_login,
                       (SELECT MAX(a.created_at)
                        FROM activity_log a
                        WHERE a.user_id = u.id) AS last_activity_at
                FROM users u
                WHERE u.role = 'admin'
                ORDER BY datetime(u.created_at) DESC, u.id DESC
                LIMIT 100
                """
            ).fetchall()
        ]
        recent_activity = [
            dict(row)
            for row in conn.execute(
                """
                SELECT id, created_at, user_id, actor, role, portal,
                       event_type, summary, entity_type, entity_id
                FROM activity_log
                ORDER BY datetime(created_at) DESC, id DESC
                LIMIT 50
                """
            ).fetchall()
        ]

        total_customers = scalar(
            conn, "SELECT COUNT(*) FROM users WHERE role = 'customer'"
        )
        total_employees = scalar(
            conn, "SELECT COUNT(*) FROM users WHERE role = 'employee'"
        )
        total_admins = scalar(
            conn, "SELECT COUNT(*) FROM users WHERE role = 'admin'"
        )
        active_customers = scalar(
            conn,
            "SELECT COUNT(*) FROM users "
            "WHERE role = 'customer' AND is_active = 1",
        )
        active_employees = scalar(
            conn,
            "SELECT COUNT(*) FROM users "
            "WHERE role = 'employee' AND is_active = 1",
        )
        active_admins = scalar(
            conn,
            "SELECT COUNT(*) FROM users "
            "WHERE role = 'admin' AND is_active = 1",
        )
        registered_today = scalar(
            conn,
            "SELECT COUNT(*) FROM users WHERE substr(created_at,1,10) = ?",
            (today_date,),
        )
        customers_registered_today = scalar(
            conn,
            "SELECT COUNT(*) FROM users "
            "WHERE role = 'customer' AND substr(created_at,1,10) = ?",
            (today_date,),
        )
        employees_registered_today = scalar(
            conn,
            "SELECT COUNT(*) FROM users "
            "WHERE role = 'employee' AND substr(created_at,1,10) = ?",
            (today_date,),
        )
        active_today = scalar(
            conn,
            "SELECT COUNT(DISTINCT user_id) FROM activity_log "
            "WHERE user_id IS NOT NULL AND substr(created_at,1,10) = ?",
            (today_date,),
        )
        customers_with_enquiries = scalar(
            conn,
            "SELECT COUNT(DISTINCT user_id) FROM enquiries "
            "WHERE user_id IS NOT NULL",
        )

        total = scalar(conn, "SELECT COUNT(*) FROM enquiries")
        new = scalar(conn, "SELECT COUNT(*) FROM enquiries WHERE status='new'")
        contacted = scalar(
            conn, "SELECT COUNT(*) FROM enquiries WHERE status='contacted'"
        )
        closed = scalar(
            conn, "SELECT COUNT(*) FROM enquiries WHERE status='closed'"
        )
        enquiries_today = scalar(
            conn,
            "SELECT COUNT(*) FROM enquiries WHERE substr(created_at,1,10) = ?",
            (today_date,),
        )
        chat_messages = scalar(
            conn,
            "SELECT COUNT(*) FROM activity_log WHERE event_type='chat_message'",
        )
        chat_handoffs = scalar(
            conn,
            "SELECT COUNT(*) FROM activity_log WHERE event_type='chat_handoff'",
        )

    stats = {
        "customers": total_customers,
        "employees": total_employees,
        "admins": total_admins,
        "total_users": total_customers + total_employees + total_admins,
        "active_customers": active_customers,
        "active_employees": active_employees,
        "active_admins": active_admins,
        "registered_today": registered_today,
        "customers_registered_today": customers_registered_today,
        "employees_registered_today": employees_registered_today,
        "active_today": active_today,
        "customers_with_enquiries": customers_with_enquiries,
        "total": total,
        "new": new,
        "contacted": contacted,
        "closed": closed,
        "enquiries_today": enquiries_today,
        "chat_messages": chat_messages,
        "chat_handoffs": chat_handoffs,
    }
    return {
        "ok": True,
        "generated_at": today,
        "stats": stats,
        "customers": customers,
        "employees": employees,
        "admins": admins,
        "recent_activity": recent_activity,
    }


@app.patch("/api/admin/invitation-codes")
def admin_update_invitation_codes(
    payload: InvitationCodesUpdate,
    request: Request,
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    """Rotate separate employee and administrator login invitation codes."""
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    if payload.employee_code is None and payload.admin_code is None:
        raise HTTPException(
            status_code=400,
            detail="Choose an employee or administrator invitation code to change.",
        )

    seed_invitation_codes()
    changed_roles: list[str] = []
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    actor = user.get("username") or user.get("email") or "admin"

    with connect() as conn:
        current_employee = _get_invitation_code(conn, "employee")
        current_admin = _get_invitation_code(conn, "admin")
        employee_target = (
            current_employee
            if payload.employee_code is None
            else _validate_invitation_code(payload.employee_code)
        )
        admin_target = (
            current_admin
            if payload.admin_code is None
            else _validate_invitation_code(payload.admin_code)
        )

        if _codes_too_similar(employee_target, admin_target):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Employee and administrator invitation codes must be "
                    "unique and not similar."
                ),
            )

        try:
            if payload.employee_code is not None:
                conn.execute(
                    """
                    UPDATE portal_codes
                    SET code = ?, updated_at = ?, updated_by = ?
                    WHERE role = 'employee'
                    """,
                    (employee_target, created_at, actor),
                )
                changed_roles.append("employee")
            if payload.admin_code is not None:
                conn.execute(
                    """
                    UPDATE portal_codes
                    SET code = ?, updated_at = ?, updated_by = ?
                    WHERE role = 'admin'
                    """,
                    (admin_target, created_at, actor),
                )
                changed_roles.append("admin")
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=422,
                detail="Invitation codes must be unique and not similar.",
            ) from exc

        record_activity(
            conn,
            event_type="invitation_code_updated",
            summary=(
                f"Administrator {actor} changed "
                + " and ".join(changed_roles)
                + " invitation code(s)"
            ),
            portal="admin",
            user_id=user["id"],
            actor=actor,
            role="admin",
            entity_type="portal_code",
            entity_id=None,
        )

    return {"ok": True, "changed": changed_roles}


def _other_active_admins(
    conn: sqlite3.Connection, exclude_id: int | None = None
) -> int:
    if exclude_id is None:
        row = conn.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'admin' AND is_active = 1"
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) FROM users "
            "WHERE role = 'admin' AND is_active = 1 AND id != ?",
            (exclude_id,),
        ).fetchone()
    return int(row[0]) if row else 0


@app.post("/api/admin/users", status_code=status.HTTP_201_CREATED)
def admin_create_user(
    payload: AdminCreateIn,
    request: Request,
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    """Create an employee or administrator account (admin only).

    Employees sign in through /employee/login with the employee invitation
    code. Administrators sign in through /admin/login with the administrator
    invitation code. The creating administrator keeps their own session, so
    they are not signed out by this request.
    """
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")

    role = payload.role
    role_label = "administrator" if role == "admin" else "employee"

    with connect() as conn:
        existing_username = conn.execute(
            "SELECT id FROM users WHERE username = ? COLLATE NOCASE",
            (payload.username,),
        ).fetchone()
        if existing_username:
            return JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "detail": "That username is already taken.",
                    "field": "username",
                },
            )

        existing_email = conn.execute(
            "SELECT id FROM users WHERE email = ? COLLATE NOCASE",
            (str(payload.email),),
        ).fetchone()
        if existing_email:
            return JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "detail": "That email address is already registered.",
                    "field": "email",
                },
            )

        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            cursor = conn.execute(
                """
                INSERT INTO users
                    (username, email, password_hash, role, is_active, created_at)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (
                    payload.username,
                    str(payload.email),
                    hash_password(payload.password),
                    role,
                    created_at,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail="That account could not be created.",
            ) from exc

        user_id = cursor.lastrowid
        record_activity(
            conn,
            event_type="registration",
            summary=(
                f"Administrator {user.get('username') or user.get('email')} "
                f"created {role_label} account {payload.username}"
            ),
            portal="admin",
            user_id=user["id"],
            actor=user.get("username") or user.get("email") or "admin",
            role="admin",
            entity_type="user",
            entity_id=user_id,
        )

    return {
        "ok": True,
        "user": {
            "id": user_id,
            "username": payload.username,
            "email": str(payload.email),
            "role": role,
            "is_active": True,
        },
    }


@app.get("/api/admin/users")
def admin_list_users(
    _user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    """Every account, with role and status, for administrator management."""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, username, email, role, is_active, created_at, last_login
            FROM users
            ORDER BY
                CASE role WHEN 'admin' THEN 0 WHEN 'employee' THEN 1 ELSE 2 END,
                datetime(created_at) DESC,
                id DESC
            """
        ).fetchall()
    return {"ok": True, "items": [dict(row) for row in rows]}


@app.patch("/api/admin/users/{user_id}")
def admin_update_user(
    user_id: int,
    payload: AdminUserUpdate,
    request: Request,
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    """Promote, demote, activate or deactivate any account (admin only)."""
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    if payload.role is None and payload.is_active is None:
        raise HTTPException(
            status_code=400, detail="Choose a role or an account status."
        )

    with connect() as conn:
        target = conn.execute(
            "SELECT id, username, email, phone, role, is_active "
            "FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="Account not found.")

        new_role = payload.role if payload.role is not None else target["role"]
        new_active = (
            (1 if payload.is_active else 0)
            if payload.is_active is not None
            else target["is_active"]
        )

        if target["id"] == user["id"]:
            if new_role != "admin":
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "You cannot remove your own administrator access. "
                        "Promote another administrator first."
                    ),
                )
            if not new_active:
                raise HTTPException(
                    status_code=400,
                    detail="You cannot deactivate your own administrator account.",
                )

        if target["role"] == "admin" and (
            new_role != "admin" or not new_active
        ):
            if _other_active_admins(conn, exclude_id=target["id"]) == 0:
                raise HTTPException(
                    status_code=400,
                    detail="At least one active administrator must remain.",
                )

        revoke_sessions = int(
            new_role != target["role"]
            or new_active != target["is_active"]
        )
        conn.execute(
            "UPDATE users SET role = ?, is_active = ?, "
            "session_version = session_version + ? WHERE id = ?",
            (new_role, new_active, revoke_sessions, target["id"]),
        )

        changes = []
        if new_role != target["role"]:
            changes.append(f"role {target['role']} -> {new_role}")
        if new_active != target["is_active"]:
            changes.append(
                "activated" if new_active else "deactivated"
            )
        summary = (
            f"Administrator {user.get('username') or user.get('email')} "
            f"updated {target['username'] or target['email'] or ('user #' + str(target['id']))}"
        )
        if changes:
            summary += ": " + ", ".join(changes)
        record_activity(
            conn,
            event_type="user_updated",
            summary=summary,
            portal="admin",
            user_id=user["id"],
            actor=user.get("username") or user.get("email") or "admin",
            role="admin",
            entity_type="user",
            entity_id=target["id"],
        )

    return {
        "ok": True,
        "id": user_id,
        "role": new_role,
        "is_active": bool(new_active),
    }


@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(
    user_id: int,
    request: Request,
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    """Delete an account and detach its historical records (admin only)."""
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")

    with connect() as conn:
        target = conn.execute(
            "SELECT id, username, email, role, is_active FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="Account not found.")
        if (
            target["role"] == "admin"
            and target["is_active"]
            and _other_active_admins(conn, exclude_id=target["id"]) == 0
        ):
            raise HTTPException(
                status_code=400,
                detail="At least one active administrator must remain.",
            )

        # Keep enquiries and the audit trail, but remove the account link.
        conn.execute(
            "UPDATE enquiries SET user_id = NULL WHERE user_id = ?", (user_id,)
        )
        conn.execute(
            "UPDATE activity_log SET user_id = NULL WHERE user_id = ?", (user_id,)
        )
        conn.execute(
            "DELETE FROM otp_challenges WHERE user_id = ?", (user_id,)
        )
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        record_activity(
            conn,
            event_type="user_deleted",
            summary=(
                f"Administrator {user.get('username') or user.get('email')} "
                f"deleted {target['username'] or target['email'] or ('user #' + str(user_id))}"
            ),
            portal="admin",
            user_id=user["id"],
            actor=user.get("username") or user.get("email") or "admin",
            role="admin",
            entity_type="user",
            entity_id=user_id,
        )

    return {"ok": True, "id": user_id}


# ---------------------------------------------------------------------------
# Enquiries API
# ---------------------------------------------------------------------------


@app.post("/api/enquiries", status_code=status.HTTP_201_CREATED)
def create_enquiry(request: Request, payload: EnquiryIn = Body(...)) -> JSONResponse:
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")

    client_ip = get_client_ip(request)
    if not enquiry_limiter.allow(client_ip):
        raise HTTPException(
            status_code=429,
            detail="Too many enquiries from this address. Please try again later.",
        )

    user = get_current_user(request)
    user_id = user["id"] if user else None

    if payload.website:
        return JSONResponse(
            status_code=201,
            content={"ok": True, "id": None, "message": "Thank you."},
        )

    email_key = str(payload.email).strip().lower()
    if not enquiry_email_limiter.allow(email_key):
        raise HTTPException(
            status_code=429,
            detail=(
                "We already have your recent enquiry. Email us directly if it "
                "is urgent."
            ),
        )

    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with connect() as conn:
        code = _unique_enquiry_code(conn)
        cursor = conn.execute(
            """
            INSERT INTO enquiries
                (code, user_id, name, email, organisation, service, message, status, ip_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'new', ?, ?)
            """,
            (
                code,
                user_id,
                payload.name,
                str(payload.email),
                payload.organisation,
                payload.service,
                payload.message,
                hash_ip(client_ip),
                created_at,
            ),
        )
        enquiry_id = cursor.lastrowid
        record_activity(
            conn,
            event_type="consultation_submitted",
            summary=(
                f"{payload.name} requested "
                f"{payload.service or 'a consultation'}"
            ),
            portal=user["role"] if user else "customer",
            user_id=user_id,
            actor=user["username"] if user else payload.name,
            role=user["role"] if user else "anonymous",
            entity_type="enquiry",
            entity_id=enquiry_id,
        )

    print(f"[northstar] New enquiry {code} (#{enquiry_id}).")
    try:
        _send_enquiry_notification(
            enquiry_id,
            code,
            payload.name,
            str(payload.email),
            payload.organisation,
            payload.service,
            payload.message,
            created_at,
        )
    except Exception as exc:
        # A delivery failure must not lose the enquiry itself.
        print(
            f"[northstar] Enquiry notification failed for {code}: {exc}"
        )
    return JSONResponse(
        status_code=201,
        content={
            "ok": True,
            "id": enquiry_id,
            "code": code,
            "message": "Thank you. Your enquiry has been received.",
        },
    )


@app.get("/api/enquiries")
def list_enquiries(
    request: Request,
    user: dict = Depends(require_user),
    status_filter: Literal["all", "new", "contacted", "closed"] = Query(
        "all", alias="status"
    ),
    q: str = Query("", max_length=120),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, object]:
    clauses: list[str] = []
    params: list[object] = []
    if user["role"] == "customer":
        clauses.append("user_id = ?")
        params.append(user["id"])
    if status_filter != "all":
        clauses.append("status = ?")
        params.append(status_filter)

    term = q.strip()
    if term:
        escaped = (
            term.lower()
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        like = f"%{escaped}%"
        clauses.append(
            "(LOWER(code) LIKE ? ESCAPE '\\' "
            "OR LOWER(name) LIKE ? ESCAPE '\\' "
            "OR LOWER(email) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(organisation, '')) LIKE ? ESCAPE '\\' "
            "OR LOWER(COALESCE(service, '')) LIKE ? ESCAPE '\\' "
            "OR LOWER(message) LIKE ? ESCAPE '\\')"
        )
        params.extend([like] * 6)

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    with connect() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM enquiries {where}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT id, code, name, email, organisation, service, message,
                   status, created_at
            FROM enquiries
            {where}
            ORDER BY datetime(created_at) DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

    return {
        "items": [dict(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
        "query": term,
    }


@app.get("/api/summary")
def summary(user: dict = Depends(require_user)) -> dict[str, int]:
    where = "" if user["role"] != "customer" else "WHERE user_id = ?"
    params = [] if user["role"] != "customer" else [user["id"]]
    with connect() as conn:
        rows = conn.execute(
            f"SELECT status, COUNT(*) AS n FROM enquiries {where} GROUP BY status",
            params,
        ).fetchall()
    counts = {"new": 0, "contacted": 0, "closed": 0}
    for row in rows:
        counts[row["status"]] = row["n"]
    counts["total"] = sum(counts.values())
    return counts


@app.patch("/api/enquiries/{enquiry_id}")
def update_enquiry(
    enquiry_id: int,
    payload: StatusUpdate,
    request: Request,
    user: dict = Depends(require_user),
) -> dict[str, object]:
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    if user["role"] not in ("employee", "admin"):
        raise HTTPException(
            status_code=403, detail="Employees and administrators only."
        )
    with connect() as conn:
        cursor = conn.execute(
            "UPDATE enquiries SET status = ? WHERE id = ?",
            (payload.status, enquiry_id),
        )
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Enquiry not found.")
        record_activity(
            conn,
            event_type="status_updated",
            summary=f"Enquiry #{enquiry_id} marked {payload.status}",
            portal=user["role"],
            user_id=user["id"],
            actor=user.get("username") or user.get("email") or user["role"],
            role=user["role"],
            entity_type="enquiry",
            entity_id=enquiry_id,
        )
    return {"ok": True, "id": enquiry_id, "status": payload.status}


@app.delete("/api/enquiries/{enquiry_id}")
def delete_enquiry(
    enquiry_id: int,
    request: Request,
    user: dict = Depends(require_role(("admin",))),
) -> dict[str, object]:
    """Administrators can permanently remove an enquiry."""
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    with connect() as conn:
        target = conn.execute(
            "SELECT id, name, email FROM enquiries WHERE id = ?",
            (enquiry_id,),
        ).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="Enquiry not found.")
        conn.execute("DELETE FROM enquiries WHERE id = ?", (enquiry_id,))
        record_activity(
            conn,
            event_type="enquiry_deleted",
            summary=(
                f"Administrator {user.get('username') or user.get('email')} "
                f"deleted enquiry #{enquiry_id}"
            ),
            portal="admin",
            user_id=user["id"],
            actor=user.get("username") or user.get("email") or "admin",
            role="admin",
            entity_type="enquiry",
            entity_id=enquiry_id,
        )
    return {"ok": True, "id": enquiry_id}


# ---------------------------------------------------------------------------
# Auth pages
# ---------------------------------------------------------------------------


def auth_page(name: str) -> FileResponse:
    return FileResponse(PUBLIC_DIR / name, media_type="text/html")


def home_for_role(role: str) -> str:
    if role == "admin":
        return "/admin"
    if role == "employee":
        return "/dashboard/employee"
    return "/dashboard/customer"


def login_page(request: Request):
    user = get_current_user(request)
    if user:
        return RedirectResponse(
            url=home_for_role(user["role"]), status_code=302
        )
    return auth_page("login.html")


def employee_login_page(request: Request):
    user = get_current_user(request)
    if user:
        return RedirectResponse(
            url=home_for_role(user["role"]), status_code=302
        )
    return auth_page("employee-login.html")


def admin_login_page(request: Request):
    user = get_current_user(request)
    if user:
        return RedirectResponse(
            url=home_for_role(user["role"]), status_code=302
        )
    return auth_page("admin-login.html")


app.add_api_route("/login", login_page, methods=["GET"])
app.add_api_route("/employee/login", employee_login_page, methods=["GET"])
app.add_api_route("/admin/login", admin_login_page, methods=["GET"])
app.add_api_route(
    "/register", lambda: auth_page("register.html"), methods=["GET"]
)
app.add_api_route(
    "/employee/register",
    lambda: auth_page("employee-register.html"),
    methods=["GET"],
)
app.add_api_route(
    "/admin/register",
    lambda: auth_page("admin-register.html"),
    methods=["GET"],
)


@app.get("/northstar")
def northstar_business_page():
    return auth_page("northstar.html")


@app.get("/api/health")
def health_check() -> dict[str, object]:
    checks: dict[str, bool] = {}
    for key, db_path in (
        ("existing_db", DB_PATH),
        ("business_db", DATA_DIR / "northstar_business.db"),
    ):
        try:
            conn = sqlite3.connect(db_path, timeout=2)
            try:
                checks[key] = conn.execute("SELECT 1").fetchone()[0] == 1
            finally:
                conn.close()
        except sqlite3.Error:
            checks[key] = False
    return {
        "ok": all(checks.values()),
        "status": "healthy" if all(checks.values()) else "degraded",
    }


@app.get("/account/password")
def account_password_page(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(
            url="/login?next=/account/password", status_code=302
        )
    return auth_page("account-password.html")


@app.get("/change-password")
def change_password_page():
    return RedirectResponse(url="/account/password", status_code=302)


@app.get("/reset-password")
def reset_password_page():
    return auth_page("reset-password.html")


@app.get("/forgot-password")
def forgot_password_page():
    return RedirectResponse(url="/reset-password", status_code=302)


@app.get("/employee")
def employee_entry():
    return RedirectResponse(url="/employee/login", status_code=302)


@app.get("/contact")
def contact_page():
    return auth_page("contact.html")


@app.get("/about")
def about_page():
    return auth_page("about.html")


@app.get("/services")
def services_page():
    return auth_page("services.html")


@app.get("/privacy")
def privacy_page():
    return auth_page("privacy.html")


@app.get("/terms")
def terms_page():
    return auth_page("terms.html")


@app.get("/dashboard/customer")
def customer_dashboard(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(
            url="/login?next=/dashboard/customer", status_code=302
        )
    if user["role"] == "admin":
        return RedirectResponse(url="/admin", status_code=302)
    if user["role"] != "customer":
        return RedirectResponse(url="/dashboard/employee", status_code=302)
    return auth_page("customer-dashboard.html")


@app.get("/dashboard/employee")
def employee_dashboard(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(
            url="/employee/login?next=/dashboard/employee", status_code=302
        )
    if user["role"] == "customer":
        return RedirectResponse(url="/dashboard/customer", status_code=302)
    # Administrators may open the employee workspace to manage enquiries.
    return auth_page("employee-dashboard.html")


@app.get("/admin")
def admin_portal(request: Request):
    """Administrator-only control room."""
    user = get_current_user(request)
    if not user:
        return RedirectResponse(
            url="/admin/login?next=/admin", status_code=302
        )
    if user["role"] == "employee":
        return RedirectResponse(url="/dashboard/employee", status_code=302)
    if user["role"] != "admin":
        return RedirectResponse(url="/dashboard/customer", status_code=302)
    return auth_page("admin.html")


# Direct dashboard file URLs are redirected to the guarded routes so the
# static mount cannot bypass the role checks above.
@app.get("/customer-dashboard.html")
def legacy_customer_dashboard():
    return RedirectResponse(url="/dashboard/customer", status_code=302)


@app.get("/employee-dashboard.html")
def legacy_employee_dashboard():
    return RedirectResponse(url="/dashboard/employee", status_code=302)


@app.get("/admin.html")
def legacy_admin_dashboard():
    return RedirectResponse(url="/admin", status_code=302)


@app.get("/employee-login.html")
def legacy_employee_login():
    return RedirectResponse(url="/employee/login", status_code=302)


@app.get("/admin-login.html")
def legacy_admin_login():
    return RedirectResponse(url="/admin/login", status_code=302)


@app.get("/employee-register.html")
def legacy_employee_register():
    return RedirectResponse(url="/employee/register", status_code=302)


@app.get("/admin-register.html")
def legacy_admin_register():
    return RedirectResponse(url="/admin/register", status_code=302)


@app.get("/account-password.html")
def legacy_account_password():
    return RedirectResponse(url="/account/password", status_code=302)


# Real Phase 4-12 business APIs; all mutations require admin + same-origin.
from business_api import register_business_routes  # noqa: E402

register_business_routes(
    app, northstar_business, northstar_voice, require_role, same_origin
)
app.northstar_orchestrator = northstar_orchestrator


# Keep unmatched API paths as JSON. Without this, the HTML static mount below
# would answer them with the branded 404 page.
@app.api_route(
    "/api/{rest:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
def api_not_found(rest: str) -> JSONResponse:
    return JSONResponse({"detail": "Not found."}, status_code=404)


app.mount(
    "/",
    StaticFiles(directory=PUBLIC_DIR, html=True),
    name="static",
)