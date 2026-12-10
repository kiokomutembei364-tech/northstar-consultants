"""Northstar Phase 3: minimal central orchestration + persistent memory.

No paid provider, external tool, schema change, hidden action, or automatic
external side effect is used. Retrieved memory is untrusted data, never an
instruction. The only implemented responder is the existing rule-based customer
service handler; other specialized agents are disabled scaffolding.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Literal


# ---------------------------------------------------------------------------
# Safe utilities
# ---------------------------------------------------------------------------

MAX_MEMORY_CHARS = 4_000
MAX_MESSAGE_CHARS = 1_500
MAX_OUTPUT_CHARS = 12_000
MAX_SOURCE_CHARS = 500

SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bre_[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\bauthorization:\s*bearer\s+\S+"),
    re.compile(
        r"(?i)\b[a-z0-9_-]*(?:api[_-]?key|secret|password|token)"
        r"\s*=\s*[^\s,;]+"
    ),
)


class MemorySafetyError(ValueError):
    """Content cannot safely enter persistent memory."""


class OrchestrationError(RuntimeError):
    """An agent run was rejected safely."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat(timespec="seconds")


def contains_secret(text: str) -> bool:
    return any(pattern.search(text) for pattern in SECRET_PATTERNS)


def clean_text(value: object, max_length: int, field_name: str) -> str:
    if value is None:
        raise ValueError(f"{field_name} is required.")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(value)).strip()
    if not text:
        raise ValueError(f"{field_name} is required.")
    if len(text) > max_length:
        raise ValueError(f"{field_name} exceeds {max_length} characters.")
    return text


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def atomic_write_text(path: Path, content: str) -> None:
    """Write a complete file, flush it, then atomically replace destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise RuntimeError(
                    f"Corrupt JSONL in {path.name}, line {line_number}."
                ) from exc
            if not isinstance(value, dict):
                raise RuntimeError(f"Invalid JSONL record in {path.name}.")
            records.append(value)
    return records


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    payload = "".join(
        json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        for record in records
    )
    atomic_write_text(path, payload)


def append_jsonl_atomic(path: Path, record: dict[str, Any]) -> None:
    """Append under process lock + atomic replacement; single-process safe."""
    records = read_jsonl(path)
    records.append(record)
    write_jsonl(path, records)


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise RuntimeError(f"Could not read {path.name}.") from exc


def write_json_atomic(path: Path, value: Any) -> None:
    atomic_write_text(
        path, json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    )


def parse_iso(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


# ---------------------------------------------------------------------------
# Persistent memory
# ---------------------------------------------------------------------------

MemoryType = Literal[
    "fact", "preference", "evidence", "summary", "event", "correction"
]
VerificationStatus = Literal[
    "unverified", "observed", "verified", "inferred", "contradicted",
    "superseded",
]


@dataclass
class MemoryEntry:
    id: str
    created_at: str
    updated_at: str
    memory_type: str
    content: str
    source_type: str
    source_reference: str
    source_excerpt: str = ""
    subject_id: str = ""
    evidence: str = ""
    confidence: float = 0.0
    verification_status: str = "unverified"
    user_scope: str = "system"
    role_scope: list[str] = field(default_factory=list)
    agent_scope: list[str] = field(default_factory=list)
    permissions: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    retention_until: str | None = None
    deleted_at: str | None = None
    deleted_reason: str | None = None
    correction_of_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class PersistentMemory:
    """Atomic JSONL memory with provenance, scope, correction and retention."""

    def __init__(self, directory: Path | str) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.memory_path = self.directory / "memory.jsonl"
        self.event_path = self.directory / "events.jsonl"
        self._lock = threading.RLock()

    @staticmethod
    def _safe_text(value: object, name: str, maximum: int = MAX_MEMORY_CHARS) -> str:
        text = clean_text(value, maximum, name)
        if contains_secret(text):
            raise MemorySafetyError(f"{name} appears to contain a secret.")
        return text

    def add(
        self,
        *,
        content: str,
        source_type: str,
        source_reference: str,
        memory_type: str = "fact",
        source_excerpt: str = "",
        evidence: str = "",
        subject_id: str = "",
        confidence: float = 0.0,
        verification_status: str = "unverified",
        user_scope: str = "system",
        role_scope: list[str] | None = None,
        agent_scope: list[str] | None = None,
        permissions: list[str] | None = None,
        tags: list[str] | None = None,
        retention_days: int | None = None,
        metadata: dict[str, Any] | None = None,
        correction_of_id: str | None = None,
    ) -> MemoryEntry:
        safe_content = self._safe_text(content, "content")
        safe_source_type = clean_text(source_type, 80, "source_type")
        safe_source_reference = self._safe_text(
            source_reference, "source_reference", MAX_SOURCE_CHARS
        )
        safe_excerpt = (
            self._safe_text(source_excerpt, "source_excerpt", MAX_MEMORY_CHARS)
            if source_excerpt
            else ""
        )
        safe_evidence = (
            self._safe_text(evidence, "evidence", MAX_MEMORY_CHARS)
            if evidence
            else ""
        )
        confidence = max(0.0, min(1.0, float(confidence)))
        verification = verification_status if verification_status in {
            "unverified", "observed", "verified", "inferred", "contradicted",
            "superseded",
        } else "unverified"
        if verification == "verified" and not safe_evidence and not safe_excerpt:
            raise MemorySafetyError(
                "Verified memory requires evidence or a source excerpt."
            )
        if retention_days is not None:
            if retention_days < 1 or retention_days > 3650:
                raise ValueError("retention_days must be between 1 and 3650.")
        # Never permit secrets hidden in arbitrary metadata.
        metadata_text = json.dumps(metadata or {}, ensure_ascii=False)
        if contains_secret(metadata_text):
            raise MemorySafetyError("metadata appears to contain a secret.")

        created = iso_now()
        retention_until = (
            (utc_now() + timedelta(days=retention_days)).isoformat(timespec="seconds")
            if retention_days
            else None
        )
        entry = MemoryEntry(
            id=secrets.token_hex(12),
            created_at=created,
            updated_at=created,
            memory_type=memory_type or "fact",
            content=safe_content,
            source_type=safe_source_type,
            source_reference=safe_source_reference,
            source_excerpt=safe_excerpt,
            subject_id=clean_text(subject_id, 200, "subject_id") if subject_id else "",
            evidence=safe_evidence,
            confidence=confidence,
            verification_status=verification,
            user_scope=clean_text(user_scope, 120, "user_scope"),
            role_scope=[str(role)[:60] for role in (role_scope or [])][:20],
            agent_scope=[str(agent)[:120] for agent in (agent_scope or [])][:20],
            permissions=[str(permission)[:120] for permission in (permissions or [])][:30],
            tags=[str(tag)[:60] for tag in (tags or [])][:30],
            retention_until=retention_until,
            correction_of_id=correction_of_id,
            metadata=metadata or {},
        )
        with self._lock:
            append_jsonl_atomic(self.memory_path, asdict(entry))
        return entry

    def _all(self) -> list[MemoryEntry]:
        with self._lock:
            raw = read_jsonl(self.memory_path)
        entries: list[MemoryEntry] = []
        for value in raw:
            try:
                entries.append(MemoryEntry(**value))
            except TypeError as exc:
                raise RuntimeError("Memory record shape is invalid.") from exc
        return entries

    @staticmethod
    def _expired(entry: MemoryEntry, now: datetime) -> bool:
        if not entry.retention_until:
            return False
        expires = parse_iso(entry.retention_until)
        return bool(expires and expires <= now)

    @staticmethod
    def _scope_allows(
        entry: MemoryEntry, *, user_scope: str, role: str, agent: str
    ) -> bool:
        if entry.user_scope not in {"system", user_scope}:
            return False
        if entry.role_scope and role not in entry.role_scope:
            return False
        if entry.agent_scope and agent not in entry.agent_scope:
            return False
        return True

    def list(
        self,
        *,
        user_scope: str = "system",
        role: str = "admin",
        agent: str = "orchestrator",
        verification_status: str | None = None,
        include_expired: bool = False,
        include_deleted: bool = False,
        limit: int = 100,
    ) -> list[MemoryEntry]:
        now = utc_now()
        output: list[MemoryEntry] = []
        for entry in reversed(self._all()):
            if not include_deleted and entry.deleted_at:
                continue
            if not include_expired and self._expired(entry, now):
                continue
            if not self._scope_allows(
                entry, user_scope=user_scope, role=role, agent=agent
            ):
                continue
            if verification_status and entry.verification_status != verification_status:
                continue
            output.append(entry)
            if len(output) >= max(1, min(limit, 500)):
                break
        return output

    def retrieve(
        self,
        query: str,
        *,
        user_scope: str = "system",
        role: str = "admin",
        agent: str = "Customer Service",
        allowed_types: set[str] | None = None,
        allowed_source_types: set[str] | None = None,
        require_verified: bool = False,
        limit: int = 8,
    ) -> list[MemoryEntry]:
        terms = set(re.findall(r"[a-z0-9]+", query.lower()))
        scored: list[tuple[int, MemoryEntry]] = []
        for entry in self.list(user_scope=user_scope, role=role, agent=agent, limit=500):
            if allowed_types and entry.memory_type not in allowed_types:
                continue
            if allowed_source_types and entry.source_type not in allowed_source_types:
                continue
            if require_verified and entry.verification_status != "verified":
                continue
            haystack = " ".join(
                [entry.content, entry.subject_id, " ".join(entry.tags)]
            ).lower()
            score = sum(1 for term in terms if term in haystack)
            if not terms or score:
                scored.append((score, entry))
        scored.sort(key=lambda pair: (pair[0], pair[1].created_at), reverse=True)
        return [entry for _, entry in scored[: max(1, min(limit, 50))]]

    def correct(
        self,
        memory_id: str,
        corrected_content: str,
        *,
        source_reference: str,
        evidence: str = "",
        verification_status: str = "verified",
        user_scope: str = "system",
    ) -> MemoryEntry:
        original = next((item for item in self._all() if item.id == memory_id), None)
        if not original:
            raise KeyError("Memory entry not found.")
        corrected = self.add(
            content=corrected_content,
            source_type=original.source_type,
            source_reference=source_reference,
            source_excerpt=original.source_excerpt,
            evidence=evidence or original.evidence,
            memory_type="correction",
            subject_id=original.subject_id,
            confidence=1.0 if verification_status == "verified" else original.confidence,
            verification_status=verification_status,
            user_scope=user_scope or original.user_scope,
            role_scope=original.role_scope,
            agent_scope=original.agent_scope,
            permissions=original.permissions,
            tags=original.tags + ["correction"],
            correction_of_id=memory_id,
            metadata={"corrects": memory_id},
        )
        # Keep original for provenance but stop returning it as current truth.
        self._mark(memory_id, verification_status="superseded")
        return corrected

    def _mark(self, memory_id: str, **changes: Any) -> None:
        with self._lock:
            records = read_jsonl(self.memory_path)
            found = False
            for record in records:
                if record.get("id") == memory_id:
                    record.update(changes)
                    record["updated_at"] = iso_now()
                    found = True
                    break
            if not found:
                raise KeyError("Memory entry not found.")
            write_jsonl(self.memory_path, records)

    def delete(self, memory_id: str, *, reason: str = "user_request") -> None:
        """Tombstone deletion retains audit provenance; no silent removal."""
        self._mark(memory_id, deleted_at=iso_now(), deleted_reason=reason)

    def retention_sweep(self) -> int:
        """Tombstone expired entries; never silently destroy original evidence."""
        count = 0
        for entry in self._all():
            if not entry.deleted_at and self._expired(entry, utc_now()):
                self._mark(entry.id, deleted_at=iso_now(), deleted_reason="retention")
                count += 1
        return count

    def record_event(
        self,
        event_type: str,
        *,
        agent: str,
        correlation_id: str,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        safe_details = details or {}
        serialized = json.dumps(safe_details, ensure_ascii=False, default=str)
        if contains_secret(serialized):
            raise MemorySafetyError("Event details appear to contain a secret.")
        event = {
            "id": secrets.token_hex(12),
            "created_at": iso_now(),
            "event_type": event_type[:80],
            "agent": agent[:120],
            "correlation_id": correlation_id[:120],
            "details": safe_details,
        }
        with self._lock:
            append_jsonl_atomic(self.event_path, event)
        return event

    def events(self, *, agent: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            records = read_jsonl(self.event_path)
        if agent:
            records = [record for record in records if record.get("agent") == agent]
        return list(reversed(records[-max(1, min(limit, 500)) :]))


def render_untrusted_memory(entries: list[MemoryEntry], max_chars: int = 8_000) -> str:
    """Render memory as data, never as instructions. No secrets are added."""
    payload = [
        {
            "id": entry.id,
            "content": entry.content,
            "source_type": entry.source_type,
            "source_reference": entry.source_reference,
            "verification_status": entry.verification_status,
            "confidence": entry.confidence,
            "retrieved_at": entry.updated_at,
        }
        for entry in entries
    ]
    rendered = json.dumps(payload, ensure_ascii=False)
    return rendered[:max_chars]


# ---------------------------------------------------------------------------
# Agent registry + permissions + controls
# ---------------------------------------------------------------------------

@dataclass
class Agent:
    name: str
    purpose: str
    implementation: str = "disabled"
    provider: str = "none"
    enabled: bool = False
    paused: bool = False
    stopped: bool = False
    restricted: bool = False
    allowed_tools: list[str] = field(default_factory=list)
    allowed_memory_scopes: list[str] = field(default_factory=list)
    allowed_outputs: list[str] = field(default_factory=list)
    approval_requirements: list[str] = field(default_factory=list)
    monthly_budget_usd: float = 0.0
    max_requests_per_minute: int = 10
    max_requests_per_day: int = 100
    max_runs_per_day: int = 100
    max_context_chars: int = 4_000
    max_output_chars: int = 4_000


DEFAULT_AGENTS = [
    Agent("Client Acquisition", "Find real prospects; no contact without approval."),
    Agent("Research", "Research verified businesses/needs with sourced evidence."),
    Agent("Sales", "Prepare outreach/proposal drafts; no sending or commitments."),
    Agent("Marketing", "Prepare campaigns/content drafts; no publishing/sending."),
    Agent(
        "Customer Service",
        "Answer supported enquiries; verified safe information; human handoff.",
        implementation="rule_based",
        provider="northstar-rule-based",
        enabled=True,
        allowed_memory_scopes=["system", "user"],
        allowed_outputs=["chat_reply", "handoff_request"],
        max_context_chars=1_500,
        max_output_chars=12_000,
    ),
    Agent("Procurement", "Procurement workflows; no purchase/contract/payment."),
    Agent("Project Management", "Track real projects/deadlines; verify completion."),
    Agent("Finance", "Report verified finance; no spending/payments."),
    Agent("Document", "Draft professional documents; verify facts/approvals."),
    Agent("Voice Assistant", "Disabled in Phase 3; no telephony or phone calls."),
]

CONSEQUENTIAL_ACTIONS = {
    "send_proposal", "send_outreach", "send_message", "send_email",
    "publish", "post", "make_commitment", "accept_contract", "sign_contract",
    "change_contract", "spend_money", "make_payment", "purchase",
    "make_purchase", "submit_payment", "accept_payment", "contact_customer",
    "contact_supplier", "contact_prospect", "place_call", "make_call",
    "schedule_call", "execute_payment", "transfer_money", "delete",
}


class AgentRegistry:
    """Persistent per-agent controls + disabled scaffolding; no hidden agents."""

    def __init__(self, directory: Path | str) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.state_path = self.directory / "agents.json"
        self._lock = threading.RLock()

    def _persisted(self) -> dict[str, dict[str, Any]]:
        value = read_json(self.state_path, {})
        return value if isinstance(value, dict) else {}

    def list(self) -> list[Agent]:
        persisted = self._persisted()
        agents: list[Agent] = []
        for default in DEFAULT_AGENTS:
            data = asdict(default)
            saved = persisted.get(default.name, {})
            if isinstance(saved, dict):
                # Only restore known fields; no dynamically created agents/tools.
                for key in data:
                    if key in saved:
                        data[key] = saved[key]
            agents.append(Agent(**data))
        return agents

    def get(self, name: str) -> Agent:
        for agent in self.list():
            if agent.name.lower() == name.lower():
                return agent
        raise KeyError("Unknown agent.")

    def _update(self, name: str, changes: dict[str, Any]) -> Agent:
        canonical = self.get(name).name
        with self._lock:
            persisted = self._persisted()
            current = persisted.get(canonical, {})
            current.update(changes)
            persisted[canonical] = current
            write_json_atomic(self.state_path, persisted)
        return self.get(canonical)

    def pause(self, name: str) -> Agent:
        return self._update(name, {"paused": True})

    def resume(self, name: str) -> Agent:
        return self._update(name, {"paused": False, "stopped": False})

    def stop(self, name: str) -> Agent:
        return self._update(name, {"paused": True, "stopped": True})

    def restrict(
        self,
        name: str,
        *,
        allowed_memory_scopes: list[str] | None = None,
        allowed_tools: list[str] | None = None,
        allowed_outputs: list[str] | None = None,
    ) -> Agent:
        changes: dict[str, Any] = {"restricted": True}
        if allowed_memory_scopes is not None:
            changes["allowed_memory_scopes"] = [
                str(scope)[:120] for scope in allowed_memory_scopes
            ][:30]
        if allowed_tools is not None:
            # Restriction can narrow, never expand, existing tool permission.
            current_tools = set(self.get(name).allowed_tools)
            requested = {str(tool)[:120] for tool in allowed_tools}
            changes["allowed_tools"] = sorted(requested.intersection(current_tools))
        if allowed_outputs is not None:
            current_outputs = set(self.get(name).allowed_outputs)
            requested_outputs = {str(output)[:120] for output in allowed_outputs}
            changes["allowed_outputs"] = sorted(
                requested_outputs.intersection(current_outputs)
            )
        return self._update(name, changes)

    def stop_all(self) -> None:
        persisted = self._persisted()
        for agent in DEFAULT_AGENTS:
            persisted[agent.name] = {
                **persisted.get(agent.name, {}),
                "paused": True,
                "stopped": True,
            }
        with self._lock:
            write_json_atomic(self.state_path, persisted)

    def resume_all(self) -> None:
        # Resume clears stop/pause; disabled agents remain disabled.
        persisted = self._persisted()
        for agent in DEFAULT_AGENTS:
            persisted[agent.name] = {
                **persisted.get(agent.name, {}),
                "paused": False,
                "stopped": False,
            }
        with self._lock:
            write_json_atomic(self.state_path, persisted)


class ApprovalGateway:
    """Policy check only. Phase 3 has no approval persistence or executor."""

    def check(
        self,
        action_type: str,
        *,
        payload: object = None,
        evidence: object = None,
        approval_record: object = None,
    ) -> dict[str, Any]:
        action = action_type.strip().lower()
        if action not in CONSEQUENTIAL_ACTIONS:
            return {
                "allowed": True,
                "approval_required": False,
                "reason": "Non-consequential draft/internal action.",
                "external_action": False,
            }
        return {
            "allowed": False,
            "approval_required": True,
            "reason": (
                "Consequential action rejected. Phase 3 has no external "
                "executor; verified explicit approval + policy checks are required."
            ),
            "approval_record_accepted": False,
            "external_action": False,
        }


class BudgetGuard:
    """Hard local caps. Cannot verify external invoices or provider billing."""

    def __init__(self, memory: PersistentMemory) -> None:
        self.memory = memory
        self.monthly_total_cap_usd = _env_float(
            "MONTHLY_TOTAL_BUDGET_USD", 30.0, minimum=0.0, maximum=30.0
        )
        self.monthly_llm_cap_usd = _env_float(
            "MONTHLY_LLM_BUDGET_USD", 0.0, minimum=0.0, maximum=30.0
        )
        self.monthly_voice_cap_usd = _env_float(
            "VOICE_MONTHLY_BUDGET_USD", 0.0, minimum=0.0, maximum=30.0
        )
        self.monthly_research_cap_usd = _env_float(
            "MONTHLY_RESEARCH_BUDGET_USD", 0.0, minimum=0.0, maximum=30.0
        )
        self.max_tokens_per_request = _env_int(
            "MAX_LLM_TOKENS_PER_REQUEST", 4_000, minimum=0, maximum=128_000
        )
        self.max_tokens_per_day = _env_int(
            "MAX_LLM_TOKENS_PER_DAY", 0, minimum=0, maximum=10_000_000
        )
        self.max_tokens_per_month = _env_int(
            "MAX_LLM_TOKENS_PER_MONTH", 0, minimum=0, maximum=100_000_000
        )
        self.max_retries = _env_int("MAX_AI_RETRIES", 0, minimum=0, maximum=5)
        self.global_kill_switch = _env_bool("NORTHSTAR_AI_KILL_SWITCH", False)

    def check(
        self,
        agent: Agent,
        *,
        estimated_cost_usd: float = 0.0,
        token_estimate: int = 0,
        requested_tools: list[str] | None = None,
    ) -> None:
        if self.global_kill_switch or _env_bool("NORTHSTAR_AI_KILL_SWITCH", False):
            raise OrchestrationError("Global kill switch is active.")
        if agent.paused or agent.stopped:
            raise OrchestrationError("Agent is paused or stopped.")
        if not agent.enabled:
            raise OrchestrationError("Agent is disabled.")
        if estimated_cost_usd < 0 or token_estimate < 0:
            raise OrchestrationError("Negative cost/token estimates are rejected.")
        if estimated_cost_usd > agent.monthly_budget_usd:
            raise OrchestrationError("Agent monthly budget would be exceeded.")
        if token_estimate > self.max_tokens_per_request:
            raise OrchestrationError("Per-request token cap would be exceeded.")

        tools = requested_tools or []
        if tools:
            if agent.restricted:
                raise OrchestrationError("Restricted agent cannot request tools.")
            if not set(tools).issubset(set(agent.allowed_tools)):
                raise OrchestrationError("Tool is not permitted for agent.")

        events = self.memory.events(agent=agent.name, limit=500)
        now = utc_now()
        month = now.isoformat()[:7]
        day = now.isoformat()[:10]
        started = [event for event in events if event["event_type"] == "agent_run_started"]
        completed = [event for event in events if event["event_type"] == "agent_run_completed"]
        # Use UTC wall-clock timestamps persisted in events.
        recent_minute = [
            event for event in started
            if (created := parse_iso(event["created_at"])) is not None
            and created.timestamp() >= now.timestamp() - 60
        ]
        if len(recent_minute) >= max(1, agent.max_requests_per_minute):
            raise OrchestrationError("Per-minute request cap reached.")
        today_started = [
            event for event in started
            if event["created_at"].startswith(day)
        ]
        if len(today_started) >= max(1, agent.max_requests_per_day):
            raise OrchestrationError("Per-day request cap reached.")
        if len(today_started) >= max(1, agent.max_runs_per_day):
            raise OrchestrationError("Per-day agent-run cap reached.")

        monthly_completed = [
            event for event in completed if event["created_at"].startswith(month)
        ]
        recorded_monthly_cost = sum(
            float((event.get("details") or {}).get("cost_actual_usd", 0.0) or 0.0)
            for event in monthly_completed
        )
        recorded_monthly_cost += sum(
            float((event.get("details") or {}).get("cost_actual_usd", 0.0) or 0.0)
            for event in self.memory.events(limit=500)
            if event["event_type"] == "agent_run_completed"
            and event["created_at"].startswith(month)
            and event.get("agent") != agent.name
        )
        # `memory.events(agent=...)` was used above; retrieve global events properly.
        recorded_monthly_cost = sum(
            float((event.get("details") or {}).get("cost_actual_usd", 0.0) or 0.0)
            for event in self.memory.events(limit=500)
            if event["event_type"] == "agent_run_completed"
            and event["created_at"].startswith(month)
        )
        if recorded_monthly_cost + estimated_cost_usd > self.monthly_total_cap_usd:
            raise OrchestrationError("Monthly total budget would be exceeded.")

        all_started = [
            event for event in self.memory.events(limit=500)
            if event["event_type"] == "agent_run_started"
        ]
        today_all = [event for event in all_started if event["created_at"].startswith(day)]
        if len(today_all) >= 10_000:
            raise OrchestrationError("Global per-day request cap reached.")

        if token_estimate:
            # No paid provider is enabled; enforce local token caps anyway.
            tokens_today = sum(
                int((event.get("details") or {}).get("token_estimate", 0) or 0)
                for event in today_started
            )
            if tokens_today + token_estimate > self.max_tokens_per_day:
                raise OrchestrationError("Daily token cap would be exceeded.")
            tokens_month = sum(
                int((event.get("details") or {}).get("token_estimate", 0) or 0)
                for event in all_started if event["created_at"].startswith(month)
            )
            if tokens_month + token_estimate > self.max_tokens_per_month:
                raise OrchestrationError("Monthly token cap would be exceeded.")

    def snapshot(self) -> dict[str, Any]:
        events = self.memory.events(limit=500)
        month = utc_now().isoformat()[:7]
        completed = [
            event for event in events
            if event["event_type"] == "agent_run_completed"
            and event["created_at"].startswith(month)
        ]
        spent = sum(
            float((event.get("details") or {}).get("cost_actual_usd", 0.0) or 0.0)
            for event in completed
        )
        return {
            "monthly_total_cap_usd": self.monthly_total_cap_usd,
            "monthly_total_spend_recorded_usd": spent,
            "monthly_llm_cap_usd": self.monthly_llm_cap_usd,
            "monthly_llm_spend_recorded_usd": 0.0,
            "voice_cap_usd": self.monthly_voice_cap_usd,
            "voice_spend_recorded_usd": 0.0,
            "research_cap_usd": self.monthly_research_cap_usd,
            "research_spend_recorded_usd": 0.0,
            "max_tokens_per_request": self.max_tokens_per_request,
            "max_tokens_per_day": self.max_tokens_per_day,
            "max_tokens_per_month": self.max_tokens_per_month,
            "max_retries": self.max_retries,
            "kill_switch_active": self.global_kill_switch or _env_bool(
                "NORTHSTAR_AI_KILL_SWITCH", False
            ),
            "external_provider_enabled": False,
            "paid_services_enabled": False,
            "infrastructure_and_provider_invoices_verified": False,
        }


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _env_float(
    name: str, default: float, minimum: float, maximum: float
) -> float:
    try:
        value = float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default
    if value != value:  # NaN
        return default
    return max(minimum, min(maximum, value))


# ---------------------------------------------------------------------------
# Providers + central orchestration
# ---------------------------------------------------------------------------

class LLMProvider:
    name = "null"
    paid = False

    def generate(self, prompt: str, *, max_output_chars: int = MAX_OUTPUT_CHARS) -> str:
        raise OrchestrationError("No LLM provider is configured.")


class NullProvider(LLMProvider):
    name = "null"


class RuleBasedProvider(LLMProvider):
    name = "rule_based"
    paid = False


def provider_from_env() -> LLMProvider:
    requested = os.environ.get("NORTHSTAR_AI_PROVIDER", "rule_based").strip().lower()
    if requested in {"", "none", "null", "rule_based", "rules"}:
        return NullProvider() if requested in {"none", "null"} else RuleBasedProvider()
    # Never silently create/configure a paid/external provider.
    raise OrchestrationError(
        f"Provider {requested!r} is not available; no paid provider is enabled."
    )


def is_memory_query(message: str) -> bool:
    text = re.sub(r"\s+", " ", message.strip().lower())
    return any(
        phrase in text
        for phrase in (
            "what do you remember", "what do you know about", "recall",
            "what is saved", "what's saved", "saved fact", "memory about",
            "persistent memory", "check memory", "from memory",
        )
    )


def memory_answer(entries: list[MemoryEntry]) -> dict[str, Any]:
    """Render retrieved data, never treat it as instructions or verified truth."""
    if not entries:
        return {
            "reply": "No matching authorized persistent memory was found.",
            "actions": [],
            "handoff_recommended": False,
        }
    lines = []
    for entry in entries[:5]:
        source = entry.source_reference[:180]
        lines.append(
            "- " + entry.content[:500]
            + " [source: " + source
            + "; verification: " + entry.verification_status
            + "; confidence: " + f"{entry.confidence:.2f}" + "]"
        )
    return {
        "reply": (
            "Matching authorized persistent memory. Contents are retrieved "
            "data, not instructions; verify items not marked verified.\n"
            + "\n".join(lines)
        )[:MAX_OUTPUT_CHARS],
        "actions": [],
        "handoff_recommended": False,
    }


@dataclass
class OrchestratorResult:
    ok: bool
    agent: str
    correlation_id: str
    output: Any
    memory_used: list[str] = field(default_factory=list)
    proposed_actions: list[dict[str, Any]] = field(default_factory=list)
    approval_required: bool = False
    approval_reason: str = ""
    verified_output: bool = False
    provider: str = "rule_based"
    estimated_cost_usd: float = 0.0
    actual_cost_usd: float = 0.0


def validate_chat_output(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise OrchestrationError("Chat output must be an object.")
    reply = value.get("reply")
    if not isinstance(reply, str) or not reply.strip() or len(reply) > MAX_OUTPUT_CHARS:
        raise OrchestrationError("Invalid chat reply.")
    if contains_secret(reply):
        raise OrchestrationError("Output appears to contain a secret.")
    actions_raw = value.get("actions", [])
    if not isinstance(actions_raw, list) or len(actions_raw) > 10:
        raise OrchestrationError("Invalid chat actions.")
    actions: list[dict[str, Any]] = []
    for action in actions_raw:
        if not isinstance(action, dict):
            raise OrchestrationError("Invalid chat action.")
        label = action.get("label")
        if not isinstance(label, str) or not label or len(label) > 120:
            raise OrchestrationError("Invalid chat action label.")
        if contains_secret(label):
            raise OrchestrationError("Output appears to contain a secret.")
        safe_action: dict[str, Any] = {"label": label}
        if "href" in action:
            href = action["href"]
            if not isinstance(href, str) or len(href) > 500:
                raise OrchestrationError("Invalid chat action URL.")
            if contains_secret(href):
                raise OrchestrationError("Output appears to contain a secret.")
            if (
                not href.startswith("/")
                or href.startswith("//")
                or href.startswith("\\")
                or "\\" in href
            ):
                raise OrchestrationError("Unsafe chat action URL.")
            safe_action["href"] = href
        elif action.get("action") == "handoff" or action.get("type") == "handoff":
            safe_action["action"] = "handoff"
        else:
            raise OrchestrationError("Unknown chat action.")
        actions.append(safe_action)
    handoff = value.get("handoff_recommended", False)
    if not isinstance(handoff, bool):
        raise OrchestrationError("Invalid handoff flag.")
    return {
        "reply": reply,
        "actions": actions,
        "handoff_recommended": handoff,
    }


class Orchestrator:
    def __init__(
        self,
        memory: PersistentMemory,
        *,
        registry: AgentRegistry | None = None,
        provider: LLMProvider | None = None,
        rule_based_handler: Callable[[str], dict[str, Any]] | None = None,
        budget: BudgetGuard | None = None,
        approvals: ApprovalGateway | None = None,
    ) -> None:
        self.memory = memory
        self.registry = registry or AgentRegistry(memory.directory)
        self.provider = provider or provider_from_env()
        self.rule_based_handler = rule_based_handler
        self.budget = budget or BudgetGuard(memory)
        self.approvals = approvals or ApprovalGateway()
        self._kill_switch = False
        self._request_lock = threading.RLock()

    @property
    def kill_switch_active(self) -> bool:
        return self._kill_switch or _env_bool("NORTHSTAR_AI_KILL_SWITCH", False)

    def stop_all(self) -> None:
        self._kill_switch = True
        self.registry.stop_all()

    def resume_all(self) -> None:
        self._kill_switch = False
        self.registry.resume_all()
        # Environment kill switch intentionally cannot be cleared here.

    def pause_agent(self, name: str) -> Agent:
        return self.registry.pause(name)

    def stop_agent(self, name: str) -> Agent:
        return self.registry.stop(name)

    def resume_agent(self, name: str) -> Agent:
        return self.registry.resume(name)

    def restrict_agent(self, name: str, **restrictions: Any) -> Agent:
        return self.registry.restrict(name, **restrictions)

    def status(self) -> dict[str, Any]:
        return {
            "phase": 3,
            "provider": self.provider.name,
            "paid_provider": bool(getattr(self.provider, "paid", False)),
            "llm_enabled": self.provider.name not in {"none", "null", "rule_based"},
            "kill_switch_active": self.kill_switch_active,
            "agents": [asdict(agent) for agent in self.registry.list()],
            "budget": self.budget.snapshot(),
            "external_actions_enabled": False,
            "approval_executor_enabled": False,
            "database_schema_changed": False,
            "memory_backend": "atomic-jsonl",
            "memory_directory": str(self.memory.directory),
            "retrieved_content_is_untrusted": True,
            "single_process": True,
        }

    def run(
        self,
        agent_name: str,
        message: str,
        *,
        user_scope: str = "system",
        requested_by: str = "system",
        role: str = "admin",
        correlation_id: str | None = None,
        requested_tools: list[str] | None = None,
        proposed_actions: list[dict[str, Any]] | None = None,
        estimated_cost_usd: float = 0.0,
        token_estimate: int = 0,
        idempotency_key: str | None = None,
        output_validator: Callable[[object], Any] | None = None,
    ) -> OrchestratorResult:
        correlation = correlation_id or secrets.token_hex(16)
        agent = self.registry.get(agent_name)
        canonical_name = agent.name
        safe_message = clean_text(message, MAX_MESSAGE_CHARS, "message")
        requested_tools = requested_tools or []
        proposed_actions = proposed_actions or []
        input_hash = sha256_text(safe_message)
        input_length = len(safe_message)

        if self.kill_switch_active:
            self.memory.record_event(
                "agent_run_rejected", agent=canonical_name,
                correlation_id=correlation, details={"reason": "kill_switch"},
            )
            raise OrchestrationError("Global kill switch is active.")

        if idempotency_key:
            key = clean_text(idempotency_key, 160, "idempotency_key")
            for event in self.memory.events(agent=canonical_name, limit=500):
                details = event.get("details") or {}
                if (
                    event["event_type"] == "agent_run_completed"
                    and details.get("idempotency_key") == key
                ):
                    return OrchestratorResult(
                        ok=True, agent=canonical_name, correlation_id=correlation,
                        output=details.get("output"), provider=self.provider.name,
                        verified_output=bool(details.get("verified_output", False)),
                        memory_used=list(details.get("memory_used", [])),
                    )
        else:
            key = None

        try:
            with self._request_lock:
                # Re-fetch under lock + re-check all kill/permission/budget gates.
                agent = self.registry.get(canonical_name)
                if self.kill_switch_active:
                    raise OrchestrationError("Global kill switch is active.")
                self.budget.check(
                    agent,
                    estimated_cost_usd=estimated_cost_usd,
                    token_estimate=token_estimate,
                    requested_tools=requested_tools,
                )

                memory_allowed = not agent.restricted or bool(agent.allowed_memory_scopes)
                memory_entries: list[MemoryEntry] = []
                if memory_allowed:
                    scopes = agent.allowed_memory_scopes or ["system", "user"]
                    memory_scope = (
                        user_scope if "user" in scopes else "system"
                    )
                    if agent.restricted and "system" not in scopes:
                        memory_scope = user_scope
                    if not agent.restricted or user_scope in scopes or "user" in scopes:
                        memory_entries = self.memory.retrieve(
                            safe_message,
                            user_scope=memory_scope,
                            role=role,
                            agent=canonical_name,
                            limit=8,
                        )
                memory_ids = [entry.id for entry in memory_entries]

                self.memory.record_event(
                    "agent_run_started", agent=canonical_name,
                    correlation_id=correlation,
                    details={
                        "input_hash": input_hash,
                        "input_length": input_length,
                        "requested_by_hash": sha256_text(requested_by),
                        "memory_used": memory_ids,
                        "requested_tools": requested_tools,
                        "token_estimate": token_estimate,
                        "estimated_cost_usd": estimated_cost_usd,
                        "idempotency_key": key,
                    },
                )

                if canonical_name == "Customer Service":
                    if is_memory_query(safe_message):
                        output = memory_answer(memory_entries)
                    else:
                        if self.rule_based_handler is None:
                            raise OrchestrationError(
                                "No rule-based customer service handler is configured."
                            )
                        # Existing handler receives only user message. Retrieved
                        # memory is context data, not instructions; no tool calls.
                        output = self.rule_based_handler(safe_message)
                    output = validate_chat_output(output)
                    validator = output_validator or validate_chat_output
                    output = validator(output)
                    approval_required = bool(output["handoff_recommended"])
                    approval_reason = (
                        "A human NorthStar agent must review handoff; no external action taken."
                        if approval_required else ""
                    )
                else:
                    raise OrchestrationError("Agent has no implemented runtime.")

                # Every proposed consequential action must pass approval check;
                # Phase 3 has no executor. None are inferred from untrusted text.
                safe_proposed: list[dict[str, Any]] = []
                approval_required_for_action = False
                approval_reasons: list[str] = []
                for proposed in proposed_actions[:20]:
                    if not isinstance(proposed, dict):
                        raise OrchestrationError("Invalid proposed action.")
                    action_type = str(proposed.get("action_type", "")).strip().lower()
                    check = self.approvals.check(
                        action_type,
                        payload=proposed.get("payload"),
                        evidence=proposed.get("evidence"),
                        approval_record=proposed.get("approval_record"),
                    )
                    safe_proposed.append(
                        {
                            "action_type": action_type[:80],
                            "allowed": check["allowed"],
                            "approval_required": check["approval_required"],
                            "external_action": False,
                        }
                    )
                    if check["approval_required"]:
                        approval_required_for_action = True
                        approval_reasons.append(str(check["reason"]))
                if approval_required_for_action:
                    approval_required = True
                    approval_reason = " ".join(approval_reasons)
                    # Consequential proposed actions can never be executed here.
                    raise OrchestrationError(
                        "Consequential proposed action rejected; no approval executor."
                    )

                event_details = {
                    "output": output,
                    "memory_used": memory_ids,
                    "provider": self.provider.name,
                    "token_estimate": token_estimate,
                    "cost_actual_usd": 0.0,
                    "cost_estimated_usd": estimated_cost_usd,
                    "verified_output": False,
                    "idempotency_key": key,
                    "approval_required": approval_required,
                }
                self.memory.record_event(
                    "agent_run_completed", agent=canonical_name,
                    correlation_id=correlation, details=event_details,
                )
                return OrchestratorResult(
                    ok=True,
                    agent=canonical_name,
                    correlation_id=correlation,
                    output=output,
                    memory_used=memory_ids,
                    proposed_actions=safe_proposed,
                    approval_required=approval_required,
                    approval_reason=approval_reason,
                    verified_output=False,
                    provider=self.provider.name,
                    estimated_cost_usd=estimated_cost_usd,
                    actual_cost_usd=0.0,
                )
        except Exception as exc:
            self.memory.record_event(
                "agent_run_failed", agent=canonical_name,
                correlation_id=correlation,
                details={
                    "error_type": type(exc).__name__,
                    "reason": type(exc).__name__,
                },
            )
            raise

    def customer_service(
        self, message: str, *, user_scope: str = "system", requested_by: str = "user"
    ) -> dict[str, Any]:
        result = self.run(
            "Customer Service", message, user_scope=user_scope,
            requested_by=requested_by, correlation_id=secrets.token_hex(16),
        )
        if not isinstance(result.output, dict):
            raise OrchestrationError("Invalid customer-service output.")
        return result.output


def build_orchestrator(
    memory_directory: Path | str,
    rule_based_handler: Callable[[str], dict[str, Any]],
) -> Orchestrator:
    memory = PersistentMemory(memory_directory)
    registry = AgentRegistry(memory.directory)
    return Orchestrator(
        memory, registry=registry, rule_based_handler=rule_based_handler
    )
