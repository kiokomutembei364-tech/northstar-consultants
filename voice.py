"""Phase 10 minimal voice assistant; no paid provider or calls are enabled.

Browser dashboard voice uses Web Speech in voice.js. Phone notifications are
contracts + disabled adapters. A separately configured provider can only call
the verified `me` destination with short safe templates after hard checks; this
repository does not create paid service or supply credentials. No customer calls,
recording, ConversationRelay, arbitrary recipients, voice commitments, or voice
approvals are enabled.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from business_os import BusinessStore, iso, json_dumps, now, parse_iso

MAX_CALL_SECONDS = 60
MAX_VOICE_CHARS = 1_200
ALLOWED_CALL_TYPES = {
    "morning_briefing", "evening_summary", "important_customer",
    "customer_response", "proposal_ready", "pending_approvals", "system_failure",
}
SENSITIVE_PATTERNS = [
    re.compile(r"(?i)\b(api[_-]?key|secret|password|token)\s*=\s*\S+"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"(?i)\bauthorization:\s*bearer\s+\S+"),
]


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def env_money_minor(name: str, default: int = 0) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(0, value)


def safe_voice_text(value: object, max_chars: int = MAX_VOICE_CHARS) -> str:
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(value)).strip()
    if len(text) > max_chars:
        raise ValueError("Voice content exceeds safe length.")
    if any(pattern.search(text) for pattern in SENSITIVE_PATTERNS):
        raise ValueError("Voice content appears to contain a secret.")
    return text


def format_minor(amount_minor: int, currency: str = "USD") -> str:
    return f"{int(amount_minor) / 100:.2f} {currency}"


@dataclass
class VoiceIntent:
    intent: str
    original_text: str
    read_only: bool = True


@dataclass
class VoiceResult:
    ok: bool
    reply: str
    intent: str = "other"
    verified_facts: list[str] | None = None
    approval_required: bool = False
    external_action_taken: bool = False


@dataclass
class VoiceSession:
    id: str
    user_scope: str
    created_at: str
    transcript_store: bool = False


@dataclass
class VoiceCall:
    id: str
    call_type: str
    scheduled_at: str
    destination_alias: str = "me"
    status: str = "scheduled"


@dataclass
class VoiceSummary:
    call_id: str
    summary: str
    verified_facts: list[str]
    actions_proposed: list[str]
    approvals_requested: list[str]


@dataclass
class VoiceUsage:
    month: str
    calls_count: int = 0
    voice_minutes: float = 0.0
    estimated_cost_minor: int = 0
    actual_cost_minor: int = 0


@dataclass
class VoicePolicy:
    verified_destination_alias: str = "me"
    schedule: dict[str, Any] | None = None
    quiet_hours: dict[str, Any] | None = None
    caps: dict[str, Any] | None = None
    kill_switch: bool = True


class VoiceDisabled(PermissionError):
    """Voice cannot proceed because a verified gate is not satisfied."""


class VoiceBudgetGuard:
    """Conservative local reserve checks; cannot verify provider invoice."""

    def __init__(self, store: BusinessStore) -> None:
        self.store = store
        self.monthly_total_cap_minor = env_money_minor("MONTHLY_TOTAL_BUDGET_MINOR", 3000)
        self.monthly_total_cap_minor = min(self.monthly_total_cap_minor or 3000, 3000)
        self.voice_cap_minor = min(env_money_minor("VOICE_MONTHLY_BUDGET_MINOR", 0), 3000)
        self.max_calls_per_day = env_int("VOICE_MAX_CALLS_PER_DAY", 1, 0, 50)
        self.max_calls_per_month = env_int("VOICE_MAX_CALLS_PER_MONTH", 1, 0, 1_000)
        self.max_total_voice_minutes_per_month = env_int(
            "VOICE_MAX_TOTAL_MINUTES_PER_MONTH", 1, 0, 1_000
        )
        self.max_call_seconds = env_int("VOICE_MAX_CALL_SECONDS", 45, 1, MAX_CALL_SECONDS)
        self.max_retries = 0

    @property
    def kill_switch_active(self) -> bool:
        return env_bool("VOICE_KILL_SWITCH", True) or env_bool("NORTHSTAR_AI_KILL_SWITCH", False)

    def check_call(
        self, *, call_type: str, rendered_text: str, scheduled_at: str,
        destination_alias: str = "me", estimated_cost_minor: int = 0,
        idempotency_key: str | None = None,
    ) -> None:
        if self.kill_switch_active:
            raise VoiceDisabled("Voice kill switch is active.")
        if not env_bool("VOICE_ENABLED", False) or not env_bool("PHONE_CALLS_ENABLED", False):
            raise VoiceDisabled("Dashboard voice may work, but phone calls are disabled.")
        if env_bool("VOICE_RECORDING", False):
            raise VoiceDisabled("Recording is not permitted in minimal phone-notification mode.")
        if destination_alias != "me":
            raise VoiceDisabled("Only calls to verified `me` are permitted; no arbitrary recipients.")
        verified_destination = os.environ.get("VOICE_VERIFIED_DESTINATION", "").strip()
        twilio_destination = os.environ.get("TWILIO_ALLOWED_DESTINATION", "").strip()
        if not verified_destination or verified_destination != twilio_destination:
            raise VoiceDisabled("A verified destination matching TWILIO_ALLOWED_DESTINATION is required.")
        if os.environ.get("VOICE_PROVIDER", "null").lower() not in {"twilio", "twilio_basic"}:
            raise VoiceDisabled("No paid/connected voice provider is enabled.")
        for name in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER"):
            if not os.environ.get(name, "").strip():
                raise VoiceDisabled(f"{name} is not configured.")
        if call_type not in ALLOWED_CALL_TYPES:
            raise VoiceDisabled("Call type is not allowed.")
        safe_text = safe_voice_text(rendered_text)
        if not safe_text:
            raise VoiceDisabled("Call content is empty.")
        scheduled = parse_iso(scheduled_at)
        if not scheduled:
            raise VoiceDisabled("scheduled_at must be ISO time.")
        if len(safe_text) > 600:
            raise VoiceDisabled("Phone content must be short.")
        if estimated_cost_minor < 0:
            raise VoiceDisabled("Negative cost reserve rejected.")

        with self.store.connect() as conn:
            duplicate = conn.execute(
                "SELECT id FROM voice_calls WHERE idempotency_key=?",
                (idempotency_key or "",),
            ).fetchone()
            month = scheduled.isoformat()[:7]
            day = scheduled.isoformat()[:10]
            calls_day = conn.execute(
                "SELECT COUNT(*) FROM voice_calls WHERE substr(scheduled_at,1,10)=? AND status NOT IN ('cancelled','failed')",
                (day,),
            ).fetchone()[0]
            calls_month = conn.execute(
                "SELECT COUNT(*) FROM voice_calls WHERE substr(scheduled_at,1,7)=? AND status NOT IN ('cancelled','failed')",
                (month,),
            ).fetchone()[0]
            minutes_month = conn.execute(
                """SELECT COALESCE(SUM(max(1,duration_seconds/60.0)),0) FROM voice_calls
                   WHERE substr(scheduled_at,1,7)=? AND status NOT IN ('cancelled','failed')""",
                (month,),
            ).fetchone()[0]
            cost_month = conn.execute(
                """SELECT COALESCE(SUM(estimated_cost_minor),0) FROM voice_calls
                   WHERE substr(scheduled_at,1,7)=? AND status NOT IN ('cancelled','failed')""",
                (month,),
            ).fetchone()[0]
        if idempotency_key and duplicate:
            raise VoiceDisabled("Duplicate voice notification.")
        if calls_day >= self.max_calls_per_day:
            raise VoiceDisabled("Daily call limit reached.")
        if calls_month >= self.max_calls_per_month:
            raise VoiceDisabled("Monthly call limit reached.")
        if minutes_month + 1 > self.max_total_voice_minutes_per_month:
            raise VoiceDisabled("Monthly voice-minute cap would be exceeded.")
        if cost_month + estimated_cost_minor > self.voice_cap_minor:
            raise VoiceDisabled("Voice monthly spend cap would be exceeded.")
        if cost_month + estimated_cost_minor > self.monthly_total_cap_minor:
            raise VoiceDisabled("Total monthly spend cap would be exceeded.")

    def snapshot(self) -> dict[str, Any]:
        month = now().isoformat()[:7]
        with self.store.connect() as conn:
            row = conn.execute("SELECT * FROM voice_usage_monthly WHERE month=?", (month,)).fetchone()
        usage = dict(row) if row else {"month": month, "calls_count": 0, "voice_minutes": 0, "estimated_cost_minor": 0, "actual_cost_minor": 0, "llm_tokens": 0, "llm_cost_minor": 0}
        return {
            "usage": usage,
            "caps": {
                "monthly_total_cap_minor": self.monthly_total_cap_minor,
                "voice_cap_minor": self.voice_cap_minor,
                "max_calls_per_day": self.max_calls_per_day,
                "max_calls_per_month": self.max_calls_per_month,
                "max_total_voice_minutes_per_month": self.max_total_voice_minutes_per_month,
                "max_call_seconds": self.max_call_seconds,
                "max_retries": self.max_retries,
            },
            "kill_switch_active": self.kill_switch_active,
            "phone_calls_enabled": env_bool("PHONE_CALLS_ENABLED", False),
            "provider": os.environ.get("VOICE_PROVIDER", "null"),
            "recording": False,
            "invoice_verified": False,
        }


class NullVoiceProvider:
    name = "null"
    paid = False

    def send(self, *, to_verified_alias: str, rendered_text: str, call_id: str) -> dict[str, Any]:
        raise VoiceDisabled("No voice provider is configured; no call placed.")


class TwilioBasicCallNotifier:
    """Disabled-by-default basic `<Say>` adapter. Never ConversationRelay."""

    name = "twilio_basic"
    paid = True  # provider use can incur charges when separately enabled; no service created

    def __init__(self, budget: VoiceBudgetGuard) -> None:
        self.budget = budget

    def send(
        self, *, call_type: str, rendered_text: str, scheduled_at: str,
        destination_alias: str = "me", estimated_cost_minor: int = 0,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self.budget.check_call(
            call_type=call_type, rendered_text=rendered_text, scheduled_at=scheduled_at,
            destination_alias=destination_alias, estimated_cost_minor=estimated_cost_minor,
            idempotency_key=idempotency_key,
        )
        account_sid = os.environ["TWILIO_ACCOUNT_SID"]
        auth_token = os.environ["TWILIO_AUTH_TOKEN"]
        from_number = os.environ["TWILIO_FROM_NUMBER"]
        to_number = os.environ["TWILIO_ALLOWED_DESTINATION"]
        call_id = secrets.token_hex(12)
        safe_text = safe_voice_text(rendered_text, max_chars=600)
        twiml = render_say_twiml(safe_text)
        payload = urllib.parse.urlencode({"To": to_number, "From": from_number, "Twiml": twiml, "TimeLimit": self.budget.max_call_seconds}).encode("utf-8")
        url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Calls.json"
        request = urllib.request.Request(url, data=payload, method="POST")
        token = base64.b64encode(f"{account_sid}:{auth_token}".encode("utf-8")).decode("ascii")
        request.add_header("Authorization", f"Basic {token}")
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                raw = response.read(4_000).decode("utf-8", "replace")
                if response.status >= 300:
                    raise RuntimeError("Provider returned non-success.")
                parsed = json.loads(raw or "{}")
                provider_call_id = str(parsed.get("sid", ""))
        except urllib.error.HTTPError as exc:
            raise RuntimeError("Twilio rejected the call; no success claimed.") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError("Twilio call outcome unknown; no success claimed.") from exc
        return {"local_call_id": call_id, "provider_call_id": provider_call_id, "provider_accepted": bool(provider_call_id)}


def render_say_twiml(text: str) -> str:
    safe = html.escape(safe_voice_text(text, max_chars=600))
    # Basic voice only; no recording, no Gather, no ConversationRelay, no secrets.
    return '<?xml version="1.0" encoding="UTF-8"?><Response><Say voice="alice">' + safe + "</Say></Response>"


def verify_twilio_signature(
    url: str, params: dict[str, str], signature: str | None, auth_token: str
) -> bool:
    if not signature or not auth_token:
        return False
    ordered = "".join(key + value for key, value in sorted(params.items()))
    digest = hmac.new(
        auth_token.encode("utf-8"), (url + ordered).encode("utf-8"), hashlib.sha1
    ).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, signature)


def verified_webhook_url(url: str) -> bool:
    trusted = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    if not trusted:
        return False
    return url == trusted + "/api/voice/webhooks/status"


class VoiceAssistant:
    def __init__(self, store: BusinessStore) -> None:
        self.store = store
        self.budget = VoiceBudgetGuard(store)
        self._runtime_stop = False
        self._runtime_paused = False

    def _kill(self) -> bool:
        return self._runtime_stop or env_bool("VOICE_KILL_SWITCH", True) or env_bool("NORTHSTAR_AI_KILL_SWITCH", False)

    def stop(self) -> None:
        self._runtime_stop = True
        self._runtime_paused = True

    def pause(self) -> None:
        self._runtime_paused = True

    def resume(self) -> None:
        self._runtime_stop = False
        self._runtime_paused = False
        # Environment kill switch intentionally cannot be cleared by API.

    def status(self) -> dict[str, Any]:
        return {
            "phase": 10,
            "dashboard_voice_available": True,
            "browser_speech_recognition_optional": True,
            "browser_speech_synthesis_optional": True,
            "text_fallback": True,
            "push_to_talk": True,
            "always_listening": False,
            "raw_audio_storage": False,
            "transcript_review": True,
            "no_consequential_voice_approval": True,
            "phone_calls_enabled": env_bool("PHONE_CALLS_ENABLED", False),
            "voice_provider": os.environ.get("VOICE_PROVIDER", "null"),
            "paid_provider_added": False,
            "kill_switch_active": self._kill(),
            "paused": self._runtime_paused,
            "stopped": self._runtime_stop,
            "kill_switch_env_overrides_resume": env_bool("VOICE_KILL_SWITCH", True) or env_bool("NORTHSTAR_AI_KILL_SWITCH", False),
            "budget": self.budget.snapshot(),
            "call_schedule": json_loads_schedule(),
            "incoming_customer_calls": "future; not implemented",
        }

    def answer(self, message: str, *, user_scope: str = "system") -> VoiceResult:
        if self._kill():
            raise VoiceDisabled("Voice kill switch is active.")
        query = safe_voice_text(message, max_chars=1_500)
        text = re.sub(r"\s+", " ", query.strip().lower())
        data = self.store.dashboard()
        verified_facts: list[str] = []
        approval_required = bool(data["pending_approvals"])

        if not text:
            reply = "Tell me what you need help with."
            intent = "empty"
        elif any(phrase in text for phrase in ("how many potential clients", "how many new", "new leads", "potential clients did you find", "clients did you find today", "leads did you find today")):
            reply = f"Verified records show {data['new_leads']} new lead(s) recorded today; {data['new_leads_total']} total sourced prospect(s). No unverified discoveries are counted."
            intent = "new_leads"
            verified_facts.append(f"new_leads={data['new_leads']}")
        elif any(phrase in text for phrase in ("which customers are interested", "who is interested", "interested in our services", "interested customers", "interested prospects")):
            with self.store.connect() as conn:
                rows = conn.execute("SELECT company_name FROM prospects WHERE lead_stage='Interested' ORDER BY updated_at DESC LIMIT 10").fetchall()
            names = [str(row["company_name"]) for row in rows]
            reply = "Verified interested prospects: " + (", ".join(names) if names else "none recorded") + ". Interest is counted only from verified customer responses."
            intent = "interested_customers"
            verified_facts.extend(names)
        elif any(phrase in text for phrase in ("customer responded", "customer responds", "which customers responded", "customer responses", "who responded", "inform me when a customer responds")):
            reply = f"Verified customer responses recorded today: {data['customer_responses']}. No response is inferred."
            intent = "customer_responses"
        elif any(phrase in text for phrase in ("proposal ready", "proposals ready", "proposal is ready")) or "proposals ready" in text:
            reply = f"Verified proposal drafts/records: {data['proposals']}; active proposals: {data['active_proposals']}. Preparation does not mean sent, accepted, won, or revenue."
            intent = "proposal_ready"
        elif any(phrase in text for phrase in ("which proposals are awaiting my approval", "proposals awaiting approval", "pending approvals", "which proposals need approval", "proposals need my approval", "pending approval reminders")):
            with self.store.connect() as conn:
                approvals = conn.execute("SELECT action_type,recipient_or_target FROM approvals WHERE status='pending' ORDER BY created_at DESC LIMIT 10").fetchall()
            summaries = [f"{row['action_type']} for {row['recipient_or_target'] or 'unspecified target'}" for row in approvals]
            reply = "Pending approvals: " + ("; ".join(summaries) if summaries else "none recorded") + ". No consequential action has been taken."
            intent = "pending_approvals"
            approval_required = bool(summaries)
        elif any(phrase in text for phrase in ("how much revenue have we generated", "how much revenue", "actual revenue", "money actually received", "revenue generated", "revenue have we generated")):
            finance = self.store.finance_report()
            amount = format_minor(int(finance["money_actually_received_minor"]), finance["currency"])
            reply = f"Money actually received and verified: {amount}. Projected pipeline is not revenue; projected value is {format_minor(int(finance['projected_pipeline_minor']), finance['currency'])}. No payment is inferred."
            intent = "revenue"
            verified_facts.append(f"money_actually_received_minor={finance['money_actually_received_minor']}")
        elif any(phrase in text for phrase in ("outstanding payments", "what payments are outstanding", "money outstanding")):
            finance = self.store.finance_report()
            reply = f"Verified outstanding invoices total {format_minor(int(finance['outstanding_minor']), finance['currency'])}. Outstanding is not money received."
            intent = "outstanding"
        elif any(phrase in text for phrase in ("what should we focus on tomorrow", "what should i focus on tomorrow", "what should we focus on", "what should i work on tomorrow")):
            focus = self.store.recommend_focus()
            reply = "Recommended verified focus: " + " ".join(f"{index}. {item}" for index, item in enumerate(focus, 1))
            intent = "tomorrow_focus"
        elif any(phrase in text for phrase in ("morning briefing", "morning summary", "business briefing", "good morning")):
            reply = self.render_briefing("morning_briefing")["text"]
            intent = "morning_briefing"
        elif any(phrase in text for phrase in ("evening summary", "evening briefing", "business summary", "good evening")):
            reply = self.render_briefing("evening_summary")["text"]
            intent = "evening_summary"
        elif any(phrase in text for phrase in ("what happened today", "today summary", "what's happening", "what is happening")):
            reply = self.render_briefing("evening_summary")["text"]
            intent = "today_summary"
        else:
            # Safe Northstar questions retain existing verified rule-based help.
            from app import chat_reply  # local import avoids circular import at module load
            response = chat_reply(query)
            reply = str(response.get("reply", "No verified answer."))
            intent = "northstar_help"
            approval_required = bool(response.get("handoff_recommended", False))
        safe_reply = safe_voice_text(reply, max_chars=MAX_VOICE_CHARS)
        return VoiceResult(ok=True, reply=safe_reply, intent=intent, verified_facts=verified_facts, approval_required=approval_required, external_action_taken=False)

    def render_briefing(self, call_type: str = "morning_briefing") -> dict[str, Any]:
        data = self.store.dashboard()
        finance = self.store.finance_report()
        money_received = format_minor(int(finance["money_actually_received_minor"]), finance["currency"])
        projected = format_minor(int(finance["projected_pipeline_minor"]), finance["currency"])
        focus = self.store.recommend_focus()
        if call_type == "morning_briefing":
            prefix = "Morning verified Northstar briefing."
        elif call_type == "evening_summary":
            prefix = "Evening verified Northstar summary."
        else:
            prefix = "Verified Northstar summary."
        text_value = (
            f"{prefix} {data['new_leads']} new lead(s) recorded today; "
            f"{data['new_leads_total']} total sourced prospects; "
            f"{data['interested']} verified interested prospects; "
            f"{data['proposals_awaiting_approval']} pending approvals/proposals; "
            f"money actually received {money_received}; projected pipeline {projected}, not revenue. "
            f"Next focus: {focus[0] if focus else 'No verified priority recorded.'}"
        )
        return {
            "call_type": call_type,
            "text": safe_voice_text(text_value),
            "verified_facts": [
                f"new_leads={data['new_leads']}", f"interested={data['interested']}",
                f"pending_approvals={data['pending_approvals']}",
                f"money_actually_received_minor={finance['money_actually_received_minor']}",
                f"projected_not_revenue={projected}",
            ],
            "actions_proposed": ["Review dashboard; no external action taken."],
            "approvals_requested": ["Review pending approvals in dashboard."] if data["pending_approvals"] else [],
            "no_sensitive_data": True,
            "no_fabrication": True,
        }

    def schedule_call(
        self, *, call_type: str, scheduled_at: str, rendered_text: str | None = None,
        idempotency_key: str | None = None, estimated_cost_minor: int = 0,
    ) -> dict[str, Any]:
        if self._kill():
            raise VoiceDisabled("Voice kill switch is active.")
        if call_type not in ALLOWED_CALL_TYPES:
            raise VoiceDisabled("Call type not allowed.")
        if rendered_text is None:
            if call_type == "morning_briefing":
                rendered_text = self.render_briefing("morning_briefing")["text"]
            elif call_type == "evening_summary":
                rendered_text = self.render_briefing("evening_summary")["text"]
            else:
                rendered_text = self.render_briefing(call_type if call_type in {"morning_briefing", "evening_summary"} else "morning_briefing")["text"]
        rendered_text = safe_voice_text(rendered_text, max_chars=600)
        self.budget.check_call(
            call_type=call_type, rendered_text=rendered_text, scheduled_at=scheduled_at,
            destination_alias="me", estimated_cost_minor=estimated_cost_minor,
            idempotency_key=idempotency_key or payload_key(call_type, scheduled_at, rendered_text),
        )
        key = idempotency_key or payload_key(call_type, scheduled_at, rendered_text)
        call_id = "voice_" + uuid.uuid4().hex
        with self.store.connect() as conn:
            conn.execute(
                """INSERT INTO voice_calls(id,scheduled_at,call_type,destination_alias,status,estimated_cost_minor,
                   currency,idempotency_key,created_at,updated_at,content_summary) VALUES(?,?,?,?,'scheduled',?,?,?,?,?,?)""",
                (call_id, scheduled_at, call_type, "me", max(0, estimated_cost_minor), "USD", key[:240], iso(), iso(), rendered_text[:500]),
            )
        return {"id": call_id, "status": "scheduled", "call_placed": False, "rendered_text": rendered_text}

    def list_calls(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute("SELECT * FROM voice_calls ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 200)),)).fetchall()
        return [dict(row) for row in rows]

    def summaries(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute("SELECT * FROM voice_summaries ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 200)),)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["verified_facts"] = json_loads(item.pop("verified_facts_json"), [])
            item["actions_proposed"] = json_loads(item.pop("actions_proposed_json"), [])
            item["approvals_requested"] = json_loads(item.pop("approvals_requested_json"), [])
            result.append(item)
        return result

    def record_webhook_once(self, *, provider: str, event_id: str | None, payload: dict[str, Any], payload_hash_value: str) -> bool:
        event_db_id = secrets.token_hex(12)
        with self.store.connect() as conn:
            try:
                conn.execute(
                    "INSERT INTO webhook_events(id,provider,event_id,payload_hash,created_at) VALUES(?,?,?,?,?)",
                    (event_db_id, provider[:40], (event_id or "")[:200], payload_hash_value, iso()),
                )
            except Exception as exc:
                # Only duplicate replay is suppressed; other DB errors propagate.
                if "UNIQUE" in str(exc).upper() or "unique" in str(exc):
                    return False
                raise
        return True


def payload_key(*parts: object) -> str:
    return hashlib.sha256(json_dumps(parts).encode("utf-8")).hexdigest()


def json_loads(value: object, default: Any = None) -> Any:
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return default


def json_loads_schedule() -> dict[str, Any]:
    return {
        "morning": os.environ.get("VOICE_MORNING_TIME", ""),
        "evening": os.environ.get("VOICE_EVENING_TIME", ""),
        "timezone": os.environ.get("VOICE_TIMEZONE", "Africa/Nairobi"),
        "quiet_hours": os.environ.get("VOICE_QUIET_HOURS", ""),
        "note": "No scheduler external action; safe internal scheduling only.",
    }
