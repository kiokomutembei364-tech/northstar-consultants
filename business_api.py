"""FastAPI adapter for Northstar Phase 4-12; no paid/external actions."""
from __future__ import annotations

from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from business_os import BusinessStore
from voice import VoiceAssistant, VoiceDisabled


class ServiceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    verified_description: str = Field(min_length=1, max_length=4_000)
    category: str = Field(default="", max_length=120)
    scope: str = Field(default="", max_length=4_000)
    deliverables: list[str] = Field(default_factory=list, max_length=50)
    exclusions: list[str] = Field(default_factory=list, max_length=50)
    pricing_model: Literal["fixed", "hourly", "daily", "monthly", "retainer", "package", "custom"] = "custom"
    price_minor: int | None = Field(default=None, ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    is_active: bool = False
    delivery_capability_verified: bool = False
    owner: str = Field(default="", max_length=120)
    target_customers: str = Field(default="", max_length=1_000)
    target_markets: str = Field(default="", max_length=1_000)
    approval_required: bool = True
    source_type: str = Field(default="", max_length=80)
    source_reference: str = Field(default="", max_length=500)


class ServiceUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    verified_description: str | None = Field(default=None, max_length=4_000)
    category: str | None = Field(default=None, max_length=120)
    scope: str | None = Field(default=None, max_length=4_000)
    deliverables: list[str] | None = Field(default=None, max_length=50)
    exclusions: list[str] | None = Field(default=None, max_length=50)
    pricing_model: Literal["fixed", "hourly", "daily", "monthly", "retainer", "package", "custom"] | None = None
    price_minor: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    is_active: bool | None = None
    delivery_capability_verified: bool | None = None
    owner: str | None = Field(default=None, max_length=120)
    target_customers: str | None = Field(default=None, max_length=1_000)
    target_markets: str | None = Field(default=None, max_length=1_000)
    approval_required: bool | None = None
    source_type: str | None = Field(default=None, max_length=80)
    source_reference: str | None = Field(default=None, max_length=500)


class PackageCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    included_scope: str = Field(default="", max_length=4_000)
    price_minor: int | None = Field(default=None, ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    duration: str = Field(default="", max_length=120)
    deliverables: list[str] = Field(default_factory=list, max_length=50)
    terms: str = Field(default="", max_length=4_000)
    is_active: bool = False
    verified: bool = False


class ProspectCreate(BaseModel):
    company_name: str = Field(min_length=1, max_length=200)
    lead_source: str = Field(min_length=1, max_length=120)
    source_type: str = Field(min_length=1, max_length=80)
    source_reference: str = Field(min_length=1, max_length=500)
    source_url: str = Field(default="", max_length=500)
    industry: str = Field(default="", max_length=120)
    country: str = Field(default="", max_length=100)
    website: str = Field(default="", max_length=500)
    contact_details: str = Field(default="", max_length=500)
    public_contact_channel: str = Field(default="", max_length=500)
    potential_service_requirements: str = Field(default="", max_length=4_000)
    source_excerpt: str = Field(default="", max_length=4_000)
    evidence: list[str] = Field(default_factory=list, max_length=50)
    verification_status: Literal["unverified", "observed", "verified", "inferred", "contradicted", "superseded"] = "unverified"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    external_id: str = Field(default="", max_length=200)
    retrieved_at: str | None = None
    assigned_owner: str = Field(default="", max_length=120)
    contact_permission_status: str = Field(default="not_checked", max_length=80)
    allow_duplicate: bool = False


class ProspectUpdate(BaseModel):
    company_name: str | None = Field(default=None, max_length=200)
    industry: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=100)
    website: str | None = Field(default=None, max_length=500)
    contact_details: str | None = Field(default=None, max_length=500)
    public_contact_channel: str | None = Field(default=None, max_length=500)
    potential_service_requirements: str | None = Field(default=None, max_length=4_000)
    verification_status: Literal["unverified", "observed", "verified", "inferred", "contradicted", "superseded"] | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    assigned_owner: str | None = Field(default=None, max_length=120)
    next_action: str | None = Field(default=None, max_length=500)
    follow_up_at: str | None = None
    contact_permission_status: str | None = Field(default=None, max_length=80)
    suppression_status: bool | None = None
    customer_status: str | None = Field(default=None, max_length=80)


class StageUpdate(BaseModel):
    stage: Literal[
        "New Lead", "Researching", "Qualified", "Approved for Contact", "Contacted",
        "Interested", "Proposal", "Negotiation", "Won", "Lost",
    ]
    evidence_reference: str = Field(default="", max_length=500)


class ContactCreate(BaseModel):
    name: str = Field(default="", max_length=200)
    role: str = Field(default="", max_length=120)
    contact_details: str = Field(default="", max_length=500)
    source: str = Field(default="", max_length=120)
    source_reference: str = Field(default="", max_length=500)
    verified_at: str | None = None
    consent_status: str = Field(default="not_checked", max_length=80)
    permission_status: str = Field(default="not_checked", max_length=80)
    suppression_status: bool = False


class InteractionCreate(BaseModel):
    type_: str = Field(alias="type", min_length=1, max_length=80)
    summary: str = Field(min_length=1, max_length=4_000)
    direction: str = Field(default="", max_length=40)
    contact_id: str | None = None
    source: str = Field(default="", max_length=120)
    source_reference: str = Field(default="", max_length=500)
    permission_status: str = Field(default="not_checked", max_length=80)
    verified: bool = False
    verification_reference: str = Field(default="", max_length=500)
    verified_at: str | None = None
    follow_up_at: str | None = None


class FollowupCreate(BaseModel):
    due_at: str
    reason: str = Field(default="", max_length=500)
    next_action: str = Field(default="", max_length=500)
    owner: str = Field(default="", max_length=120)
    proposal_id: str | None = None
    reminder: str = Field(default="", max_length=500)


class ProposalCreate(BaseModel):
    prospect_id: str
    title: str = Field(min_length=1, max_length=300)
    scope: str = Field(default="", max_length=4_000)
    verified_pricing: dict[str, Any] = Field(default_factory=dict)
    amount_minor: int | None = Field(default=None, ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    deliverables: list[str] | None = Field(default=None, max_length=50)
    exclusions: list[str] | None = Field(default=None, max_length=50)
    assumptions: list[str] = Field(default_factory=list, max_length=50)
    timeline: str = Field(default="", max_length=1_000)
    valid_until: str | None = None
    terms: str = Field(default="", max_length=4_000)
    evidence: list[str] | None = Field(default=None, max_length=50)
    source_references: list[str] | None = Field(default=None, max_length=50)
    created_by: str = Field(default="user", max_length=120)
    proposal_type: str = Field(default="service_proposal", max_length=80)
    contact_id: str | None = None
    service_id: str | None = None


class ApprovalCreate(BaseModel):
    agent: str = Field(min_length=1, max_length=120)
    action_type: str = Field(min_length=1, max_length=100)
    exact_payload: Any
    evidence: list[str] = Field(default_factory=list, max_length=50)
    source_links: list[str] = Field(default_factory=list, max_length=50)
    recipient_or_target: str = Field(default="", max_length=500)
    cost_minor: int = Field(default=0, ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    risk: str = Field(default="", max_length=1_000)
    jurisdiction: str = Field(default="", max_length=120)
    expires_at: str | None = None
    approval_scope: str = Field(default="", max_length=1_000)


class ApprovalDecision(BaseModel):
    approved_by: str = Field(default="user", max_length=120)
    approval_scope: str = Field(default="", max_length=1_000)
    expires_at: str | None = None


class Rejection(BaseModel):
    rejected_by: str = Field(default="user", max_length=120)
    reason: str = Field(default="", max_length=1_000)


class ProposalApprovalRequest(BaseModel):
    proposal_id: str


class ProposalResponse(BaseModel):
    verification_reference: str = Field(min_length=1, max_length=500)
    response: Literal["interested", "negotiation", "won", "lost", "other"] = "interested"
    responded_at: str | None = None
    contact_id: str | None = None
    source: str = Field(default="verified_customer", max_length=120)


class VerifiedContract(BaseModel):
    contract_reference: str = Field(min_length=1, max_length=200)
    verification_reference: str = Field(min_length=1, max_length=500)
    value_minor: int = Field(default=0, ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    proposal_id: str | None = None
    signed_at: str | None = None


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    prospect_id: str | None = None
    customer: str = Field(default="", max_length=300)
    description: str = Field(default="", max_length=4_000)
    owner: str = Field(default="", max_length=120)
    start_date: str | None = None
    end_date: str | None = None
    budget_minor: int = Field(default=0, ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    contract_reference: str = Field(default="", max_length=200)
    contract_verified: bool = False
    verification_reference: str = Field(default="", max_length=500)
    status: Literal["planned", "active", "paused", "completed", "cancelled", "blocked"] = "planned"


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=300)
    customer: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=4_000)
    owner: str | None = Field(default=None, max_length=120)
    start_date: str | None = None
    end_date: str | None = None
    budget_minor: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    contract_reference: str | None = Field(default=None, max_length=200)
    status: Literal["planned", "active", "paused", "completed", "cancelled", "blocked"] | None = None


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=4_000)
    owner: str = Field(default="", max_length=120)
    due_at: str | None = None
    priority: str = Field(default="normal", max_length=40)
    depends_on: list[str] = Field(default_factory=list, max_length=50)


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=4_000)
    status: Literal["todo", "in_progress", "blocked", "done", "cancelled"] | None = None
    priority: str | None = Field(default=None, max_length=40)
    owner: str | None = Field(default=None, max_length=120)
    due_at: str | None = None


class VerifiedCompletion(BaseModel):
    evidence: str = Field(min_length=1, max_length=4_000)
    verified_by: str = Field(default="user", max_length=120)


class VerifiedProgress(BaseModel):
    progress: int = Field(ge=0, le=100)
    evidence: str = Field(min_length=1, max_length=4_000)
    verified_by: str = Field(default="user", max_length=120)


class MilestoneCreate(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    due_at: str | None = None


class InvoiceCreate(BaseModel):
    amount_minor: int = Field(ge=0)
    invoice_number: str = Field(min_length=1, max_length=120)
    source: str = Field(min_length=1, max_length=500)
    verification_reference: str = Field(default="", max_length=500)
    prospect_id: str | None = None
    project_id: str | None = None
    customer: str = Field(default="", max_length=300)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    invoiced_at: str | None = None
    due_at: str | None = None
    status: Literal["draft", "invoiced", "part_paid", "paid", "overdue", "cancelled", "refunded"] = "invoiced"
    verified_invoice: bool = False


class PaymentCreate(BaseModel):
    amount_minor: int = Field(gt=0)
    received_at: str
    source: str = Field(min_length=1, max_length=500)
    verification_reference: str = Field(min_length=1, max_length=500)
    verified: bool = True
    payment_type: Literal["payment", "refund", "fee", "tax"] = "payment"


class ExpenseCreate(BaseModel):
    amount_minor: int = Field(gt=0)
    incurred_at: str
    source: str = Field(min_length=1, max_length=500)
    verification_reference: str = Field(min_length=1, max_length=500)
    category: str = Field(default="", max_length=120)
    vendor: str = Field(default="", max_length=300)
    project_id: str | None = None
    currency: str = Field(default="USD", min_length=3, max_length=3)
    verified: bool = True


class JobCreate(BaseModel):
    job_type: Literal[
        "score_prospect", "qualify_prospect", "match_services", "prepare_draft",
        "followup_reminder", "project_reminder", "finance_report", "daily_summary",
        "evening_summary", "memory_retention", "duplicate_check",
    ]
    run_at: str
    payload: dict[str, Any] = Field(default_factory=dict)
    agent: str = Field(default="Business Automation", max_length=120)
    repeat_seconds: int | None = Field(default=None, ge=1, le=31_536_000)
    max_retries: int = Field(default=3, ge=0, le=5)
    idempotency_key: str | None = Field(default=None, max_length=240)
    correlation_id: str | None = Field(default=None, max_length=120)
    approval_id: str | None = None


class VoiceDashboardIn(BaseModel):
    message: str = Field(min_length=1, max_length=1_500)


class VoiceCallCreate(BaseModel):
    call_type: Literal[
        "morning_briefing", "evening_summary", "important_customer",
        "customer_response", "proposal_ready", "pending_approvals", "system_failure",
    ]
    scheduled_at: str
    rendered_text: str | None = Field(default=None, max_length=600)
    idempotency_key: str | None = Field(default=None, max_length=240)
    estimated_cost_minor: int = Field(default=0, ge=0)


def _ok(**values: Any) -> dict[str, Any]:
    return {"ok": True, **values}


def _error(exc: Exception, status_code: int = 400) -> HTTPException:
    if isinstance(exc, KeyError):
        return HTTPException(status_code=404, detail=str(exc)[:300])
    return HTTPException(status_code=status_code, detail=str(exc)[:300])


def register_business_routes(
    app: FastAPI,
    store: BusinessStore,
    voice_assistant: VoiceAssistant,
    require_role_fn: Callable[[tuple[str, ...]], Callable[[Request], dict]],
    same_origin_fn: Callable[[Request], bool],
) -> None:
    router = APIRouter(prefix="/api", tags=["Northstar Business OS"])
    admin = Depends(require_role_fn(("admin",)))

    def checked(request: Request) -> None:
        if not same_origin_fn(request):
            raise HTTPException(status_code=403, detail="Origin not allowed.")

    def call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except (ValueError, MemoryError, RuntimeError, KeyError, sqlite3_error()) as exc:
            raise _error(exc) from exc

    # `sqlite3_error` returns an exception class; keep `call` simple in routes below.
    # Existing tests call BusinessStore directly for lower-level checks.
    _ = call

    # Phase 4 services + packages -------------------------------------------
    @router.get("/dashboard")
    def dashboard(user: dict = admin):
        return _ok(item=store.dashboard())

    @router.get("/services")
    def services(include_inactive: bool = False, verified_only: bool = False, active_only: bool = False, user: dict = admin):
        return _ok(items=store.list_services(include_inactive=include_inactive, verified_only=verified_only, active_only=active_only))

    @router.get("/services/{service_id}")
    def service(service_id: str, user: dict = admin):
        try:
            return _ok(item=store.get_service(service_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Service not found.") from exc

    @router.post("/services", status_code=status.HTTP_201_CREATED)
    def create_service(payload: ServiceCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.create_service(**payload.model_dump()))
        except ValueError as exc:
            raise _error(exc) from exc

    @router.patch("/services/{service_id}")
    def update_service(service_id: str, payload: ServiceUpdate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.update_service(service_id, payload.model_dump(exclude_unset=True)))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Service not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/services/{service_id}/deactivate")
    def deactivate_service(service_id: str, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.deactivate_service(service_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Service not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/services/{service_id}/packages", status_code=status.HTTP_201_CREATED)
    def create_package(service_id: str, payload: PackageCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.create_package(service_id, **payload.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Service not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    # Phase 5-7 prospects + CRM ---------------------------------------------
    @router.get("/prospects")
    def prospects(
        lead_stage: str = "", query: str = Query(default="", max_length=120),
        country: str = "", industry: str = "", min_score: int = Query(default=0, ge=0, le=100),
        limit: int = Query(default=100, ge=1, le=500), user: dict = admin,
    ):
        return _ok(items=store.list_prospects(lead_stage=lead_stage, query=query, country=country, industry=industry, min_score=min_score, limit=limit))

    @router.get("/prospects/{prospect_id}")
    def prospect(prospect_id: str, user: dict = admin):
        try:
            return _ok(item=store.get_prospect(prospect_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Prospect not found.") from exc

    @router.post("/prospects", status_code=status.HTTP_201_CREATED)
    def create_prospect(payload: ProspectCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(**store.create_prospect(**payload.model_dump()))
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/prospects/import-csv", status_code=status.HTTP_201_CREATED)
    def import_csv(payload: dict[str, Any], request: Request, user: dict = admin):
        checked(request)
        csv_text = str(payload.get("csv_text", ""))
        if len(csv_text) > 1_000_000:
            raise HTTPException(status_code=413, detail="CSV too large.")
        try:
            return _ok(**store.import_prospects_csv(
                csv_text,
                source_reference=str(payload.get("source_reference", ""))[:500],
                lead_source=str(payload.get("lead_source", "csv_import"))[:120],
                source_type=str(payload.get("source_type", "user_supplied"))[:80],
                default_country=str(payload.get("default_country", ""))[:100],
            ))
        except ValueError as exc:
            raise _error(exc) from exc

    @router.patch("/prospects/{prospect_id}")
    def update_prospect(prospect_id: str, payload: ProspectUpdate, request: Request, user: dict = admin):
        checked(request)
        changes = payload.model_dump(exclude_unset=True)
        if "suppression_status" in changes:
            changes["suppression_status"] = int(bool(changes["suppression_status"]))
        try:
            return _ok(item=store.update_prospect(prospect_id, changes))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Prospect not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/prospects/{prospect_id}/research")
    def research(prospect_id: str, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.research_prospect(prospect_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Prospect not found.") from exc

    @router.post("/prospects/{prospect_id}/score")
    def score(prospect_id: str, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.score_prospect(prospect_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Prospect not found.") from exc

    @router.post("/prospects/{prospect_id}/qualify")
    def qualify(prospect_id: str, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.qualify_prospect(prospect_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Prospect not found.") from exc

    @router.post("/prospects/{prospect_id}/match-services")
    def match_services(prospect_id: str, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(items=store.match_services(prospect_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Prospect not found.") from exc

    @router.post("/prospects/{prospect_id}/stage")
    def stage(prospect_id: str, payload: StageUpdate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.set_stage(prospect_id, payload.stage, evidence_reference=payload.evidence_reference, actor=user.get("username", "user")))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Prospect not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/prospects/{prospect_id}/contacts", status_code=status.HTTP_201_CREATED)
    def contact(prospect_id: str, payload: ContactCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.add_contact(prospect_id, **payload.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Prospect not found.") from exc

    @router.post("/prospects/{prospect_id}/interactions", status_code=status.HTTP_201_CREATED)
    def interaction(prospect_id: str, payload: InteractionCreate, request: Request, user: dict = admin):
        checked(request)
        values = payload.model_dump(by_alias=True, exclude_unset=True)
        type_ = values.pop("type", "")
        try:
            return _ok(item=store.add_interaction(prospect_id, type_=type_, **values))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Prospect not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/prospects/{prospect_id}/followups", status_code=status.HTTP_201_CREATED)
    def followup(prospect_id: str, payload: FollowupCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.schedule_followup(prospect_id, **payload.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Prospect not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    # Phase 8 proposals + documents + approvals -----------------------------
    @router.get("/proposals")
    def proposals(prospect_id: str = "", status_filter: str = Query(default="", alias="status"), limit: int = Query(default=100, ge=1, le=500), user: dict = admin):
        return _ok(items=store.list_proposals(prospect_id=prospect_id, status=status_filter, limit=limit))

    @router.get("/proposals/{proposal_id}")
    def proposal(proposal_id: str, user: dict = admin):
        try:
            return _ok(item=store.get_proposal(proposal_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Proposal not found.") from exc

    @router.post("/proposals", status_code=status.HTTP_201_CREATED)
    def create_proposal(payload: ProposalCreate, request: Request, user: dict = admin):
        checked(request)
        values = payload.model_dump()
        prospect_id = values.pop("prospect_id")
        try:
            return _ok(item=store.create_proposal(prospect_id, **values))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Prospect/service not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/proposals/{proposal_id}/approval-request", status_code=status.HTTP_201_CREATED)
    def proposal_approval_request(proposal_id: str, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.proposal_approval(proposal_id, approved_by=user.get("username", "user")))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Proposal not found.") from exc

    @router.post("/proposals/{proposal_id}/response", status_code=status.HTTP_201_CREATED)
    def proposal_response(proposal_id: str, payload: ProposalResponse, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.record_proposal_response(proposal_id, **payload.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Proposal not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/proposals/{proposal_id}/verified-contract", status_code=status.HTTP_201_CREATED)
    def verified_contract(proposal_id: str, payload: VerifiedContract, request: Request, user: dict = admin):
        checked(request)
        prospect_id = None
        try:
            prospect_id = store.get_proposal(proposal_id)["prospect_id"]
            values = payload.model_dump()
            values["proposal_id"] = proposal_id
            return _ok(item=store.record_verified_contract(prospect_id, **values))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Proposal/prospect not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.get("/documents")
    def documents(limit: int = Query(default=100, ge=1, le=500), user: dict = admin):
        # No silent private external retrieval; documents are app-created/stored.
        with store.connect() as conn:
            rows = conn.execute("SELECT id FROM documents ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return _ok(items=[store.get_document(row["id"]) for row in rows])

    @router.get("/documents/{document_id}")
    def document(document_id: str, user: dict = admin):
        try:
            return _ok(item=store.get_document(document_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Document not found.") from exc

    @router.post("/documents", status_code=status.HTTP_201_CREATED)
    def create_document(payload: dict[str, Any], request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.create_document(
                type_=str(payload.get("type", "business_document"))[:80],
                title=str(payload.get("title", ""))[:300],
                content=str(payload.get("content", ""))[:50_000],
                source=str(payload.get("source", ""))[:500],
                verified_fields=[str(v)[:120] for v in payload.get("verified_fields", [])][:50],
                prospect_id=payload.get("prospect_id"),
                project_id=payload.get("project_id"),
                owner=str(payload.get("owner", user.get("username", "user")))[:120],
                format_=str(payload.get("format", "markdown"))[:30],
            ))
        except ValueError as exc:
            raise _error(exc) from exc

    @router.get("/approvals")
    def approvals(status_filter: str = Query(default="", alias="status"), action_type: str = "", limit: int = Query(default=100, ge=1, le=500), user: dict = admin):
        return _ok(items=store.list_approvals(status=status_filter, action_type=action_type, limit=limit))

    @router.post("/approvals", status_code=status.HTTP_201_CREATED)
    def create_approval(payload: ApprovalCreate, request: Request, user: dict = admin):
        checked(request)
        return _ok(item=store.create_approval(**payload.model_dump()))

    @router.post("/approvals/{approval_id}/approve")
    def approve(approval_id: str, payload: ApprovalDecision, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.approve(approval_id, **payload.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Approval not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/approvals/{approval_id}/reject")
    def reject(approval_id: str, payload: Rejection, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.reject(approval_id, **payload.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Approval not found.") from exc

    # Phase 9 approvals + safe automation -----------------------------------
    @router.get("/automation/jobs")
    def jobs(status_filter: str = Query(default="", alias="status"), limit: int = Query(default=100, ge=1, le=500), user: dict = admin):
        return _ok(items=store.list_jobs(status=status_filter, limit=limit))

    @router.post("/automation/jobs", status_code=status.HTTP_201_CREATED)
    def schedule_job(payload: JobCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.schedule_job(**payload.model_dump()))
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/automation/run-due")
    def run_due(request: Request, limit: int = Query(default=50, ge=1, le=500), user: dict = admin):
        checked(request)
        return _ok(items=store.run_due_jobs(limit=limit))

    @router.post("/automation/stop")
    def automation_stop(request: Request, user: dict = admin):
        checked(request)
        voice_assistant.stop()
        os_environ = __import__("os").environ
        os_environ["BUSINESS_AUTOMATION_KILL_SWITCH"] = "true"
        os_environ["NORTHSTAR_AI_KILL_SWITCH"] = "true"
        orchestrator = getattr(app, "northstar_orchestrator", None)
        if orchestrator is not None:
            orchestrator.stop_all()
        return _ok(kill_switch_active=True, persistent="process environment; external render env unchanged")

    # Phase 11 projects + finance -------------------------------------------
    @router.get("/projects")
    def projects(status_filter: str = Query(default="", alias="status"), limit: int = Query(default=100, ge=1, le=500), user: dict = admin):
        return _ok(items=store.list_projects(status=status_filter, limit=limit))

    @router.post("/projects", status_code=status.HTTP_201_CREATED)
    def create_project(payload: ProjectCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.create_project(**payload.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Prospect not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.get("/projects/{project_id}")
    def project(project_id: str, user: dict = admin):
        try:
            return _ok(item=store.get_project(project_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Project not found.") from exc

    @router.patch("/projects/{project_id}")
    def update_project(project_id: str, payload: ProjectUpdate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.update_project(project_id, payload.model_dump(exclude_unset=True)))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Project not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/projects/{project_id}/verify-progress")
    def verify_progress(project_id: str, payload: VerifiedProgress, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.verify_project_progress(project_id, payload.progress, payload.evidence, payload.verified_by))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Project not found.") from exc

    @router.post("/projects/{project_id}/tasks", status_code=status.HTTP_201_CREATED)
    def add_task(project_id: str, payload: TaskCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.add_task(project_id, **payload.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Project not found.") from exc

    @router.post("/projects/{project_id}/milestones", status_code=status.HTTP_201_CREATED)
    def add_milestone(project_id: str, payload: MilestoneCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.add_milestone(project_id, **payload.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Project not found.") from exc

    @router.post("/tasks/{task_id}/update")
    def update_task(task_id: str, payload: TaskUpdate, request: Request, user: dict = admin):
        checked(request)
        changes = payload.model_dump(exclude_unset=True)
        if changes.get("status") == "done":
            raise HTTPException(status_code=400, detail="Use verified-completion; status=done alone is not verified.")
        try:
            return _ok(item=store.update_task(task_id, changes))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Task not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/tasks/{task_id}/verified-completion")
    def verified_completion(task_id: str, payload: VerifiedCompletion, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.complete_task(task_id, evidence=payload.evidence, verified_by=payload.verified_by))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Task not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.get("/finance/report")
    def finance(currency: str = Query(default="USD", min_length=3, max_length=3), user: dict = admin):
        return _ok(item=store.finance_report(currency=currency))

    @router.post("/invoices", status_code=status.HTTP_201_CREATED)
    def invoice(payload: InvoiceCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.add_invoice(**payload.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Project/prospect not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/invoices/{invoice_id}/payments", status_code=status.HTTP_201_CREATED)
    def payment(invoice_id: str, payload: PaymentCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.add_payment(invoice_id, **payload.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Invoice not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/expenses", status_code=status.HTTP_201_CREATED)
    def expense(payload: ExpenseCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=store.add_expense(**payload.model_dump()))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Project not found.") from exc
        except ValueError as exc:
            raise _error(exc) from exc

    # Phase 10 voice + notifications ----------------------------------------
    @router.post("/voice/dashboard")
    def voice_dashboard(payload: VoiceDashboardIn, request: Request, user: dict = admin):
        checked(request)
        if not getattr(app.state, "voice_limiter", None):
            app.state.voice_limiter = __import__("app").chat_limiter
        if not app.state.voice_limiter.allow(str(user["id"])):
            raise HTTPException(status_code=429, detail="Too many voice messages.")
        try:
            result = voice_assistant.answer(payload.message, user_scope=str(user["id"]))
            return _ok(**result.__dict__)
        except VoiceDisabled as exc:
            raise HTTPException(status_code=503, detail=str(exc)[:300]) from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.get("/voice/status")
    def voice_status(user: dict = admin):
        return _ok(**voice_assistant.status())

    @router.get("/voice/calls")
    def voice_calls(limit: int = Query(default=50, ge=1, le=200), user: dict = admin):
        return _ok(items=voice_assistant.list_calls(limit=limit))

    @router.get("/voice/summaries")
    def voice_summaries(limit: int = Query(default=50, ge=1, le=200), user: dict = admin):
        return _ok(items=voice_assistant.summaries(limit=limit))

    @router.get("/voice/usage")
    def voice_usage(user: dict = admin):
        return _ok(item=voice_assistant.budget.snapshot())

    @router.post("/voice/schedule", status_code=status.HTTP_201_CREATED)
    def voice_schedule(payload: VoiceCallCreate, request: Request, user: dict = admin):
        checked(request)
        try:
            return _ok(item=voice_assistant.schedule_call(**payload.model_dump()))
        except VoiceDisabled as exc:
            raise HTTPException(status_code=403, detail=str(exc)[:300]) from exc
        except ValueError as exc:
            raise _error(exc) from exc

    @router.post("/voice/stop")
    def voice_stop(request: Request, user: dict = admin):
        checked(request)
        voice_assistant.stop()
        return _ok(kill_switch_active=True)

    @router.post("/voice/pause")
    def voice_pause(request: Request, user: dict = admin):
        checked(request)
        voice_assistant.pause()
        return _ok(paused=True)

    @router.post("/voice/resume")
    def voice_resume(request: Request, user: dict = admin):
        checked(request)
        voice_assistant.resume()
        return _ok(resumed=True, kill_switch_active=voice_assistant._kill())

    @router.post("/voice/webhooks/status")
    async def voice_webhook_status(request: Request):
        # Separate provider webhook; app-level same_origin is intentionally not used.
        if not env_twilio_signature_ready():
            raise HTTPException(status_code=503, detail="Twilio webhook verification not configured.")
        raw_params = dict((await request.form()).items())
        params = {str(k): str(v) for k, v in raw_params.items()}
        signature = request.headers.get("X-Twilio-Signature", "")
        url = os_public_base_url() + "/api/voice/webhooks/status"
        from voice import verify_twilio_signature
        if not verify_twilio_signature(url, params, signature, os_environ()["TWILIO_AUTH_TOKEN"]):
            raise HTTPException(status_code=403, detail="Invalid Twilio signature.")
        payload_hash = __import__("hashlib").sha256(json_dumps(params).encode("utf-8")).hexdigest()
        event_id = params.get("CallSid") or params.get("MessageSid") or params.get("Sid")
        inserted = voice_assistant.record_webhook_once(provider="twilio", event_id=event_id, payload=params, payload_hash_value=payload_hash)
        if not inserted:
            return _ok(duplicate=True)
        # Update provider status only; no calls/messages are created by webhook.
        call_sid = params.get("CallSid", "")
        call_status = params.get("CallStatus", "")
        if call_sid:
            with store.connect() as conn:
                conn.execute("UPDATE voice_calls SET provider_call_id=?,status=?,updated_at=? WHERE provider_call_id=?", (call_sid, call_status[:60], __import__("business_os").iso(), call_sid))
        return _ok(duplicate=False)

    @router.get("/notifications")
    def notifications(limit: int = Query(default=50, ge=1, le=200), user: dict = admin):
        with store.connect() as conn:
            rows = conn.execute("SELECT * FROM notifications ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return _ok(items=[dict(row) for row in rows])

    # Phase 3 + all-agent safe registry/orchestration status -----------------
    @router.get("/agents/phase3")
    def phase3_agents(user: dict = admin):
        return _ok(note="Central registry in Phase3; business agents operate on verified BusinessOS records without external actions.")

    app.include_router(router)


def sqlite3_error() -> type[Exception]:
    import sqlite3
    return sqlite3.Error


def env_twilio_signature_ready() -> bool:
    return bool(os_environ().get("TWILIO_AUTH_TOKEN") and os_public_base_url())


def os_environ() -> dict[str, str]:
    return __import__("os").environ


def os_public_base_url() -> str:
    return (os_environ().get("PUBLIC_BASE_URL") or os_environ().get("RENDER_EXTERNAL_URL") or "").rstrip("/")


# Keep `json_dumps` local to avoid exposing BusinessStore internals.
def json_dumps(value: Any) -> str:
    import json
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))
