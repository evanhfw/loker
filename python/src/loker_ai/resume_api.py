"""FastAPI routes for Resume Studio AI workflows (internal, called by Go API)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from .resume_workflow import ResumeTailorWorkflow, ResumeWorkflowError

router = APIRouter(prefix="/api/v1/ai/resume", tags=["resume"])


class FactModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=80)
    kind: str = Field(default="experience", max_length=40)
    organization: str | None = Field(default=None, max_length=300)
    title: str | None = Field(default=None, max_length=300)
    location: str | None = Field(default=None, max_length=300)
    start_date: str | None = Field(default=None, max_length=40)
    end_date: str | None = Field(default=None, max_length=40)
    is_current: bool = False
    bullets: list[str] = Field(default_factory=list, max_length=50)
    skills: list[str] = Field(default_factory=list, max_length=100)
    verified: bool = True
    deleted_at: Any | None = None


class ResumeBaseRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user_id: str | None = Field(default=None, max_length=80)
    queue_job_id: str | None = Field(default=None, max_length=80)
    job_key: int | None = None
    job: dict[str, Any] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("job", "job_snapshot"),
    )
    custom_jd: str | None = Field(default=None, max_length=20_000)
    target_title: str | None = Field(default=None, max_length=200)
    facts: list[FactModel] = Field(default_factory=list, max_length=200)
    profile: dict[str, Any] = Field(default_factory=dict)
    preferences: dict[str, Any] = Field(default_factory=dict)


class PlanRequest(ResumeBaseRequest):
    pass


class DraftRequest(ResumeBaseRequest):
    plan: dict[str, Any] = Field(default_factory=dict)


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    facts: list[FactModel] = Field(default_factory=list, max_length=200)
    content: dict[str, Any] = Field(default_factory=dict)


class RenderRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    content: dict[str, Any] = Field(default_factory=dict)
    tenant: str | None = Field(default="loker", max_length=80)


def _workflow(request: Request) -> ResumeTailorWorkflow:
    workflow = getattr(request.app.state, "resume_workflow", None)
    if workflow is None:
        raise ResumeWorkflowError("resume_workflow_unavailable", status_code=503)
    return workflow


@router.post("/plan")
def plan_resume(payload: PlanRequest, request: Request) -> dict[str, Any]:
    workflow = _workflow(request)
    facts = [fact.model_dump() for fact in payload.facts]
    plan = workflow.plan(
        {
            "job_key": payload.job_key,
            "job": payload.job,
            "custom_jd": payload.custom_jd,
            "target_title": payload.target_title,
            "facts": facts,
            "profile": payload.profile,
            "preferences": payload.preferences,
        },
        user_id=payload.user_id,
        queue_job_id=payload.queue_job_id,
    )
    return {"plan": plan}


@router.post("/draft")
def draft_resume(payload: DraftRequest, request: Request) -> dict[str, Any]:
    workflow = _workflow(request)
    facts = [fact.model_dump() for fact in payload.facts]
    content, fact_check = workflow.draft(
        {
            "job_key": payload.job_key,
            "job": payload.job,
            "custom_jd": payload.custom_jd,
            "target_title": payload.target_title,
            "facts": facts,
            "profile": payload.profile,
            "preferences": payload.preferences,
            "plan": payload.plan,
        },
        user_id=payload.user_id,
        queue_job_id=payload.queue_job_id,
    )
    return {"content": content, "fact_check": fact_check}


@router.post("/verify")
def verify_resume(payload: VerifyRequest, request: Request) -> dict[str, Any]:
    workflow = _workflow(request)
    fact_check = workflow.verify(
        payload.content,
        [fact.model_dump() for fact in payload.facts],
    )
    return {"fact_check": fact_check}


@router.post("/render/html")
def render_resume_html(payload: RenderRequest, request: Request) -> Response:
    workflow = _workflow(request)
    markup = workflow.render_html(payload.content, tenant=payload.tenant)
    return Response(
        content=markup,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"},
    )


@router.post("/render/pdf")
def render_resume_pdf(payload: RenderRequest, request: Request) -> Response:
    workflow = _workflow(request)
    pdf = workflow.render_pdf(payload.content, tenant=payload.tenant)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": 'inline; filename="resume.pdf"',
        },
    )


def workflow_error_response(exc: ResumeWorkflowError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"error": exc.code})
