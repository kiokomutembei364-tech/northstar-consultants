"""Northstar Phase 4-9 minimal reliable business operating system.

Real, verified data only. This module does not contact customers, publish,
purchase, commit, accept contracts, spend, pay, or invent prospects/responses/
revenue. Persistent storage is a NEW additive SQLite database; the existing
northstar.db schema/data is untouched. No paid services are used.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import urlsplit

# ---------------------------------------------------------------------------
# Constants + safe utilities
# ---------------------------------------------------------------------------

PIPELINE = [
    "New Lead", "Researching", "Qualified", "Approved for Contact",
    "Contacted", "Interested", "Proposal", "Negotiation", "Won", "Lost",
]
CUSTOMER_STATUS = ["prospect", "active_customer", "past_customer", "inactive", "blocked"]
SERVICE_PRICING_MODELS = ["fixed", "hourly", "daily", "monthly", "retainer", "package", "custom"]
PROPOSAL_STATUSES = [
    "draft", "internal_review", "approved_to_send", "sent", "interested",
    "negotiation", "won", "lost", "expired", "withdrawn",
]
PROJECT_STATUSES = ["planned", "active", "paused", "completed", "cancelled", "blocked"]
TASK_STATUSES = ["todo", "in_progress", "blocked", "done", "cancelled"]
VERIFICATION_STATUSES = ["unverified", "observed", "verified", "inferred", "contradicted", "superseded"]
INVOICE_STATUSES = ["draft", "invoiced", "part_paid", "paid", "overdue", "cancelled", "refunded"]
CONSEQUENTIAL_ACTIONS = {
    "send_proposal", "send_outreach", "send_message", "send_email", "publish",
    "make_commitment", "accept_contract", "sign_contract", "change_contract",
    "spend_money", "make_payment", "purchase", "make_purchase", "submit_payment",
    "execute_payment", "transfer_money", "contact_customer", "contact_prospect",
    "contact_supplier", "place_call", "make_call", "schedule_call", "delete",
}
SAFE_JOB_TYPES = {
    "score_prospect", "qualify_prospect", "match_services", "prepare_draft",
    "followup_reminder", "project_reminder", "finance_report", "daily_summary",
    "evening_summary", "memory_retention", "duplicate_check",
}


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime | None = None) -> str:
    return (value or now()).isoformat(timespec="seconds")


def parse_iso(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(12)}"


def text(value: object, name: str, max_length: int = 4_000, required: bool = True) -> str:
    if value is None:
        if required:
            raise ValueError(f"{name} is required.")
        return ""
    result = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(value)).strip()
    if required and not result:
        raise ValueError(f"{name} is required.")
    if len(result) > max_length:
        raise ValueError(f"{name} exceeds {max_length} characters.")
    return result


def json_dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def json_loads(value: object, default: Any = None) -> Any:
    if value in (None, ""):
        return default
    try:
        return json.loads(str(value))
    except (ValueError, TypeError):
        return default


def payload_hash(payload: object) -> str:
    return hashlib.sha256(json_dumps(payload).encode("utf-8")).hexdigest()


def normalize_email(value: object) -> str:
    return str(value or "").strip().lower()


def normalize_phone(value: object) -> str:
    return re.sub(r"[^\d+]", "", str(value or ""))[:32]


def normalize_company(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()[:160]


def domain_for(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        host = urlsplit(raw).netloc.lower().split("@")[-1].split(":")[0]
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def require_source(source_type: object, source_reference: object, evidence: object = "") -> None:
    clean_type = text(source_type, "source_type", 80)
    clean_reference = text(source_reference, "source_reference", 500)
    if not clean_type or not clean_reference:
        raise ValueError("Verified provenance source_type + source_reference are required.")
    if evidence and len(str(evidence)) > 8_000:
        raise ValueError("evidence is too long.")


def clamp_score(value: object, default: int = 0) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(0, min(100, number))


def money_minor(value: object, name: str = "amount_minor") -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be integer minor units.")
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{name} must be integer minor units.")
    if isinstance(value, str) and not re.fullmatch(r"[0-9]+", value.strip()):
        raise ValueError(f"{name} must be integer minor units.")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be integer minor units.") from exc
    if number < 0:
        raise ValueError(f"{name} cannot be negative.")
    return number


def kill_switch_active() -> bool:
    return os.environ.get("NORTHSTAR_AI_KILL_SWITCH", "").lower() in {
        "1", "true", "yes", "on"
    } or os.environ.get("BUSINESS_AUTOMATION_KILL_SWITCH", "").lower() in {
        "1", "true", "yes", "on"
    }


def automation_enabled() -> bool:
    return os.environ.get("AUTOMATION_ENABLED", "false").lower() in {"1", "true", "yes", "on"}


# ---------------------------------------------------------------------------
# SQLite schema + backup
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS services (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT,
    verified_description TEXT NOT NULL,
    scope TEXT,
    deliverables_json TEXT NOT NULL DEFAULT '[]',
    exclusions_json TEXT NOT NULL DEFAULT '[]',
    pricing_model TEXT NOT NULL DEFAULT 'custom',
    price_minor INTEGER,
    currency TEXT NOT NULL DEFAULT 'USD',
    is_active INTEGER NOT NULL DEFAULT 0,
    delivery_capability_verified INTEGER NOT NULL DEFAULT 0,
    owner TEXT,
    target_customers TEXT,
    target_markets TEXT,
    approval_required INTEGER NOT NULL DEFAULT 1,
    source_type TEXT,
    source_reference TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS service_packages (
    id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL REFERENCES services(id),
    name TEXT NOT NULL,
    included_scope TEXT,
    price_minor INTEGER,
    currency TEXT NOT NULL DEFAULT 'USD',
    duration TEXT,
    deliverables_json TEXT NOT NULL DEFAULT '[]',
    terms TEXT,
    is_active INTEGER NOT NULL DEFAULT 0,
    verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prospects (
    id TEXT PRIMARY KEY,
    company_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    industry TEXT,
    country TEXT,
    website TEXT,
    website_domain TEXT,
    contact_details TEXT,
    public_contact_channel TEXT,
    lead_source TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_reference TEXT NOT NULL,
    source_url TEXT,
    retrieved_at TEXT NOT NULL,
    source_excerpt TEXT,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    verification_status TEXT NOT NULL DEFAULT 'unverified',
    potential_service_requirements TEXT,
    service_matches_json TEXT NOT NULL DEFAULT '[]',
    lead_score INTEGER NOT NULL DEFAULT 0,
    scoring_json TEXT NOT NULL DEFAULT '{}',
    confidence REAL NOT NULL DEFAULT 0,
    lead_stage TEXT NOT NULL DEFAULT 'New Lead',
    customer_status TEXT NOT NULL DEFAULT 'prospect',
    sales_stage TEXT NOT NULL DEFAULT 'New Lead',
    assigned_owner TEXT,
    next_action TEXT,
    recommended_next_action TEXT,
    follow_up_at TEXT,
    contact_permission_status TEXT NOT NULL DEFAULT 'not_checked',
    suppression_status INTEGER NOT NULL DEFAULT 0,
    external_id TEXT,
    duplicate_of TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    verified_at TEXT
);

CREATE TABLE IF NOT EXISTS contacts (
    id TEXT PRIMARY KEY,
    prospect_id TEXT NOT NULL REFERENCES prospects(id),
    name TEXT,
    role TEXT,
    contact_details TEXT,
    source TEXT,
    source_reference TEXT,
    verified_at TEXT,
    consent_status TEXT NOT NULL DEFAULT 'not_checked',
    permission_status TEXT NOT NULL DEFAULT 'not_checked',
    suppression_status INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS interactions (
    id TEXT PRIMARY KEY,
    prospect_id TEXT REFERENCES prospects(id),
    contact_id TEXT REFERENCES contacts(id),
    type TEXT NOT NULL,
    direction TEXT,
    summary TEXT NOT NULL,
    source TEXT,
    source_reference TEXT,
    permission_status TEXT NOT NULL DEFAULT 'not_checked',
    verified INTEGER NOT NULL DEFAULT 0,
    verified_at TEXT,
    verification_reference TEXT,
    created_at TEXT NOT NULL,
    follow_up_at TEXT
);

CREATE TABLE IF NOT EXISTS followups (
    id TEXT PRIMARY KEY,
    prospect_id TEXT REFERENCES prospects(id),
    proposal_id TEXT,
    due_at TEXT NOT NULL,
    reason TEXT,
    status TEXT NOT NULL DEFAULT 'scheduled',
    next_action TEXT,
    owner TEXT,
    reminder TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS proposals (
    id TEXT PRIMARY KEY,
    prospect_id TEXT REFERENCES prospects(id),
    contact_id TEXT REFERENCES contacts(id),
    version INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL,
    proposal_type TEXT NOT NULL DEFAULT 'service_proposal',
    verified_pricing_json TEXT NOT NULL DEFAULT '{}',
    amount_minor INTEGER,
    currency TEXT NOT NULL DEFAULT 'USD',
    scope TEXT,
    deliverables_json TEXT NOT NULL DEFAULT '[]',
    exclusions_json TEXT NOT NULL DEFAULT '[]',
    assumptions_json TEXT NOT NULL DEFAULT '[]',
    timeline TEXT,
    valid_until TEXT,
    terms TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    created_by TEXT,
    approval_id TEXT,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    source_references_json TEXT NOT NULL DEFAULT '[]',
    document_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    sent_at TEXT,
    response_at TEXT,
    response_verified INTEGER NOT NULL DEFAULT 0,
    verification_reference TEXT
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    format TEXT NOT NULL DEFAULT 'markdown',
    content TEXT NOT NULL,
    source TEXT,
    verified_fields_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'draft',
    prospect_id TEXT REFERENCES prospects(id),
    proposal_id TEXT,
    project_id TEXT,
    owner TEXT,
    approval_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    agent TEXT NOT NULL,
    action_type TEXT NOT NULL,
    exact_payload_json TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    source_links_json TEXT NOT NULL DEFAULT '[]',
    recipient_or_target TEXT,
    cost_minor INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'USD',
    risk TEXT,
    jurisdiction TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    expires_at TEXT,
    approved_by TEXT,
    approved_at TEXT,
    rejected_by TEXT,
    rejected_at TEXT,
    approval_scope TEXT,
    execution_result TEXT,
    verified_at TEXT,
    rejection_reason TEXT
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    prospect_id TEXT REFERENCES prospects(id),
    contract_reference TEXT,
    name TEXT NOT NULL,
    customer TEXT,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'planned',
    owner TEXT,
    start_date TEXT,
    end_date TEXT,
    progress INTEGER NOT NULL DEFAULT 0,
    progress_verified INTEGER NOT NULL DEFAULT 0,
    budget_minor INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'USD',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    title TEXT NOT NULL,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'todo',
    priority TEXT NOT NULL DEFAULT 'normal',
    owner TEXT,
    due_at TEXT,
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    verified_completion INTEGER NOT NULL DEFAULT 0,
    completion_evidence TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS milestones (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    name TEXT NOT NULL,
    due_at TEXT,
    status TEXT NOT NULL DEFAULT 'planned',
    verified_completion INTEGER NOT NULL DEFAULT 0,
    evidence TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contracts (
    id TEXT PRIMARY KEY,
    prospect_id TEXT REFERENCES prospects(id),
    proposal_id TEXT REFERENCES proposals(id),
    contract_reference TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    value_minor INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'USD',
    signed_at TEXT,
    verified INTEGER NOT NULL DEFAULT 0,
    verification_reference TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoices (
    id TEXT PRIMARY KEY,
    prospect_id TEXT REFERENCES prospects(id),
    project_id TEXT REFERENCES projects(id),
    customer TEXT,
    invoice_number TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    amount_minor INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'USD',
    invoiced_at TEXT,
    due_at TEXT,
    source TEXT,
    verification_reference TEXT,
    verified_invoice INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL REFERENCES invoices(id),
    amount_minor INTEGER NOT NULL,
    currency TEXT NOT NULL DEFAULT 'USD',
    received_at TEXT NOT NULL,
    source TEXT NOT NULL,
    verification_reference TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    payment_type TEXT NOT NULL DEFAULT 'payment',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS expenses (
    id TEXT PRIMARY KEY,
    amount_minor INTEGER NOT NULL,
    currency TEXT NOT NULL DEFAULT 'USD',
    incurred_at TEXT NOT NULL,
    category TEXT,
    vendor TEXT,
    project_id TEXT REFERENCES projects(id),
    source TEXT NOT NULL,
    verification_reference TEXT,
    verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL,
    run_at TEXT NOT NULL,
    repeat_seconds INTEGER,
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'scheduled',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 3,
    next_run_at TEXT NOT NULL,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    idempotency_key TEXT UNIQUE,
    correlation_id TEXT,
    agent TEXT,
    approval_id TEXT,
    locked_until TEXT
);

CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'info',
    verified INTEGER NOT NULL DEFAULT 0,
    read_at TEXT,
    entity_type TEXT,
    entity_id TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    actor TEXT,
    agent TEXT,
    action TEXT NOT NULL,
    entity_type TEXT,
    entity_id TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    verified INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS voice_calls (
    id TEXT PRIMARY KEY,
    scheduled_at TEXT,
    started_at TEXT,
    completed_at TEXT,
    provider_call_id TEXT,
    call_type TEXT NOT NULL,
    destination_alias TEXT NOT NULL DEFAULT 'me',
    status TEXT NOT NULL DEFAULT 'scheduled',
    duration_seconds INTEGER,
    estimated_cost_minor INTEGER NOT NULL DEFAULT 0,
    actual_cost_minor INTEGER,
    currency TEXT NOT NULL DEFAULT 'USD',
    error TEXT,
    idempotency_key TEXT UNIQUE,
    content_summary TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS voice_usage_monthly (
    month TEXT PRIMARY KEY,
    calls_count INTEGER NOT NULL DEFAULT 0,
    voice_minutes REAL NOT NULL DEFAULT 0,
    estimated_cost_minor INTEGER NOT NULL DEFAULT 0,
    actual_cost_minor INTEGER NOT NULL DEFAULT 0,
    llm_tokens INTEGER NOT NULL DEFAULT 0,
    llm_cost_minor INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS voice_summaries (
    id TEXT PRIMARY KEY,
    call_id TEXT NOT NULL REFERENCES voice_calls(id),
    call_type TEXT NOT NULL,
    verified_facts_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL,
    actions_proposed_json TEXT NOT NULL DEFAULT '[]',
    approvals_requested_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS voice_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    schedule_json TEXT NOT NULL DEFAULT '{}',
    timezone TEXT NOT NULL DEFAULT 'Africa/Nairobi',
    enabled INTEGER NOT NULL DEFAULT 0,
    quiet_hours_json TEXT NOT NULL DEFAULT '{}',
    caps_json TEXT NOT NULL DEFAULT '{}',
    verified_destination_alias TEXT NOT NULL DEFAULT 'me',
    kill_switch INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS webhook_events (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    event_id TEXT,
    payload_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(provider, payload_hash)
);

CREATE INDEX IF NOT EXISTS idx_prospects_stage ON prospects(lead_stage);
CREATE INDEX IF NOT EXISTS idx_prospects_score ON prospects(lead_score DESC);
CREATE INDEX IF NOT EXISTS idx_prospects_created ON prospects(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_prospects_domain ON prospects(website_domain);
CREATE INDEX IF NOT EXISTS idx_interactions_prospect ON interactions(prospect_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_proposals_prospect ON proposals(prospect_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_followups_due ON followups(due_at, status);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status, expires_at);
CREATE INDEX IF NOT EXISTS idx_jobs_due ON scheduled_jobs(status, next_run_at);
CREATE INDEX IF NOT EXISTS idx_finance_invoiced ON invoices(invoiced_at);
CREATE INDEX IF NOT EXISTS idx_payments_received ON payments(received_at);
CREATE INDEX IF NOT EXISTS idx_expenses_incurred ON expenses(incurred_at);
"""


class BusinessStore:
    """Single-process SQLite store. All rows are real supplied/verified records."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.init_db()

    def init_db(self) -> None:
        with self._lock, self.connect() as conn:
            conn.executescript(SCHEMA)
            conn.execute(
                "INSERT OR IGNORE INTO schema_migrations(version,name,applied_at) VALUES(1,'phase4-12-additive',?)",
                (iso(),),
            )
            conn.execute(
                "INSERT OR IGNORE INTO voice_settings(id,updated_at) VALUES(1,?)",
                (iso(),),
            )

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # -- audit + notifications --------------------------------------------

    def audit(
        self, action: str, *, entity_type: str = "", entity_id: str = "",
        actor: str = "user", agent: str = "Business OS",
        details: dict[str, Any] | None = None, verified: bool = False,
    ) -> None:
        serialized = json_dumps(details or {})
        if any(marker in serialized.lower() for marker in ("api_key=", "password=", "secret=", "token=", "sk-")):
            raise ValueError("Audit details appear to contain secrets.")
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO audit_log(id,created_at,actor,agent,action,entity_type,entity_id,details_json,verified)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (new_id("audit"), iso(), actor[:120], agent[:120], action[:120],
                 entity_type[:80], entity_id[:120], serialized[:10_000], int(verified)),
            )

    def notify(
        self, type_: str, title: str, message: str, *, severity: str = "info",
        verified: bool = False, entity_type: str = "", entity_id: str = "",
    ) -> dict[str, Any]:
        notification = {
            "id": new_id("notice"), "created_at": iso(), "type": type_,
            "title": title[:200], "message": message[:2_000], "severity": severity,
            "verified": verified, "entity_type": entity_type, "entity_id": entity_id,
        }
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO notifications(id,created_at,type,title,message,severity,verified,entity_type,entity_id)
                   VALUES(:id,:created_at,:type,:title,:message,:severity,:verified,:entity_type,:entity_id)""",
                {**notification, "verified": int(verified)},
            )
        return notification

    # -- services ----------------------------------------------------------

    def create_service(
        self, *, name: str, verified_description: str, category: str = "",
        scope: str = "", deliverables: list[str] | None = None,
        exclusions: list[str] | None = None, pricing_model: str = "custom",
        price_minor: int | None = None, currency: str = "USD",
        is_active: bool = False, delivery_capability_verified: bool = False,
        owner: str = "", target_customers: str = "", target_markets: str = "",
        approval_required: bool = True, source_type: str = "",
        source_reference: str = "",
    ) -> dict[str, Any]:
        name = text(name, "name", 200)
        verified_description = text(verified_description, "verified_description", 4_000)
        if pricing_model not in SERVICE_PRICING_MODELS:
            raise ValueError("Unsupported pricing_model.")
        if price_minor is not None:
            price_minor = money_minor(price_minor, "price_minor")
        if is_active and not delivery_capability_verified:
            raise ValueError("Cannot activate service without verified delivery capability.")
        if price_minor is not None and not source_type:
            raise ValueError("Real pricing source_type is required.")
        created = iso()
        service_id = new_id("service")
        currency = (currency or "USD").strip().upper()[:3] or "USD"
        with self._lock, self.connect() as conn:
            conn.execute(
                """INSERT INTO services(
                    id,name,category,verified_description,scope,deliverables_json,exclusions_json,
                    pricing_model,price_minor,currency,is_active,delivery_capability_verified,
                    owner,target_customers,target_markets,approval_required,source_type,source_reference,
                    version,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                (service_id, name, category[:120], verified_description, scope[:4_000],
                 json_dumps(deliverables or []), json_dumps(exclusions or []), pricing_model,
                 price_minor, currency, int(is_active), int(delivery_capability_verified),
                 owner[:120], target_customers[:1_000], target_markets[:1_000], int(approval_required),
                 source_type[:80], source_reference[:500], created, created),
            )
        self.audit("service_created", entity_type="service", entity_id=service_id)
        return self.get_service(service_id)

    def get_service(self, service_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM services WHERE id=?", (service_id,)).fetchone()
        if not row:
            raise KeyError("Service not found.")
        return self._service(row)

    @staticmethod
    def _service(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["deliverables"] = json_loads(result.pop("deliverables_json"), [])
        result["exclusions"] = json_loads(result.pop("exclusions_json"), [])
        result["is_active"] = bool(result["is_active"])
        result["delivery_capability_verified"] = bool(result["delivery_capability_verified"])
        result["approval_required"] = bool(result["approval_required"])
        return result

    def list_services(
        self, *, include_inactive: bool = False, verified_only: bool = False,
        active_only: bool = False,
    ) -> list[dict[str, Any]]:
        clauses = []
        if not include_inactive:
            clauses.append("is_active=1")
        if verified_only:
            clauses.append("delivery_capability_verified=1")
        if active_only:
            clauses.append("is_active=1 AND delivery_capability_verified=1")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM services" + where + " ORDER BY name").fetchall()
        return [self._service(row) for row in rows]

    def update_service(self, service_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "name", "category", "verified_description", "scope", "pricing_model",
            "price_minor", "currency", "is_active", "delivery_capability_verified",
            "owner", "target_customers", "target_markets", "approval_required",
            "source_type", "source_reference",
        }
        if "deliverables" in changes:
            changes["deliverables_json"] = json_dumps(changes.pop("deliverables"))
            allowed.add("deliverables_json")
        if "exclusions" in changes:
            changes["exclusions_json"] = json_dumps(changes.pop("exclusions"))
            allowed.add("exclusions_json")
        current = self.get_service(service_id)
        if changes.get("is_active", current["is_active"]) and not changes.get(
            "delivery_capability_verified", current["delivery_capability_verified"]
        ):
            raise ValueError("Cannot activate service without verified delivery capability.")
        if "price_minor" in changes and changes["price_minor"] is not None:
            changes["price_minor"] = money_minor(changes["price_minor"], "price_minor")
        if changes.get("pricing_model") and changes["pricing_model"] not in SERVICE_PRICING_MODELS:
            raise ValueError("Unsupported pricing_model.")
        sets = []
        params: list[Any] = []
        for key, value in changes.items():
            if key not in allowed:
                continue
            if key in {"is_active", "delivery_capability_verified", "approval_required"}:
                value = int(bool(value))
            if key == "currency":
                value = str(value).upper()[:3]
            if key == "version":
                continue
            sets.append(f"{key}=?")
            params.append(value)
        if not sets:
            return current
        sets.append("version=version+1")
        sets.append("updated_at=?")
        params.append(iso())
        params.append(service_id)
        with self.connect() as conn:
            conn.execute("UPDATE services SET " + ",".join(sets) + " WHERE id=?", params)
        return self.get_service(service_id)

    def deactivate_service(self, service_id: str) -> dict[str, Any]:
        return self.update_service(service_id, {"is_active": False})

    def create_package(
        self, service_id: str, *, name: str, included_scope: str = "",
        price_minor: int | None = None, currency: str = "USD", duration: str = "",
        deliverables: list[str] | None = None, terms: str = "",
        is_active: bool = False, verified: bool = False,
    ) -> dict[str, Any]:
        self.get_service(service_id)
        if price_minor is not None:
            price_minor = money_minor(price_minor, "price_minor")
        if is_active and not verified:
            raise ValueError("Cannot activate package without verified scope/pricing.")
        package_id = new_id("package")
        created = iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO service_packages(id,service_id,name,included_scope,price_minor,currency,
                   duration,deliverables_json,terms,is_active,verified,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (package_id, service_id, text(name, "name", 200), included_scope[:4_000],
                 price_minor, currency.upper()[:3] or "USD", duration[:120],
                 json_dumps(deliverables or []), terms[:4_000], int(is_active), int(verified), created, created),
            )
        return dict(self._package_row(package_id))

    def _package_row(self, package_id: str) -> sqlite3.Row:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM service_packages WHERE id=?", (package_id,)).fetchone()
        if not row:
            raise KeyError("Package not found.")
        return row

    # -- prospects + CRM ---------------------------------------------------

    def find_duplicate(
        self, *, company_name: str, country: str = "", website: str = "",
        contact_details: str = "", external_id: str = "",
    ) -> dict[str, Any] | None:
        normalized = normalize_company(company_name)
        domain = domain_for(website)
        email = normalize_email(contact_details) if "@" in contact_details else ""
        phone = normalize_phone(contact_details) if "@" not in contact_details else ""
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM prospects WHERE suppression_status=0").fetchall()
        for row in rows:
            if external_id and row["external_id"] == external_id:
                return dict(row)
            if domain and row["website_domain"] == domain:
                return dict(row)
            if normalized and row["normalized_name"] == normalized:
                if not country or not row["country"] or str(row["country"]).lower() == country.lower():
                    return dict(row)
            if email and email in str(row["contact_details"] or "").lower():
                return dict(row)
            if phone and phone in str(row["contact_details"] or ""):
                return dict(row)
        return None

    def create_prospect(
        self, *, company_name: str, lead_source: str, source_type: str,
        source_reference: str, source_url: str = "", industry: str = "",
        country: str = "", website: str = "", contact_details: str = "",
        public_contact_channel: str = "", potential_service_requirements: str = "",
        source_excerpt: str = "", evidence: list[str] | None = None,
        verification_status: str = "unverified", confidence: float = 0.0,
        external_id: str = "", retrieved_at: str | None = None,
        assigned_owner: str = "", contact_permission_status: str = "not_checked",
        allow_duplicate: bool = False,
    ) -> dict[str, Any]:
        company_name = text(company_name, "company_name", 200)
        require_source(source_type, source_reference)
        lead_source = text(lead_source, "lead_source", 120)
        if verification_status not in VERIFICATION_STATUSES:
            verification_status = "unverified"
        duplicate = None if allow_duplicate else self.find_duplicate(
            company_name=company_name, country=country, website=website,
            contact_details=contact_details, external_id=external_id,
        )
        if duplicate:
            return {"duplicate": True, "existing_id": duplicate["id"], "prospect": self.get_prospect(duplicate["id"])}

        prospect_id = new_id("prospect")
        created = iso()
        normalized = normalize_company(company_name)
        domain = domain_for(website)
        confidence = max(0.0, min(1.0, float(confidence or 0.0)))
        with self._lock, self.connect() as conn:
            conn.execute(
                """INSERT INTO prospects(
                    id,company_name,normalized_name,industry,country,website,website_domain,
                    contact_details,public_contact_channel,lead_source,source_type,source_reference,
                    source_url,retrieved_at,source_excerpt,evidence_json,verification_status,
                    potential_service_requirements,lead_score,scoring_json,confidence,lead_stage,
                    customer_status,sales_stage,assigned_owner,next_action,recommended_next_action,
                    contact_permission_status,suppression_status,external_id,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,'{}',?,?,?,?,?,?,?,?,0,?,?,?)""",
                (prospect_id, company_name, normalized, industry[:120], country[:100], website[:500], domain,
                 contact_details[:500], public_contact_channel[:500], lead_source, source_type[:80],
                 source_reference[:500], source_url[:500], retrieved_at or created, source_excerpt[:4_000],
                 json_dumps(evidence or []), verification_status, potential_service_requirements[:4_000],
                 confidence, "New Lead", "prospect", "New Lead", assigned_owner[:120], "Research source",
                 "Research source", contact_permission_status[:80], external_id[:200], created, created),
            )
        self.audit("prospect_created", entity_type="prospect", entity_id=prospect_id, verified=verification_status == "verified")
        return {"duplicate": False, "prospect": self.get_prospect(prospect_id)}

    def get_prospect(self, prospect_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM prospects WHERE id=?", (prospect_id,)).fetchone()
        if not row:
            raise KeyError("Prospect not found.")
        result = dict(row)
        result["evidence"] = json_loads(result.pop("evidence_json"), [])
        result["service_matches"] = json_loads(result.pop("service_matches_json"), [])
        result["scoring"] = json_loads(result.pop("scoring_json"), {})
        result["suppression_status"] = bool(result["suppression_status"])
        return result

    def list_prospects(
        self, *, lead_stage: str = "", query: str = "", country: str = "",
        industry: str = "", min_score: int = 0, limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = ["lead_score >= ?"]
        params: list[Any] = [max(0, min(100, int(min_score)))]
        if lead_stage:
            clauses.append("lead_stage=?")
            params.append(lead_stage)
        if country:
            clauses.append("lower(country)=lower(?)")
            params.append(country)
        if industry:
            clauses.append("lower(industry)=lower(?)")
            params.append(industry)
        if query:
            clauses.append("(lower(company_name) LIKE ? OR lower(website) LIKE ? OR lower(potential_service_requirements) LIKE ? OR lower(evidence_json) LIKE ?)")
            like = f"%{query.lower().replace('%','')}%"
            params.extend([like] * 4)
        where = " WHERE " + " AND ".join(clauses)
        params.append(max(1, min(int(limit), 500)))
        with self.connect() as conn:
            rows = conn.execute("SELECT id FROM prospects" + where + " ORDER BY lead_score DESC, created_at DESC LIMIT ?", params).fetchall()
        return [self.get_prospect(row["id"]) for row in rows]

    def update_prospect(self, prospect_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "company_name", "industry", "country", "website", "contact_details",
            "public_contact_channel", "potential_service_requirements", "lead_source",
            "source_reference", "source_excerpt", "evidence_json", "verification_status",
            "confidence", "assigned_owner", "next_action", "recommended_next_action",
            "follow_up_at", "contact_permission_status", "suppression_status",
            "customer_status", "lead_score", "scoring_json", "service_matches_json",
            "external_id",
        }
        safe_changes = {key: value for key, value in changes.items() if key in allowed}
        if "evidence" in changes:
            safe_changes["evidence_json"] = json_dumps(changes["evidence"])
        if "scoring" in changes:
            safe_changes["scoring_json"] = json_dumps(changes["scoring"])
        if "service_matches" in changes:
            safe_changes["service_matches_json"] = json_dumps(changes["service_matches"])
        if not safe_changes:
            return self.get_prospect(prospect_id)
        sets = [f"{key}=?" for key in safe_changes] + ["updated_at=?"]
        params = list(safe_changes.values()) + [iso(), prospect_id]
        with self.connect() as conn:
            conn.execute("UPDATE prospects SET " + ",".join(sets) + " WHERE id=?", params)
        return self.get_prospect(prospect_id)

    def set_stage(self, prospect_id: str, stage: str, *, evidence_reference: str = "", actor: str = "user") -> dict[str, Any]:
        if stage not in PIPELINE:
            raise ValueError("Unknown sales pipeline stage.")
        prospect = self.get_prospect(prospect_id)
        if stage == "Contacted":
            with self.connect() as conn:
                count = conn.execute(
                    "SELECT COUNT(*) FROM interactions WHERE prospect_id=? AND verified=1 AND permission_status IN ('approved','consented','public_permitted','verified')",
                    (prospect_id,),
                ).fetchone()[0]
            if not count:
                raise ValueError("Contacted requires verified permitted communication.")
        if stage == "Interested":
            with self.connect() as conn:
                count = conn.execute(
                    "SELECT COUNT(*) FROM interactions WHERE prospect_id=? AND verified=1 AND type='customer_response' AND direction='inbound'",
                    (prospect_id,),
                ).fetchone()[0]
            if not count:
                raise ValueError("Interested requires verified customer response.")
        if stage == "Proposal":
            with self.connect() as conn:
                count = conn.execute("SELECT COUNT(*) FROM proposals WHERE prospect_id=?", (prospect_id,)).fetchone()[0]
            if not count:
                raise ValueError("Proposal requires actual proposal.")
        if stage == "Won":
            with self.connect() as conn:
                count = conn.execute(
                    "SELECT COUNT(*) FROM contracts WHERE prospect_id=? AND verified=1 AND status IN ('signed','won','active','completed')",
                    (prospect_id,),
                ).fetchone()[0]
            if not count:
                raise ValueError("Won requires verified contract; not model inference.")
        with self.connect() as conn:
            conn.execute(
                "UPDATE prospects SET lead_stage=?, sales_stage=?, updated_at=? WHERE id=?",
                (stage, stage, iso(), prospect_id),
            )
        self.audit("stage_changed", entity_type="prospect", entity_id=prospect_id, actor=actor, details={"from": prospect["lead_stage"], "to": stage, "evidence_reference": evidence_reference})
        return self.get_prospect(prospect_id)

    def add_contact(
        self, prospect_id: str, *, name: str = "", role: str = "",
        contact_details: str = "", source: str = "", source_reference: str = "",
        verified_at: str | None = None, consent_status: str = "not_checked",
        permission_status: str = "not_checked", suppression_status: bool = False,
    ) -> dict[str, Any]:
        self.get_prospect(prospect_id)
        contact_id = new_id("contact")
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO contacts(id,prospect_id,name,role,contact_details,source,source_reference,
                   verified_at,consent_status,permission_status,suppression_status,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (contact_id, prospect_id, name[:200], role[:120], contact_details[:500], source[:120],
                 source_reference[:500], verified_at, consent_status[:80], permission_status[:80], int(suppression_status), iso()),
            )
        return {"id": contact_id, "prospect_id": prospect_id}

    def add_interaction(
        self, prospect_id: str, *, type_: str, summary: str, direction: str = "",
        contact_id: str | None = None, source: str = "", source_reference: str = "",
        permission_status: str = "not_checked", verified: bool = False,
        verification_reference: str = "", verified_at: str | None = None,
        follow_up_at: str | None = None,
    ) -> dict[str, Any]:
        self.get_prospect(prospect_id)
        interaction_id = new_id("interaction")
        created = iso()
        if verified and not verification_reference:
            raise ValueError("Verified interaction requires verification_reference.")
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO interactions(id,prospect_id,contact_id,type,direction,summary,source,source_reference,
                   permission_status,verified,verified_at,verification_reference,created_at,follow_up_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (interaction_id, prospect_id, contact_id, type_[:80], direction[:40], text(summary, "summary", 4_000),
                 source[:120], source_reference[:500], permission_status[:80], int(verified), verified_at or created if verified else None,
                 verification_reference[:500], created, follow_up_at),
            )
        return {"id": interaction_id}

    def schedule_followup(
        self, prospect_id: str, *, due_at: str, reason: str = "", next_action: str = "",
        owner: str = "", proposal_id: str | None = None, reminder: str = "",
    ) -> dict[str, Any]:
        self.get_prospect(prospect_id)
        if not parse_iso(due_at):
            raise ValueError("due_at must be ISO datetime.")
        followup_id = new_id("followup")
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO followups(id,prospect_id,proposal_id,due_at,reason,status,next_action,owner,reminder,created_at)
                   VALUES(?,?,?,?,?,'scheduled',?,?,?,?)""",
                (followup_id, prospect_id, proposal_id, due_at, reason[:500], next_action[:500], owner[:120], reminder[:500], iso()),
            )
        return {"id": followup_id}

    # -- research + qualification + scoring -------------------------------

    def match_services(self, prospect_id: str) -> list[dict[str, Any]]:
        prospect = self.get_prospect(prospect_id)
        services = self.list_services(include_inactive=True, verified_only=False, active_only=False)
        haystack = " ".join([
            prospect.get("potential_service_requirements") or "",
            prospect.get("industry") or "", prospect.get("evidence_json") if isinstance(prospect.get("evidence_json"), str) else "",
            json_dumps(prospect.get("evidence", [])), prospect.get("source_excerpt") or "",
        ]).lower()
        # Also inspect preserved raw evidence; get_prospect removes evidence_json.
        query_terms = set(re.findall(r"[a-z0-9]+", (prospect.get("potential_service_requirements") or "").lower()))
        matches: list[dict[str, Any]] = []
        for service in services:
            if not service["is_active"] or not service["delivery_capability_verified"]:
                continue
            service_terms = set(re.findall(r"[a-z0-9]+", " ".join([
                service["name"], service.get("category") or "", service.get("verified_description") or "",
                service.get("scope") or "", json_dumps(service.get("deliverables", [])),
            ]).lower()))
            overlap = sorted(term for term in query_terms if len(term) > 3 and term in service_terms)
            # Stem-free phrase checks for common procurement terms.
            phrase = service["name"].lower()
            service_need = prospect.get("potential_service_requirements") or ""
            phrase_hit = bool(service_need and (service_need.lower() in phrase or phrase in service_need.lower()))
            if overlap or phrase_hit or (service["name"].lower() in haystack):
                matches.append({
                    "service_id": service["id"], "name": service["name"],
                    "reason": "keyword/evidence match" if overlap else "service name match",
                    "matched_terms": overlap, "verified_delivery": True,
                })
        matches.sort(key=lambda match: len(match["matched_terms"]), reverse=True)
        serialized = json_dumps(matches)
        with self.connect() as conn:
            conn.execute("UPDATE prospects SET service_matches_json=?,updated_at=? WHERE id=?", (serialized, iso(), prospect_id))
        return matches

    def score_prospect(self, prospect_id: str) -> dict[str, Any]:
        prospect = self.get_prospect(prospect_id)
        evidence = prospect.get("evidence", [])
        matches = self.match_services(prospect_id)
        source_confidence = float(prospect.get("confidence") or 0.0)
        evidence_score = min(20, len(evidence) * 4 + (4 if prospect.get("source_excerpt") else 0))
        source_score = min(15, 5 + source_confidence * 10)
        fit = min(25, len(matches) * 10)
        need = 15 if prospect.get("potential_service_requirements") else 0
        verification = 10 if prospect.get("verification_status") in {"observed", "verified"} else 0
        source_quality = 5 if prospect.get("source_reference") and prospect.get("source_type") else 0
        contact = 5 if prospect.get("public_contact_channel") or prospect.get("contact_details") else 0
        components = {
            "service_fit": fit, "evidence_backed_need": need, "evidence_strength": evidence_score,
            "source_quality": source_score + source_quality, "verification": verification,
            "contact_discovery": contact,
            "timing": 0, "ability_to_pay": 0, "authority": 0, "geography": 0,
            "size": 0, "procurement_signals": 0,
        }
        total = clamp_score(sum(components.values()))
        scoring = {
            "components": components, "total": total, "scale": "0-100",
            "unknown_components_not_invented": ["timing", "ability_to_pay", "authority", "geography", "size", "procurement_signals"],
            "matches": matches, "confidence": source_confidence,
        }
        recommendation = "Human review + verify need/source/contact permission" if total >= 50 else "Gather verified evidence before outreach"
        with self.connect() as conn:
            conn.execute(
                """UPDATE prospects SET lead_score=?,scoring_json=?,recommended_next_action=?,next_action=?,
                   lead_stage=CASE WHEN lead_stage='New Lead' THEN 'Researching' ELSE lead_stage END,
                   sales_stage=CASE WHEN sales_stage='New Lead' THEN 'Researching' ELSE sales_stage END,
                   updated_at=? WHERE id=?""",
                (total, json_dumps(scoring), recommendation, recommendation, iso(), prospect_id),
            )
        return {"prospect_id": prospect_id, "lead_score": total, "scoring": scoring, "recommended_next_action": recommendation}

    def qualify_prospect(self, prospect_id: str) -> dict[str, Any]:
        prospect = self.get_prospect(prospect_id)
        scored = self.score_prospect(prospect_id)
        evidence_ok = bool(prospect.get("evidence") or prospect.get("source_excerpt") or prospect.get("source_reference"))
        source_ok = bool(prospect.get("source_type") and prospect.get("source_reference"))
        service_ok = bool(scored["scoring"]["matches"])
        need_ok = bool(prospect.get("potential_service_requirements"))
        verified_ok = prospect.get("verification_status") in {"observed", "verified"}
        checks = {
            "real_source": source_ok,
            "evidence": evidence_ok,
            "verified_business_activity": verified_ok,
            "need_identified": need_ok,
            "matches_verified_service": service_ok,
            "country_known": bool(prospect.get("country")),
            "contact_channel_found": bool(prospect.get("public_contact_channel") or prospect.get("contact_details")),
            "contact_permission_checked": prospect.get("contact_permission_status") in {"approved", "consented", "public_permitted", "verified"},
            "not_suppressed": not prospect.get("suppression_status"),
        }
        required = ["real_source", "evidence", "need_identified", "matches_verified_service", "not_suppressed"]
        qualified = all(checks[key] for key in required) and scored["lead_score"] >= 40
        if qualified:
            current = self.get_prospect(prospect_id)["lead_stage"]
            if current in {"New Lead", "Researching"}:
                with self.connect() as conn:
                    conn.execute("UPDATE prospects SET lead_stage='Qualified',sales_stage='Qualified',updated_at=? WHERE id=?", (iso(), prospect_id))
        return {"qualified": qualified, "checks": checks, "score": scored, "recommended_next_action": scored["recommended_next_action"]}

    def research_prospect(self, prospect_id: str) -> dict[str, Any]:
        prospect = self.get_prospect(prospect_id)
        facts = list(prospect.get("evidence", []))
        inferences = [] if prospect.get("verification_status") == "verified" else ["Unverified source; independent check required."]
        score = self.score_prospect(prospect_id)
        return {
            "prospect_id": prospect_id,
            "observed_facts": facts,
            "inferences": inferences,
            "unknowns": [key for key in ("industry", "country", "website", "potential_service_requirements") if not prospect.get(key)],
            "sources": [prospect.get("source_reference"), prospect.get("source_url")],
            "source_excerpt": prospect.get("source_excerpt", ""),
            "service_matches": score["scoring"]["matches"],
            "no_llm": True,
            "no_external_research_performed": True,
        }

    def import_prospects_csv(
        self, csv_text: str, *, source_reference: str, lead_source: str = "csv_import",
        source_type: str = "user_supplied", default_country: str = "",
    ) -> dict[str, Any]:
        require_source(source_type, source_reference)
        reader = csv.DictReader(io.StringIO(csv_text))
        results = {"created": 0, "duplicates": 0, "rejected": 0, "errors": []}
        for index, row in enumerate(reader, 2):
            try:
                name = text(row.get("company_name") or row.get("name"), "company_name", 200)
                source_url = (row.get("source_url") or row.get("website") or "").strip()
                created = self.create_prospect(
                    company_name=name,
                    lead_source=row.get("lead_source") or lead_source,
                    source_type=row.get("source_type") or source_type,
                    source_reference=row.get("source_reference") or source_reference,
                    source_url=source_url,
                    industry=row.get("industry") or "",
                    country=row.get("country") or default_country,
                    website=row.get("website") or source_url,
                    contact_details=row.get("contact_details") or row.get("email") or row.get("phone") or "",
                    public_contact_channel=row.get("public_contact_channel") or row.get("contact_channel") or "",
                    potential_service_requirements=row.get("potential_service_requirements") or row.get("needs") or "",
                    source_excerpt=row.get("source_excerpt") or row.get("evidence") or "",
                    evidence=[row["evidence"]] if row.get("evidence") else [],
                    verification_status="observed" if row.get("evidence") or row.get("source_excerpt") else "unverified",
                    confidence=float(row.get("confidence") or 0.0),
                    external_id=row.get("external_id") or "",
                    retrieved_at=row.get("retrieved_at") or None,
                    contact_permission_status=row.get("contact_permission_status") or "not_checked",
                )
                if created["duplicate"]:
                    results["duplicates"] += 1
                else:
                    results["created"] += 1
            except Exception as exc:
                results["rejected"] += 1
                results["errors"].append({"line": index, "error": str(exc)[:300]})
        return results

    # -- proposals + documents + approvals ---------------------------------

    def create_proposal(
        self, prospect_id: str, *, title: str, scope: str = "",
        verified_pricing: dict[str, Any] | None = None, amount_minor: int | None = None,
        currency: str = "USD", deliverables: list[str] | None = None,
        exclusions: list[str] | None = None, assumptions: list[str] | None = None,
        timeline: str = "", valid_until: str | None = None, terms: str = "",
        evidence: list[str] | None = None, source_references: list[str] | None = None,
        created_by: str = "user", proposal_type: str = "service_proposal",
        contact_id: str | None = None, service_id: str | None = None,
    ) -> dict[str, Any]:
        prospect = self.get_prospect(prospect_id)
        if amount_minor is not None:
            amount_minor = money_minor(amount_minor, "amount_minor")
        pricing = verified_pricing or {}
        if pricing.get("verified") and pricing.get("source_reference"):
            source_references = list(source_references or []) + [pricing["source_reference"]]
        if service_id:
            service = self.get_service(service_id)
            if not service["is_active"] or not service["delivery_capability_verified"]:
                raise ValueError("Only verified active services can be proposed.")
            if scope == "":
                scope = service.get("scope") or service["verified_description"]
            if deliverables is None:
                deliverables = service.get("deliverables", [])
            if exclusions is None:
                exclusions = service.get("exclusions", [])
            if amount_minor is None and service.get("price_minor") is not None:
                amount_minor = service["price_minor"]
                currency = service["currency"]
                pricing = {"verified": True, "source_reference": service.get("source_reference", ""), "pricing_model": service["pricing_model"]}
            source_references = list(source_references or []) + [service.get("source_reference") or service["id"]]
        proposal_id = new_id("proposal")
        created = iso()
        evidence = evidence or prospect.get("evidence", [])
        source_references = source_references or [prospect.get("source_reference") or prospect.get("source_url") or ""]
        source_references = [ref for ref in source_references if ref]
        if amount_minor is not None:
            pricing_has_verified_source = bool(
                pricing.get("verified")
                and (pricing.get("source_reference") or pricing.get("source_links"))
            )
            if not pricing_has_verified_source:
                raise ValueError("Verified pricing source evidence is required.")
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO proposals(
                    id,prospect_id,contact_id,version,title,proposal_type,verified_pricing_json,amount_minor,currency,
                    scope,deliverables_json,exclusions_json,assumptions_json,timeline,valid_until,terms,status,created_by,
                    evidence_json,source_references_json,created_at,updated_at)
                   VALUES(?,?,?,1,?,?,?,?,?,?,?,?,?,?,?,?,'draft',?,?,?,?,?)""",
                (proposal_id, prospect_id, contact_id, text(title, "title", 300), proposal_type[:80],
                 json_dumps(pricing), amount_minor, currency.upper()[:3] or "USD", scope[:4_000],
                 json_dumps(deliverables or []), json_dumps(exclusions or []), json_dumps(assumptions or []),
                 timeline[:1_000], valid_until, terms[:4_000], created_by[:120], json_dumps(evidence),
                 json_dumps(source_references), created, created),
            )
        document = self.render_proposal_document(proposal_id)
        with self.connect() as conn:
            conn.execute("UPDATE proposals SET document_id=? WHERE id=?", (document["id"], proposal_id))
        self.audit("proposal_draft_created", entity_type="proposal", entity_id=proposal_id)
        return self.get_proposal(proposal_id)

    def get_proposal(self, proposal_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        if not row:
            raise KeyError("Proposal not found.")
        result = dict(row)
        for db_key, out_key in (
            ("verified_pricing_json", "verified_pricing"), ("deliverables_json", "deliverables"),
            ("exclusions_json", "exclusions"), ("assumptions_json", "assumptions"),
            ("evidence_json", "evidence"), ("source_references_json", "source_references"),
        ):
            result[out_key] = json_loads(result.pop(db_key), [] if out_key not in {"verified_pricing"} else {})
        result["response_verified"] = bool(result["response_verified"])
        return result

    def list_proposals(self, *, prospect_id: str = "", status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if prospect_id:
            clauses.append("prospect_id=?")
            params.append(prospect_id)
        if status:
            clauses.append("status=?")
            params.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(max(1, min(limit, 500)))
        with self.connect() as conn:
            rows = conn.execute("SELECT id FROM proposals" + where + " ORDER BY created_at DESC LIMIT ?", params).fetchall()
        return [self.get_proposal(row["id"]) for row in rows]

    def record_proposal_response(
        self, proposal_id: str, *, verification_reference: str,
        response: str = "interested", responded_at: str | None = None,
        contact_id: str | None = None, source: str = "verified_customer",
    ) -> dict[str, Any]:
        if not verification_reference.strip():
            raise ValueError("Verified customer response requires verification_reference.")
        proposal = self.get_proposal(proposal_id)
        prospect_id = proposal.get("prospect_id")
        responded_at = responded_at or iso()
        if prospect_id:
            self.add_interaction(
                prospect_id, type_="customer_response", direction="inbound",
                summary=f"Verified customer response: {response}"[:1_000],
                contact_id=contact_id, source=source, source_reference=verification_reference,
                permission_status="approved", verified=True,
                verification_reference=verification_reference, verified_at=responded_at,
            )
        normalized_response = response.lower()
        if normalized_response in {"interested", "negotiation", "won", "lost"}:
            new_status = normalized_response
        else:
            new_status = "interested"
        with self.connect() as conn:
            conn.execute(
                """UPDATE proposals SET status=?,response_at=?,response_verified=1,verification_reference=?,updated_at=? WHERE id=?""",
                (new_status, responded_at, verification_reference[:500], iso(), proposal_id),
            )
        if prospect_id:
            current = self.get_prospect(prospect_id)["lead_stage"]
            target = "Interested" if normalized_response == "interested" else "Negotiation" if normalized_response == "negotiation" else current
            if current not in {"Won", "Lost"} and target in PIPELINE:
                # `Interested` needs verified inbound; `Negotiation` follows Interested.
                if target == "Negotiation" and current != "Interested":
                    self.set_stage(prospect_id, "Interested")
                if target in {"Interested", "Negotiation"}:
                    self.set_stage(prospect_id, target)
        return self.get_proposal(proposal_id)

    def render_proposal_document(self, proposal_id: str) -> dict[str, Any]:
        proposal = self.get_proposal(proposal_id)
        prospect = self.get_prospect(proposal["prospect_id"]) if proposal.get("prospect_id") else None
        amount = (
            f"{proposal['amount_minor'] / 100:.2f} {proposal['currency']}"
            if proposal.get("amount_minor") is not None else "To be confirmed; no verified price."
        )
        customer = prospect["company_name"] if prospect else "Customer"
        evidence = "\n".join(f"- {item}" for item in proposal.get("evidence", [])) or "- No separate evidence listed."
        sources = "\n".join(f"- {item}" for item in proposal.get("source_references", [])) or "- No source listed."
        deliverables = "\n".join(f"- {item}" for item in proposal.get("deliverables", [])) or "- Scope to be confirmed."
        exclusions = "\n".join(f"- {item}" for item in proposal.get("exclusions", [])) or "- None listed."
        assumptions = "\n".join(f"- {item}" for item in proposal.get("assumptions", [])) or "- None listed."
        content = f"""# {proposal['title']}

**Customer:** {customer}  
**Status:** Draft; not sent; no commitment made  
**Valid until:** {proposal.get('valid_until') or 'Not set'}  
**Proposed amount:** {amount}  
**Type:** {proposal['proposal_type']}

## Scope

{proposal.get('scope') or 'Scope to be confirmed.'}

## Deliverables

{deliverables}

## Exclusions

{exclusions}

## Assumptions

{assumptions}

## Timeline

{proposal.get('timeline') or 'To be confirmed.'}

## Verified pricing

{json_dumps(proposal.get('verified_pricing', {})) if proposal.get('verified_pricing') else 'No verified pricing supplied.'}

## Evidence

{evidence}

## Source references

{sources}

## Terms

{proposal.get('terms') or 'No terms committed; human legal/commercial review required.'}

---

**No proposal has been sent. No contract, commitment, price, discount, payment, or acceptance is inferred.  
All facts require verified source; unknown items remain to be confirmed.**
"""
        document_id = new_id("document")
        created = iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO documents(id,type,title,version,format,content,source,verified_fields_json,status,
                   prospect_id,proposal_id,owner,created_at,updated_at) VALUES(?,?,?,1,'markdown',?,?,'[]','draft',?,?,?,?,?)""",
                (document_id, "proposal", proposal["title"], content, "business_os.render_proposal_document",
                 proposal.get("prospect_id"), proposal_id, proposal.get("created_by") or "user", created, created),
            )
        return self.get_document(document_id)

    def get_document(self, document_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if not row:
            raise KeyError("Document not found.")
        result = dict(row)
        result["verified_fields"] = json_loads(result.pop("verified_fields_json"), [])
        return result

    def create_document(
        self, *, type_: str, title: str, content: str, source: str = "",
        verified_fields: list[str] | None = None, prospect_id: str | None = None,
        project_id: str | None = None, owner: str = "user", format_: str = "markdown",
    ) -> dict[str, Any]:
        document_id = new_id("document")
        created = iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO documents(id,type,title,version,format,content,source,verified_fields_json,status,
                   prospect_id,project_id,owner,created_at,updated_at) VALUES(?,?,?,1,?,?,?,?,'draft',?,?,?,?,?)""",
                (document_id, type_[:80], text(title, "title", 300), format_[:30], content[:50_000], source[:500],
                 json_dumps(verified_fields or []), prospect_id, project_id, owner[:120], created, created),
            )
        return self.get_document(document_id)

    def create_approval(
        self, *, agent: str, action_type: str, exact_payload: object,
        evidence: list[str] | None = None, source_links: list[str] | None = None,
        recipient_or_target: str = "", cost_minor: int = 0, currency: str = "USD",
        risk: str = "", jurisdiction: str = "", expires_at: str | None = None,
        approval_scope: str = "",
    ) -> dict[str, Any]:
        approval_id = new_id("approval")
        created = iso()
        exact_json = json_dumps(exact_payload)
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO approvals(id,created_at,updated_at,agent,action_type,exact_payload_json,payload_hash,
                   evidence_json,source_links_json,recipient_or_target,cost_minor,currency,risk,jurisdiction,status,
                   expires_at,approval_scope) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?)""",
                (approval_id, created, created, agent[:120], action_type[:100], exact_json,
                 payload_hash(exact_payload), json_dumps(evidence or []), json_dumps(source_links or []),
                 recipient_or_target[:500], max(0, int(cost_minor)), currency.upper()[:3] or "USD",
                 risk[:1_000], jurisdiction[:120], expires_at, approval_scope[:1_000]),
            )
        return self.get_approval(approval_id)

    def get_approval(self, approval_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
        if not row:
            raise KeyError("Approval not found.")
        result = dict(row)
        result["exact_payload"] = json_loads(result.pop("exact_payload_json"), {})
        result["evidence"] = json_loads(result.pop("evidence_json"), [])
        result["source_links"] = json_loads(result.pop("source_links_json"), [])
        return result

    def list_approvals(self, *, status: str = "", action_type: str = "", limit: int = 100) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if status:
            clauses.append("status=?")
            params.append(status)
        if action_type:
            clauses.append("action_type=?")
            params.append(action_type)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(max(1, min(limit, 500)))
        with self.connect() as conn:
            rows = conn.execute("SELECT id FROM approvals" + where + " ORDER BY created_at DESC LIMIT ?", params).fetchall()
        return [self.get_approval(row["id"]) for row in rows]

    def approve(
        self, approval_id: str, *, approved_by: str, approval_scope: str = "",
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        approval = self.get_approval(approval_id)
        if approval["status"] != "pending":
            raise ValueError("Only pending approvals can be approved.")
        if approval.get("expires_at") and (parse_iso(approval["expires_at"]) or now()) <= now():
            raise ValueError("Approval has expired.")
        updated = iso()
        with self.connect() as conn:
            conn.execute(
                """UPDATE approvals SET status='approved',approved_by=?,approved_at=?,approval_scope=?,
                   expires_at=COALESCE(?,expires_at),updated_at=? WHERE id=?""",
                (approved_by[:120], updated, (approval_scope or approval.get("approval_scope") or "")[:1_000], expires_at, updated, approval_id),
            )
        self.audit("approval_granted", entity_type="approval", entity_id=approval_id, actor=approved_by, verified=True)
        return self.get_approval(approval_id)

    def reject(self, approval_id: str, *, rejected_by: str, reason: str = "") -> dict[str, Any]:
        updated = iso()
        with self.connect() as conn:
            conn.execute(
                "UPDATE approvals SET status='rejected',rejected_by=?,rejected_at=?,rejection_reason=?,updated_at=? WHERE id=?",
                (rejected_by[:120], updated, reason[:1_000], updated, approval_id),
            )
        return self.get_approval(approval_id)

    def check_approval(
        self, approval_id: str, *, action_type: str, exact_payload: object,
        recipient_or_target: str = "", cost_minor: int = 0, jurisdiction: str = "",
    ) -> dict[str, Any]:
        approval = self.get_approval(approval_id)
        checks = {
            "status_approved": approval["status"] == "approved",
            "action_matches": approval["action_type"] == action_type,
            "payload_unchanged": approval["payload_hash"] == payload_hash(exact_payload),
            "recipient_matches": not recipient_or_target or approval.get("recipient_or_target") == recipient_or_target,
            "cost_within_approval": cost_minor <= int(approval.get("cost_minor") or 0),
            "not_expired": not approval.get("expires_at") or (parse_iso(approval["expires_at"]) or now()) > now(),
            "jurisdiction_matches": not jurisdiction or not approval.get("jurisdiction") or approval["jurisdiction"] == jurisdiction,
        }
        return {"allowed": all(checks.values()), "checks": checks, "approval_id": approval_id, "external_action_executed": False}

    def proposal_approval(self, proposal_id: str, *, approved_by: str = "user") -> dict[str, Any]:
        proposal = self.get_proposal(proposal_id)
        approval = self.create_approval(
            agent="Sales", action_type="send_proposal", exact_payload=proposal,
            evidence=proposal.get("evidence", []), source_links=proposal.get("source_references", []),
            recipient_or_target=proposal.get("prospect_id") or "", cost_minor=proposal.get("amount_minor") or 0,
            currency=proposal.get("currency", "USD"), risk="Commercial proposal; no commitment until verified contract.",
            approval_scope="Send exact approved proposal version; no additional commitments.",
        )
        with self.connect() as conn:
            conn.execute("UPDATE proposals SET status='internal_review',approval_id=?,updated_at=? WHERE id=?", (approval["id"], iso(), proposal_id))
        return approval

    # -- projects + finance -----------------------------------------------

    def create_project(
        self, *, name: str, prospect_id: str | None = None, customer: str = "",
        description: str = "", owner: str = "", start_date: str | None = None,
        end_date: str | None = None, budget_minor: int = 0, currency: str = "USD",
        contract_reference: str = "", contract_verified: bool = False,
        verification_reference: str = "", status: str = "planned",
    ) -> dict[str, Any]:
        if prospect_id:
            self.get_prospect(prospect_id)
        project_id = new_id("project")
        created = iso()
        budget_minor = money_minor(budget_minor, "budget_minor")
        if status not in PROJECT_STATUSES:
            raise ValueError("Unknown project status.")
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO projects(id,prospect_id,contract_reference,name,customer,description,status,owner,
                   start_date,end_date,progress,progress_verified,budget_minor,currency,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,0,0,?,?,?,?)""",
                (project_id, prospect_id, contract_reference[:200], text(name, "name", 300), customer[:300],
                 description[:4_000], status, owner[:120], start_date, end_date, budget_minor,
                 currency.upper()[:3] or "USD", created, created),
            )
            if contract_reference or contract_verified:
                conn.execute(
                    """INSERT INTO contracts(id,prospect_id,contract_reference,status,value_minor,currency,signed_at,
                       verified,verification_reference,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (new_id("contract"), prospect_id, contract_reference[:200], "signed" if contract_verified else "draft",
                     budget_minor, currency.upper()[:3] or "USD", created if contract_verified else None,
                     int(contract_verified), verification_reference[:500], created, created),
                )
        return self.get_project(project_id)

    def get_project(self, project_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if not row:
            raise KeyError("Project not found.")
        return dict(row)

    def list_projects(self, *, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if status:
            clauses.append("status=?")
            params.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(max(1, min(limit, 500)))
        with self.connect() as conn:
            rows = conn.execute("SELECT id FROM projects" + where + " ORDER BY created_at DESC LIMIT ?", params).fetchall()
        return [self.get_project(row["id"]) for row in rows]

    def update_project(self, project_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        allowed = {"name", "customer", "description", "status", "owner", "start_date", "end_date", "progress", "budget_minor", "currency", "contract_reference"}
        safe = {key: value for key, value in changes.items() if key in allowed}
        if not safe:
            return self.get_project(project_id)
        if safe.get("status") and safe["status"] not in PROJECT_STATUSES:
            raise ValueError("Unknown project status.")
        if "progress" in safe:
            safe["progress"] = max(0, min(100, int(safe["progress"])))
            # Progress shown from caller remains unverified unless progress_verified set separately.
        sets = [f"{key}=?" for key in safe] + ["updated_at=?"]
        params = list(safe.values()) + [iso(), project_id]
        with self.connect() as conn:
            conn.execute("UPDATE projects SET " + ",".join(sets) + " WHERE id=?", params)
        return self.get_project(project_id)

    def verify_project_progress(self, project_id: str, progress: int, evidence: str, verified_by: str = "user") -> dict[str, Any]:
        if not evidence:
            raise ValueError("Verified progress requires evidence.")
        progress = max(0, min(100, int(progress)))
        with self.connect() as conn:
            conn.execute(
                "UPDATE projects SET progress=?,progress_verified=1,updated_at=? WHERE id=?",
                (progress, iso(), project_id),
            )
            conn.execute(
                """INSERT INTO audit_log(id,created_at,actor,agent,action,entity_type,entity_id,details_json,verified)
                   VALUES(?,?,?,?,?,?,?,?,1)""",
                (new_id("audit"), iso(), verified_by[:120], "Project Management", "progress_verified", "project", project_id, json_dumps({"progress": progress, "evidence": evidence[:1_000]})),
            )
        return self.get_project(project_id)

    def add_task(
        self, project_id: str, *, title: str, description: str = "", owner: str = "",
        due_at: str | None = None, priority: str = "normal", depends_on: list[str] | None = None,
    ) -> dict[str, Any]:
        self.get_project(project_id)
        task_id = new_id("task")
        created = iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO tasks(id,project_id,title,description,status,priority,owner,due_at,depends_on_json,created_at,updated_at)
                   VALUES(?,?,?,?,'todo',?,?,?,?,?,?)""",
                (task_id, project_id, text(title, "title", 300), description[:4_000], priority[:40], owner[:120], due_at, json_dumps(depends_on or []), created, created),
            )
        return {"id": task_id}

    def update_task(self, task_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        allowed = {"title", "description", "status", "priority", "owner", "due_at", "verified_completion", "completion_evidence"}
        safe = {key: value for key, value in changes.items() if key in allowed}
        if safe.get("status") and safe["status"] not in TASK_STATUSES:
            raise ValueError("Unknown task status.")
        if safe.get("status") == "done" or safe.get("verified_completion"):
            raise ValueError("Use complete_task with verified completion evidence.")
        sets = [f"{key}=?" for key in safe] + ["updated_at=?"]
        params = list(safe.values()) + [iso(), task_id]
        with self.connect() as conn:
            conn.execute("UPDATE tasks SET " + ",".join(sets) + " WHERE id=?", params)
        return {"id": task_id}

    def complete_task(self, task_id: str, *, evidence: str, verified_by: str = "user") -> dict[str, Any]:
        if not evidence.strip():
            raise ValueError("Verified completion evidence is required.")
        with self.connect() as conn:
            conn.execute(
                """UPDATE tasks SET status='done',verified_completion=1,completion_evidence=?,updated_at=? WHERE id=?""",
                (evidence[:4_000], iso(), task_id),
            )
        return {"id": task_id}

    def add_milestone(self, project_id: str, *, name: str, due_at: str | None = None) -> dict[str, Any]:
        self.get_project(project_id)
        milestone_id = new_id("milestone")
        created = iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO milestones(id,project_id,name,due_at,status,created_at,updated_at) VALUES(?,?,?,?,'planned',?,?)",
                (milestone_id, project_id, text(name, "name", 300), due_at, created, created),
            )
        return {"id": milestone_id}

    def add_invoice(
        self, *, amount_minor: int, invoice_number: str, source: str,
        verification_reference: str = "", prospect_id: str | None = None,
        project_id: str | None = None, customer: str = "", currency: str = "USD",
        invoiced_at: str | None = None, due_at: str | None = None,
        status: str = "invoiced", verified_invoice: bool = False,
    ) -> dict[str, Any]:
        amount_minor = money_minor(amount_minor, "amount_minor")
        if status not in INVOICE_STATUSES:
            raise ValueError("Unknown invoice status.")
        if status != "draft" and not verified_invoice:
            raise ValueError("Non-draft invoices require verified_invoice.")
        if verified_invoice and not verification_reference:
            raise ValueError("Verified invoice requires verification_reference.")
        invoice_id = new_id("invoice")
        created = iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO invoices(id,prospect_id,project_id,customer,invoice_number,status,amount_minor,currency,
                   invoiced_at,due_at,source,verification_reference,verified_invoice,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (invoice_id, prospect_id, project_id, customer[:300], invoice_number[:120], status, amount_minor,
                 currency.upper()[:3] or "USD", invoiced_at or created, due_at, source[:500], verification_reference[:500], int(verified_invoice), created, created),
            )
        return {"id": invoice_id}

    def add_payment(
        self, invoice_id: str, *, amount_minor: int, received_at: str,
        source: str, verification_reference: str, verified: bool = False,
        payment_type: str = "payment",
    ) -> dict[str, Any]:
        amount_minor = money_minor(amount_minor, "amount_minor")
        if not verification_reference:
            raise ValueError("Payment verification_reference is required.")
        if not verified:
            raise ValueError("Only verified payments can be recorded.")
        if payment_type not in {"payment", "refund", "fee", "tax"}:
            raise ValueError("Unknown payment type.")
        payment_id = new_id("payment")
        with self.connect() as conn:
            invoice = conn.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()
            if not invoice:
                raise KeyError("Invoice not found.")
            conn.execute(
                """INSERT INTO payments(id,invoice_id,amount_minor,currency,received_at,source,verification_reference,
                   verified,payment_type,created_at) VALUES(?,?,?,?,?,?,?,1,?,?)""",
                (payment_id, invoice_id, amount_minor, invoice["currency"], received_at, source[:500], verification_reference[:500], payment_type, iso()),
            )
            paid = conn.execute(
                "SELECT COALESCE(SUM(amount_minor),0) FROM payments WHERE invoice_id=? AND verified=1 AND payment_type='payment'",
                (invoice_id,),
            ).fetchone()[0]
            refunds = conn.execute(
                "SELECT COALESCE(SUM(amount_minor),0) FROM payments WHERE invoice_id=? AND verified=1 AND payment_type='refund'",
                (invoice_id,),
            ).fetchone()[0]
            received = int(paid) - int(refunds)
            invoice_amount = int(invoice["amount_minor"])
            new_status = "paid" if received >= invoice_amount else "part_paid" if received > 0 else invoice["status"]
            conn.execute("UPDATE invoices SET status=?,updated_at=? WHERE id=?", (new_status, iso(), invoice_id))
        return {"id": payment_id}

    def add_expense(
        self, *, amount_minor: int, incurred_at: str, source: str,
        verification_reference: str = "", category: str = "", vendor: str = "",
        project_id: str | None = None, currency: str = "USD", verified: bool = False,
    ) -> dict[str, Any]:
        amount_minor = money_minor(amount_minor, "amount_minor")
        if not verified or not verification_reference:
            raise ValueError("Only verified expenses with verification_reference can be recorded.")
        expense_id = new_id("expense")
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO expenses(id,amount_minor,currency,incurred_at,category,vendor,project_id,source,
                   verification_reference,verified,created_at) VALUES(?,?,?,?,?,?,?,?,?,1,?)""",
                (expense_id, amount_minor, currency.upper()[:3] or "USD", incurred_at, category[:120], vendor[:300], project_id, source[:500], verification_reference[:500], iso()),
            )
        return {"id": expense_id}

    def finance_report(self, *, currency: str = "USD") -> dict[str, Any]:
        currency = currency.upper()[:3] or "USD"
        with self.connect() as conn:
            invoiced = conn.execute(
                """SELECT COALESCE(SUM(amount_minor),0) FROM invoices
                   WHERE verified_invoice=1 AND currency=? AND status NOT IN ('draft','cancelled')""",
                (currency,),
            ).fetchone()[0]
            received = conn.execute(
                """SELECT COALESCE(SUM(amount_minor),0) FROM payments
                   WHERE verified=1 AND payment_type='payment' AND currency=?""",
                (currency,),
            ).fetchone()[0]
            refunded = conn.execute(
                """SELECT COALESCE(SUM(amount_minor),0) FROM payments
                   WHERE verified=1 AND payment_type='refund' AND currency=?""",
                (currency,),
            ).fetchone()[0]
            expenses = conn.execute(
                "SELECT COALESCE(SUM(amount_minor),0) FROM expenses WHERE verified=1 AND currency=?",
                (currency,),
            ).fetchone()[0]
            # Outstanding = verified invoices not cancelled - verified payments + refunds.
            invoice_rows = conn.execute(
                """SELECT id,amount_minor FROM invoices WHERE verified_invoice=1 AND currency=? AND status NOT IN ('draft','cancelled')""",
                (currency,),
            ).fetchall()
            payments_by_invoice = {}
            for payment in conn.execute("SELECT invoice_id,payment_type,amount_minor FROM payments WHERE verified=1 AND currency=?", (currency,)):
                bucket = payments_by_invoice.setdefault(payment["invoice_id"], {"payment": 0, "refund": 0})
                if payment["payment_type"] == "refund":
                    bucket["refund"] += int(payment["amount_minor"])
                elif payment["payment_type"] == "payment":
                    bucket["payment"] += int(payment["amount_minor"])
            outstanding = sum(
                max(0, int(row["amount_minor"]) - payments_by_invoice.get(row["id"], {}).get("payment", 0) + payments_by_invoice.get(row["id"], {}).get("refund", 0))
                for row in invoice_rows
            )
        actual_revenue = int(received) - int(refunded)
        verified_expenses = int(expenses)
        return {
            "currency": currency,
            "money_actually_received_minor": actual_revenue,
            "invoiced_minor": int(invoiced),
            "outstanding_minor": int(outstanding),
            "verified_expenses_minor": verified_expenses,
            "net_profit_minor": actual_revenue - verified_expenses,
            "projected_pipeline_minor": self.projected_pipeline(currency=currency)["projected_value_minor"],
            "projected_is_not_revenue": True,
            "forecast_is_not_revenue": True,
            "integer_minor_units": True,
            "verified_records_only": True,
        }

    def projected_pipeline(self, *, currency: str = "USD") -> dict[str, Any]:
        currency = currency.upper()[:3] or "USD"
        with self.connect() as conn:
            proposal_value = conn.execute(
                """SELECT COALESCE(SUM(amount_minor),0) FROM proposals
                   WHERE amount_minor IS NOT NULL AND currency=? AND status IN ('draft','internal_review','approved_to_send','sent','interested','negotiation')""",
                (currency,),
            ).fetchone()[0]
        return {"projected_value_minor": int(proposal_value), "currency": currency, "not_money_received": True}

    def record_verified_contract(
        self, prospect_id: str, *, contract_reference: str,
        verification_reference: str, value_minor: int = 0, currency: str = "USD",
        proposal_id: str | None = None, signed_at: str | None = None,
    ) -> dict[str, Any]:
        self.get_prospect(prospect_id)
        if not contract_reference.strip() or not verification_reference.strip():
            raise ValueError("Verified contract requires contract_reference + verification_reference.")
        value_minor = money_minor(value_minor, "value_minor")
        contract_id = new_id("contract")
        created = iso()
        signed_at = signed_at or created
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO contracts(id,prospect_id,proposal_id,contract_reference,status,value_minor,currency,
                   signed_at,verified,verification_reference,created_at,updated_at) VALUES(?,?,?,?,'signed',?,?,?,1,?,?,?)""",
                (contract_id, prospect_id, proposal_id, contract_reference[:200], value_minor,
                 currency.upper()[:3] or "USD", signed_at, verification_reference[:500], created, created),
            )
            if proposal_id:
                conn.execute("UPDATE proposals SET status='won',updated_at=? WHERE id=?", (created, proposal_id))
        self.set_stage(prospect_id, "Won", evidence_reference=verification_reference, actor="verified_contract")
        return {"id": contract_id, "prospect_id": prospect_id, "verified": True, "status": "signed"}

    def contracts_won(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM contracts WHERE verified=1 AND status IN ('signed','won','active','completed') ORDER BY created_at DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    # -- safe scheduled automation -----------------------------------------

    def schedule_job(
        self, *, job_type: str, run_at: str, payload: dict[str, Any] | None = None,
        agent: str = "Business Automation", repeat_seconds: int | None = None,
        max_retries: int = 3, idempotency_key: str | None = None,
        correlation_id: str | None = None, approval_id: str | None = None,
    ) -> dict[str, Any]:
        if job_type not in SAFE_JOB_TYPES:
            raise ValueError("Job type is not an allowed safe internal automation.")
        if job_type in CONSEQUENTIAL_ACTIONS:
            raise ValueError("Consequential actions cannot be scheduled.")
        if kill_switch_active():
            raise ValueError("Kill switch is active.")
        parsed_run_at = parse_iso(run_at)
        if not parsed_run_at:
            raise ValueError("run_at must be ISO datetime.")
        run_at = parsed_run_at.astimezone(timezone.utc).replace(microsecond=0).isoformat(timespec="seconds")
        repeat_seconds = max(1, int(repeat_seconds)) if repeat_seconds else None
        max_retries = max(0, min(int(max_retries), 5))
        key = idempotency_key or payload_hash({"job_type": job_type, "run_at": run_at, "payload": payload or {}})
        created = iso()
        with self.connect() as conn:
            existing = conn.execute("SELECT * FROM scheduled_jobs WHERE idempotency_key=?", (key,)).fetchone()
            if existing:
                return dict(existing)
            job_id = new_id("job")
            conn.execute(
                """INSERT INTO scheduled_jobs(id,job_type,run_at,repeat_seconds,payload_json,status,attempts,max_retries,
                   next_run_at,created_at,updated_at,idempotency_key,correlation_id,agent,approval_id)
                   VALUES(?,?,?,?,?,'scheduled',0,?,?,?,?,?,?,?,?)""",
                (job_id, job_type, run_at, repeat_seconds, json_dumps(payload or {}), max_retries, run_at, created, created, key[:240], correlation_id or secrets.token_hex(12), agent[:120], approval_id),
            )
        return self.get_job(job_id)

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM scheduled_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise KeyError("Job not found.")
        result = dict(row)
        result["payload"] = json_loads(result.pop("payload_json"), {})
        return result

    def list_jobs(self, *, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if status:
            clauses.append("status=?")
            params.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(max(1, min(limit, 500)))
        with self.connect() as conn:
            rows = conn.execute("SELECT id FROM scheduled_jobs" + where + " ORDER BY next_run_at LIMIT ?", params).fetchall()
        return [self.get_job(row["id"]) for row in rows]

    def run_due_jobs(self, *, limit: int = 50) -> list[dict[str, Any]]:
        if kill_switch_active():
            return [{"skipped": "kill_switch"}]
        now_iso = iso()
        locked_until = iso(now() + timedelta(minutes=5))
        claimed: list[sqlite3.Row] = []
        with self._lock, self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM scheduled_jobs WHERE status='scheduled' AND next_run_at <= ?
                   ORDER BY next_run_at LIMIT ?""",
                (now_iso, max(1, min(limit, 500))),
            ).fetchall()
            for row in rows:
                changed = conn.execute(
                    """UPDATE scheduled_jobs SET status='running',locked_until=?,updated_at=?
                       WHERE id=? AND status='scheduled'""",
                    (locked_until, now_iso, row["id"]),
                ).rowcount
                if changed:
                    claimed.append(row)
        results: list[dict[str, Any]] = []
        for row in claimed:
            job_id = row["id"]
            job_type = row["job_type"]
            payload = json_loads(row["payload_json"], {})
            try:
                output = self._run_safe_job(job_type, payload)
                completed = iso()
                repeat_seconds = row["repeat_seconds"]
                if repeat_seconds:
                    next_run = iso(now() + timedelta(seconds=int(repeat_seconds)))
                    with self.connect() as conn:
                        conn.execute(
                            """UPDATE scheduled_jobs SET status='scheduled',next_run_at=?,attempts=0,last_error=NULL,
                               locked_until=NULL,updated_at=? WHERE id=?""",
                            (next_run, completed, job_id),
                        )
                else:
                    with self.connect() as conn:
                        conn.execute(
                            """UPDATE scheduled_jobs SET status='completed',locked_until=NULL,last_error=NULL,updated_at=? WHERE id=?""",
                            (completed, job_id),
                        )
                results.append({"id": job_id, "job_type": job_type, "ok": True, "output": output})
            except Exception as exc:
                attempts = int(row["attempts"]) + 1
                max_retries = int(row["max_retries"])
                safe_error = type(exc).__name__ + ": " + str(exc)[:300]
                retry = attempts <= max_retries
                next_run = iso(now() + timedelta(seconds=min(300, 5 * (2 ** attempts)))) if retry else None
                with self.connect() as conn:
                    conn.execute(
                        """UPDATE scheduled_jobs SET status=?,attempts=?,last_error=?,next_run_at=?,locked_until=NULL,updated_at=? WHERE id=?""",
                        ("scheduled" if retry else "failed", attempts, safe_error[:500], next_run or iso(), iso(), job_id),
                    )
                results.append({"id": job_id, "job_type": job_type, "ok": False, "retry": retry, "error": safe_error[:300]})
        return results

    def _run_safe_job(self, job_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        prospect_id = payload.get("prospect_id", "")
        if job_type == "score_prospect":
            return self.score_prospect(text(prospect_id, "prospect_id"))
        if job_type == "qualify_prospect":
            return self.qualify_prospect(text(prospect_id, "prospect_id"))
        if job_type == "match_services":
            return {"matches": self.match_services(text(prospect_id, "prospect_id"))}
        if job_type == "prepare_draft":
            prospect = self.get_prospect(text(prospect_id, "prospect_id"))
            title = payload.get("title") or f"Verified procurement review for {prospect['company_name']}"
            proposal = self.create_proposal(
                prospect_id, title=title, scope=payload.get("scope", ""),
                evidence=prospect.get("evidence", []), source_references=[prospect.get("source_reference", "")],
                created_by="Scheduled preparation; human review required",
            )
            return {"proposal_id": proposal["id"], "status": "draft", "sent": False}
        if job_type == "followup_reminder":
            followups_due = payload.get("prospect_id")
            if followups_due:
                followups_due = [self.get_prospect(followups_due)]
            reminder = self.notify("followup_reminder", "Verified follow-up due", "Review verified CRM follow-up; no message has been sent.", entity_type="prospect", entity_id=payload.get("prospect_id", ""), verified=True)
            return {"notification_id": reminder["id"], "external_contact": False}
        if job_type == "project_reminder":
            reminder = self.notify("project_reminder", "Project review due", "Review verified projects/deadlines; no external commitments made.", entity_type="project", entity_id=payload.get("project_id", ""), verified=True)
            return {"notification_id": reminder["id"]}
        if job_type in {"finance_report", "daily_summary", "evening_summary"}:
            report = self.dashboard()
            reminder = self.notify(job_type, job_type.replace("_", " ").title(), "Verified internal summary prepared; no external message sent.", verified=True)
            return {"report": report, "notification_id": reminder["id"]}
        if job_type == "memory_retention":
            return {"skipped": "Phase3 memory retention called separately; no hidden deletion."}
        if job_type == "duplicate_check":
            return {"note": "Deduplication occurs on intake; no records changed."}
        raise ValueError("Unknown safe job.")

    # -- dashboard + voice summaries ---------------------------------------

    def dashboard(self) -> dict[str, Any]:
        with self.connect() as conn:
            total_prospects = conn.execute("SELECT COUNT(*) FROM prospects").fetchone()[0]
            new_today = conn.execute("SELECT COUNT(*) FROM prospects WHERE substr(created_at,1,10)=substr(?,1,10)", (iso(),)).fetchone()[0]
            qualified = conn.execute("SELECT COUNT(*) FROM prospects WHERE lead_stage='Qualified'").fetchone()[0]
            contacted = conn.execute("SELECT COUNT(*) FROM prospects WHERE lead_stage='Contacted'").fetchone()[0]
            interested = conn.execute("SELECT COUNT(*) FROM prospects WHERE lead_stage='Interested'").fetchone()[0]
            proposal_count = conn.execute("SELECT COUNT(*) FROM proposals").fetchone()[0]
            active_proposals = conn.execute("SELECT COUNT(*) FROM proposals WHERE status NOT IN ('lost','withdrawn','expired','won')").fetchone()[0]
            contracts_won = conn.execute("SELECT COUNT(*) FROM contracts WHERE verified=1 AND status IN ('signed','won','active','completed')").fetchone()[0]
            pending_approvals = conn.execute("SELECT COUNT(*) FROM approvals WHERE status='pending'").fetchone()[0]
            proposals_awaiting_approval = conn.execute("SELECT COUNT(*) FROM proposals p WHERE p.status='internal_review' AND NOT EXISTS (SELECT 1 FROM approvals a WHERE a.id=p.approval_id AND a.status='approved')").fetchone()[0]
            overdue_tasks = conn.execute("SELECT COUNT(*) FROM tasks WHERE status NOT IN ('done','cancelled') AND due_at IS NOT NULL AND due_at < ?", (iso(),)).fetchone()[0]
            active_projects = conn.execute("SELECT COUNT(*) FROM projects WHERE status='active'").fetchone()[0]
            responses_today = conn.execute("SELECT COUNT(*) FROM interactions WHERE type='customer_response' AND verified=1 AND substr(created_at,1,10)=substr(?,1,10)", (iso(),)).fetchone()[0]
            notifications_unread = conn.execute("SELECT COUNT(*) FROM notifications WHERE read_at IS NULL").fetchone()[0]
            scheduled_jobs = conn.execute("SELECT COUNT(*) FROM scheduled_jobs WHERE status='scheduled'").fetchone()[0]
            failed_jobs = conn.execute("SELECT COUNT(*) FROM scheduled_jobs WHERE status='failed'").fetchone()[0]
            verified_services = conn.execute("SELECT COUNT(*) FROM services WHERE is_active=1 AND delivery_capability_verified=1").fetchone()[0]
        finance = self.finance_report()
        return {
            "new_leads": new_today, "new_leads_total": total_prospects,
            "researching": self._stage_count("Researching"), "qualified_prospects": qualified,
            "qualified": qualified, "approved_for_contact": self._stage_count("Approved for Contact"),
            "contacted_companies": contacted, "contacted": contacted,
            "interested": interested, "customer_responses": responses_today,
            "active_proposals": active_proposals, "proposals": proposal_count,
            "proposals_awaiting_approval": proposals_awaiting_approval + pending_approvals,
            "pending_approvals": pending_approvals, "proposal_ready": proposal_count,
            "contracts_won": contracts_won, "won": self._stage_count("Won"),
            "money_actually_received": finance["money_actually_received_minor"],
            "actual_revenue": finance["money_actually_received_minor"],
            "revenue": finance["money_actually_received_minor"],
            "invoiced": finance["invoiced_minor"], "outstanding_payments": finance["outstanding_minor"],
            "expenses": finance["verified_expenses_minor"], "profit": finance["net_profit_minor"],
            "projected_pipeline": finance["projected_pipeline_minor"],
            "projected_revenue_is_not_actual": True,
            "project_progress": self._average_project_progress(), "projects": active_projects,
            "overdue_tasks": overdue_tasks, "notifications": notifications_unread,
            "scheduled_jobs": scheduled_jobs, "failed_jobs": failed_jobs,
            "agent_activity": len(self.memory_events(limit=50)) if hasattr(self, "memory_events") else 0,
            "verified_services": verified_services, "pipeline": self.pipeline(),
        }

    def _stage_count(self, stage: str) -> int:
        with self.connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM prospects WHERE lead_stage=?", (stage,)).fetchone()[0]

    def _average_project_progress(self) -> int:
        with self.connect() as conn:
            value = conn.execute("SELECT AVG(progress) FROM projects WHERE status NOT IN ('cancelled')").fetchone()[0]
        return int(round(value or 0))

    def pipeline(self) -> list[dict[str, Any]]:
        counts = {stage: 0 for stage in PIPELINE}
        with self.connect() as conn:
            rows = conn.execute("SELECT lead_stage,COUNT(*) AS n FROM prospects GROUP BY lead_stage").fetchall()
        for row in rows:
            if row["lead_stage"] in counts:
                counts[row["lead_stage"]] = row["n"]
        return [{"stage": stage, "count": counts[stage]} for stage in PIPELINE]

    def recommend_focus(self) -> list[str]:
        data = self.dashboard()
        focus = []
        if data["proposals_awaiting_approval"]:
            focus.append(f"Review {data['proposals_awaiting_approval']} verified pending approval/proposal item(s).")
        if data["interested"]:
            focus.append(f"Follow up with {data['interested']} verified interested prospect(s); no unapproved outreach.")
        if data["new_leads_total"] and not data["qualified_prospects"]:
            focus.append("Research and qualify real sourced leads against verified services.")
        if data["overdue_tasks"]:
            focus.append(f"Clear {data['overdue_tasks']} overdue verified project task(s).")
        if data["outstanding_payments"]:
            focus.append("Reconcile verified outstanding invoices; no payment has been made.")
        if not focus:
            focus.append("Add real sourced prospects and verified service capacity; no invented opportunities.")
        return focus[:5]

    def backup(self, destination: Path | str) -> Path:
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            target = sqlite3.connect(destination)
            try:
                conn.backup(target)
            finally:
                target.close()
        return destination
