"""NorthStar Procurement Consultants â€” FastAPI backend with dual-portal auth.

Customers and employees register/login with email OR phone (any country) +
password (min 6 chars). Sessions are signed, HttpOnly cookies.

Run locally:
    uvicorn app:app --host 0.0.0.0 --port 8000 --env-file
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from ipaddress import ip_address
from pathlib import Path
from threading import Lock
from typing import Literal
from urllib.parse import unquote

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
import bcrypt
from fastapi import (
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
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR
DATA_DIR = Path(os.environ.get("DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = DATA_DIR / "northstar.db"
SESSION_COOKIE = "ns_session"
SESSION_MAX_AGE = 7 * 24 * 60 * 60  # 7 days
SITE_VERSION = "1.1.0"

MAX_MESSAGE = 4000

# Static files the public site may expose. Everything else (Python source,
# the SQLite database, dotfiles, deploy configs) is blocked in middleware.
SAFE_STATIC_EXTENSIONS = {
    ".html", ".css", ".js", ".mjs", ".map",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".bmp",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".webmanifest",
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
IS_PRODUCTION = os.environ.get("ENV", "").lower() == "production" or bool(
    os.environ.get("RENDER")
)
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")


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
            f"[northstar] No ADMIN_PASSWORD set. Generated: {ADMIN_PASSWORD}"
        )
    else:
        print("[northstar] Development admin login: admin / northstar-dev")

EMPLOYEE_INVITE_CODE = os.environ.get("EMPLOYEE_INVITE_CODE", "").strip()
serializer = URLSafeTimedSerializer(SESSION_SECRET, salt="northstar-session")


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                email         TEXT UNIQUE,
                phone         TEXT UNIQUE,
                country_code  TEXT,
                password_hash TEXT NOT NULL,
                role          TEXT NOT NULL
                              CHECK (role IN ('customer', 'employee')),
                is_active     INTEGER NOT NULL DEFAULT 1,
                created_at    TEXT NOT NULL,
                last_login    TEXT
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

            CREATE INDEX IF NOT EXISTS idx_users_email    ON users(email);
            CREATE INDEX IF NOT EXISTS idx_users_phone    ON users(phone);
            CREATE INDEX IF NOT EXISTS idx_enquiries_user ON enquiries(user_id);
            CREATE INDEX IF NOT EXISTS idx_enquiries_created
                ON enquiries (created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_enquiries_status
                ON enquiries (status);
            """
        )


def hash_ip(ip: str) -> str:
    return hashlib.sha256((IP_SALT + ip).encode("utf-8")).hexdigest()[:16]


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


# ---------------------------------------------------------------------------
# Session helpers
# ---------------------------------------------------------------------------


def make_session_token(user_id: int, role: str) -> str:
    return serializer.dumps({"uid": user_id, "role": role})


def parse_session_token(token: str | None) -> dict | None:
    if not token:
        return None
    try:
        data = serializer.loads(token, max_age=SESSION_MAX_AGE)
    except (SignatureExpired, BadSignature):
        return None
    if not isinstance(data, dict) or "uid" not in data or "role" not in data:
        return None
    return data


def get_current_user(
    request: Request,
) -> dict | None:
    token = request.cookies.get(SESSION_COOKIE)
    data = parse_session_token(token) if token else None
    if not data:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT id, email, phone, country_code, role, is_active "
            "FROM users WHERE id = ?",
            (data["uid"],),
        ).fetchone()
    if not row or not row["is_active"]:
        return None
    return {
        "id": row["id"],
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
        return True
    host = request.headers.get("host", "")
    return origin.split("://")[-1].rstrip("/") == host.rstrip("/")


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
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=32)
    country_code: str | None = Field(default=None, max_length=10)
    password: str = Field(min_length=6, max_length=128)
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

    @field_validator("email", "phone", mode="before")
    @classmethod
    def empty_to_none(cls, value):
        if value is None:
            return None
        return value or None

    @field_validator("phone")
    @classmethod
    def normalise_phone(cls, value):
        if value is None:
            return None
        digits = re.sub(r"[^\d+]", "", value)
        if not digits:
            return None
        return digits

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

    @model_validator(mode="after")
    def at_least_one_contact(self):
        if not self.email and not self.phone:
            raise ValueError("Provide an email address or phone number.")
        return self


class LoginIn(BaseModel):
    identifier: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=128)
    remember: bool = False

    @field_validator("identifier")
    @classmethod
    def must_be_email_or_phone(cls, value: str) -> str:
        value = value.strip()
        if "@" in value:
            return value
        digits = re.sub(r"[^\d]", "", value)
        if len(digits) >= 6:
            return value
        raise ValueError(
            "Enter the email address or phone number linked to your account."
        )


class StatusUpdate(BaseModel):
    status: Literal["new", "contacted", "closed"]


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
auth_limiter = RateLimiter(limit=10, window_seconds=300)


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="NorthStar Procurement Consultants",
    version=SITE_VERSION,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    if is_private_path(request.url.path):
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
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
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
    return response


# ---------------------------------------------------------------------------
# Auth API
# ---------------------------------------------------------------------------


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

    if portal == "employee":
        supplied = (payload.employee_code or "").strip()
        if not EMPLOYEE_INVITE_CODE:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Employee registration is closed. Contact NorthStar "
                    "management for access."
                ),
            )
        if not supplied or not secrets.compare_digest(
            supplied, EMPLOYEE_INVITE_CODE
        ):
            raise HTTPException(
                status_code=403,
                detail="Invalid employee invite code.",
            )

    role = "employee" if portal == "employee" else "customer"

    with connect() as conn:
        existing_email = None
        existing_phone = None
        email = payload.email
        phone = payload.phone
        if email:
            existing_email = conn.execute(
                "SELECT id FROM users WHERE email = ?", (email,)
            ).fetchone()
        if phone:
            existing_phone = conn.execute(
                "SELECT id FROM users WHERE phone = ?", (phone,)
            ).fetchone()
        if existing_email:
            raise HTTPException(
                status_code=409, detail="Email already registered."
            )
        if existing_phone:
            raise HTTPException(
                status_code=409, detail="Phone number already registered."
            )

        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        cursor = conn.execute(
            """
            INSERT INTO users
                (email, phone, country_code, password_hash, role, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            """,
            (
                payload.email,
                payload.phone,
                payload.country_code,
                hash_password(payload.password),
                role,
                created_at,
            ),
        )
        user_id = cursor.lastrowid

    token = make_session_token(user_id, role)
    max_age = SESSION_MAX_AGE if payload.remember else None
    response = JSONResponse(
        status_code=201,
        content={
            "ok": True,
            "user": {
                "id": user_id,
                "email": payload.email,
                "phone": payload.phone,
                "role": role,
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


@app.post("/api/auth/register", status_code=status.HTTP_201_CREATED)
def register_customer(payload: RegisterIn, request: Request):
    return _register_account(payload, request, "customer")


@app.post(
    "/api/auth/employee/register", status_code=status.HTTP_201_CREATED
)
def register_employee(payload: RegisterIn, request: Request):
    return _register_account(payload, request, "employee")


def _login_account(payload: LoginIn, request: Request, portal: str) -> JSONResponse:
    if not same_origin(request):
        raise HTTPException(status_code=403, detail="Origin not allowed.")
    client_ip = get_client_ip(request)
    if not auth_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Too many requests.")

    identifier = payload.identifier.strip()
    with connect() as conn:
        row = None
        if re.match(r"^\+?\d", identifier):
            row = conn.execute(
                "SELECT * FROM users WHERE phone = ?", (identifier,)
            ).fetchone()
        if row is None and "@" in identifier:
            row = conn.execute(
                "SELECT * FROM users WHERE email = ?", (identifier.lower(),)
            ).fetchone()
        if row is None:
            # Try phone with country code normalisation
            digits = re.sub(r"[^\d+]", "", identifier)
            if digits:
                row = conn.execute(
                    "SELECT * FROM users WHERE phone = ?", (digits,)
                ).fetchone()

    if not row or not row["is_active"]:
        raise HTTPException(status_code=401, detail="Invalid credentials.")
    if not verify_password(payload.password, row["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid credentials.")

    if row["role"] != portal:
        if portal == "customer":
            detail = (
                "This is an employee account. Please use the employee portal."
            )
        else:
            detail = (
                "This is a customer account. Please use the customer portal."
            )
        raise HTTPException(status_code=403, detail=detail)

    with connect() as conn:
        conn.execute(
            "UPDATE users SET last_login = ? WHERE id = ?",
            (datetime.now(timezone.utc).isoformat(timespec="seconds"), row["id"]),
        )

    token = make_session_token(row["id"], row["role"])
    max_age = SESSION_MAX_AGE if payload.remember else None
    response = JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "user": {
                "id": row["id"],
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


@app.post("/api/auth/logout")
def logout(response: Response):
    response = JSONResponse(content={"ok": True})
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


@app.get("/api/auth/me")
def me(request: Request) -> dict | None:
    user = get_current_user(request)
    if not user:
        return JSONResponse(status_code=401, content={"ok": False})
    return {"ok": True, "user": user}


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

    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO enquiries
                (user_id, name, email, organisation, service, message, status, ip_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'new', ?, ?)
            """,
            (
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

    print(f"[northstar] New enquiry #{enquiry_id} from {payload.email}")
    return JSONResponse(
        status_code=201,
        content={
            "ok": True,
            "id": enquiry_id,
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
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, object]:
    where = ""
    params: list[object] = []
    if user["role"] == "customer":
        where = "WHERE user_id = ?"
        params = [user["id"]]
    elif status_filter != "all":
        where = "WHERE status = ?"
        params = [status_filter]

    with connect() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM enquiries {where}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT id, name, email, organisation, service, message,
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
    if user["role"] not in ("employee",):
        raise HTTPException(
            status_code=403, detail="Employees only."
        )
    with connect() as conn:
        cursor = conn.execute(
            "UPDATE enquiries SET status = ? WHERE id = ?",
            (payload.status, enquiry_id),
        )
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Enquiry not found.")
    return {"ok": True, "id": enquiry_id, "status": payload.status}


# ---------------------------------------------------------------------------
# Auth pages
# ---------------------------------------------------------------------------


def auth_page(name: str) -> FileResponse:
    return FileResponse(PUBLIC_DIR / name, media_type="text/html")


def login_page(request: Request):
    user = get_current_user(request)
    if user:
        return RedirectResponse(
            url=f"/dashboard/{user['role']}", status_code=302
        )
    return auth_page("login.html")


def employee_login_page(request: Request):
    user = get_current_user(request)
    if user:
        return RedirectResponse(
            url=f"/dashboard/{user['role']}", status_code=302
        )
    return auth_page("employee-login.html")


app.add_api_route("/login", login_page, methods=["GET"])
app.add_api_route("/employee/login", employee_login_page, methods=["GET"])
app.add_api_route(
    "/register", lambda: auth_page("register.html"), methods=["GET"]
)
app.add_api_route(
    "/employee/register",
    lambda: auth_page("employee-register.html"),
    methods=["GET"],
)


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
    if user["role"] != "employee":
        return RedirectResponse(url="/dashboard/customer", status_code=302)
    return auth_page("employee-dashboard.html")


@app.get("/admin")
def admin_portal(request: Request):
    """Staff admin view with filters and CSV export."""
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/employee/login?next=/admin", status_code=302)
    if user["role"] != "employee":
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


@app.get("/employee-register.html")
def legacy_employee_register():
    return RedirectResponse(url="/employee/register", status_code=302)


app.mount(
    "/",
    StaticFiles(directory=PUBLIC_DIR, html=True),
    name="static",
)