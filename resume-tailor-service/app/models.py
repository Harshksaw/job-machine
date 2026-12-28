from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, Field, computed_field, field_validator

from app.regions import HiringPriority, hiring_priority


class TailorRequest(BaseModel):
    jd_text: str
    company: str
    role: str
    job_url: str | None = None
    job_id: str | None = None
    session: str = ""


class JobSelection(BaseModel):
    job_id: str
    bullet_ids: list[str]


class ProjectSelection(BaseModel):
    project_id: str
    bullet_ids: list[str]


class Manifest(BaseModel):
    summary: str
    job_selections: list[JobSelection]
    project_selections: list[ProjectSelection]
    achievement_ids: list[str]
    skill_ids: list[str] = Field(default_factory=list)
    job_trim_priority: list[str]
    bullet_overrides: dict[str, str] = Field(default_factory=dict)


class TailorResponse(BaseModel):
    pdf_path: str
    manifest: Manifest
    pages: int
    resume_id: str | None = None


class TailoredResumeMeta(BaseModel):
    company: str
    role: str
    jd_text: str
    pdf_path: str
    manifest: Manifest
    pages: int
    created_at: str
    job_url: str | None = None
    approved: bool = False
    approved_at: str | None = None
    approved_sha256: str = ""
    has_custom_tex: bool = False


class Application(BaseModel):
    """One row of the Google-Sheet application log.

    Every cell arrives as free-form spreadsheet text, so all sheet-sourced
    fields are plain strings defaulting to "" (missing/blank cells normalize to
    "" when the application is built). ``tailored_resume_id`` is the output dir
    name of the matching tailored resume, or None when none matches.
    """

    company: str = ""
    role: str = ""
    source: str = ""
    job_url: str = ""
    status: str = ""
    fit: str = ""
    people: str = ""
    hooks: str = ""
    outreach: str = ""
    notes: str = ""
    timestamp: str = ""
    tailored_resume_id: str | None = None


PERSON_STATUSES = ("to-reach", "queued", "approved", "sent", "replied", "skip")


class Link(BaseModel):
    label: str = ""
    url: str = ""


class PersonInput(BaseModel):
    name: str
    title: str = ""
    company: str
    role: str | None = None
    job_id: str = ""
    email: str = ""
    linkedin_url: str = ""
    links: list[Link] = []
    status: str = "to-reach"
    hook: str = ""
    message: str = ""
    notes: str = ""

    @field_validator("name", "company")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("must not be blank")
        return v.strip()

    @field_validator("status")
    @classmethod
    def _known_status(cls, v: str) -> str:
        if v not in PERSON_STATUSES:
            raise ValueError(f"status must be one of {PERSON_STATUSES}")
        return v


class Person(PersonInput):
    id: str
    created_at: str
    updated_at: str


JOB_STATUSES = (
    "discovered",
    "researching",
    "ready",
    "applying",
    "applied",
    "outreach",
    "interview",
    "offer",
    "rejected",
    "skipped",
    "archived",
)
JOB_PRIORITIES = ("low", "normal", "high", "dream")
JOB_DECISIONS = ("approve", "hold", "applied")
# ``skip`` remains readable for dossiers created before low-fit review became
# the default. New generation accepts only ``apply`` or ``review``.
FIT_RECOMMENDATIONS = ("apply", "review", "skip")
EVIDENCE_STRENGTHS = ("strong", "partial", "gap")
ANSWER_STATUSES = ("draft", "approved", "submitted")


class FitEvidence(BaseModel):
    requirement: str
    strength: str
    proof: str = ""
    source_ids: list[str] = Field(default_factory=list)

    @field_validator("strength")
    @classmethod
    def _known_strength(cls, value: str) -> str:
        if value not in EVIDENCE_STRENGTHS:
            raise ValueError(f"strength must be one of {EVIDENCE_STRENGTHS}")
        return value


class FitAnalysis(BaseModel):
    score: int = Field(ge=1, le=10)
    recommendation: str
    verdict: str
    role_thesis: str = ""
    keywords: list[str] = Field(default_factory=list)
    evidence: list[FitEvidence] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    positioning: list[str] = Field(default_factory=list)

    @field_validator("recommendation")
    @classmethod
    def _known_recommendation(cls, value: str) -> str:
        if value not in FIT_RECOMMENDATIONS:
            raise ValueError(f"recommendation must be one of {FIT_RECOMMENDATIONS}")
        return value


class ApplicationAnswerInput(BaseModel):
    question: str
    answer: str = ""
    constraints: str = ""
    status: str = "draft"
    source_ids: list[str] = Field(default_factory=list)
    needs_user_input: bool = False
    clarification: str = ""

    @field_validator("question")
    @classmethod
    def _question_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("question must not be blank")
        return value.strip()

    @field_validator("status")
    @classmethod
    def _known_answer_status(cls, value: str) -> str:
        if value not in ANSWER_STATUSES:
            raise ValueError(f"status must be one of {ANSWER_STATUSES}")
        return value


class ApplicationAnswer(ApplicationAnswerInput):
    id: str
    created_at: str
    updated_at: str


FORM_FIELD_KINDS = (
    "text", "textarea", "select", "radio", "checkbox", "file",
    "email", "phone", "url", "date", "number", "other",
)


class FormField(BaseModel):
    """One field of the real application form, read by the pipeline's form_fields step."""
    label: str
    kind: str = "text"
    required: bool = False
    options: list[str] = Field(default_factory=list)

    @field_validator("label")
    @classmethod
    def _label_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("label must not be blank")
        return value.strip()

    @field_validator("kind")
    @classmethod
    def _known_kind(cls, value: str) -> str:
        if value not in FORM_FIELD_KINDS:
            raise ValueError(f"kind must be one of {FORM_FIELD_KINDS}")
        return value


class ReviewIssue(BaseModel):
    field: str
    problem: str
    fix: str = ""


class PacketReview(BaseModel):
    """The pipeline review of a packet. Agents write `pass`; it is stored as `passed`."""
    passed: bool = Field(validation_alias=AliasChoices("passed", "pass"))
    issues: list[ReviewIssue] = Field(default_factory=list)


class JobActivityInput(BaseModel):
    kind: str = "note"
    title: str
    detail: str = ""
    session: str = ""
    occurred_at: str | None = None
    external_id: str | None = None

    @field_validator("kind", "title")
    @classmethod
    def _activity_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("must not be blank")
        return value.strip()


class JobActivity(JobActivityInput):
    id: str
    created_at: str


class JobDecisionInput(BaseModel):
    decision: str
    session: str = "Inbox"

    @field_validator("decision")
    @classmethod
    def _known_decision(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in JOB_DECISIONS:
            raise ValueError(f"decision must be one of {JOB_DECISIONS}")
        return value

    @field_validator("session")
    @classmethod
    def _clean_session(cls, value: str) -> str:
        return value.strip()


class SessionEventInput(BaseModel):
    session: str
    kind: str = "note"
    title: str
    detail: str = ""
    job_id: str = ""
    occurred_at: str | None = None
    external_id: str | None = None

    @field_validator("session", "kind", "title")
    @classmethod
    def _session_event_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @field_validator("job_id")
    @classmethod
    def _clean_job_id(cls, value: str) -> str:
        return value.strip()

    @field_validator("external_id")
    @classmethod
    def _clean_external_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class SessionEvent(SessionEventInput):
    id: str
    created_at: str


class SessionSummary(BaseModel):
    session: str
    event_count: int
    last_event_at: str
    last_title: str = ""


class DiscoveryRegion(BaseModel):
    """Geographic classification and its source inputs before fit and employer review."""

    tier: Literal["A", "A2", "E", "unknown", "drop"]
    region: str = ""
    remote_scope: str = ""
    posted: str = ""


class JobWorkspaceInput(BaseModel):
    discovery_region: DiscoveryRegion | None = None
    company: str
    role: str
    job_url: str = ""
    # The employer's own application page when job_url is a board listing.
    apply_url: str = ""
    source: str = ""
    location: str = ""
    work_mode: str = ""
    compensation: str = ""
    status: str = "discovered"
    priority: str = "normal"
    fit_score: int | None = Field(default=None, ge=1, le=10)
    jd_text: str = ""
    company_context: str = ""
    why_this_role: str = ""
    # Plain text from the research-job agent: summary, apply link, gaps, what to
    # put in each form field, what only Harsh can answer, people.
    research_brief: str = ""
    notes: str = ""
    next_action: str = ""
    deadline: str = ""
    fit_analysis: FitAnalysis | None = None
    cover_letter: str = ""
    application_answers: list[ApplicationAnswer] = Field(default_factory=list)
    tailored_resume_id: str | None = None
    # Structured skip metadata so policy changes can automatically resurface affected dossiers.
    skip_reason: str = ""
    policy_version: str = ""
    # Pipeline fields (agent orchestrator); defaults keep older documents loadable.
    form_fields: list[FormField] = Field(default_factory=list)
    review: PacketReview | None = None

    @field_validator("company", "role")
    @classmethod
    def _job_identity_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @field_validator("status")
    @classmethod
    def _known_job_status(cls, value: str) -> str:
        if value not in JOB_STATUSES:
            raise ValueError(f"status must be one of {JOB_STATUSES}")
        return value

    @field_validator("priority")
    @classmethod
    def _known_priority(cls, value: str) -> str:
        if value not in JOB_PRIORITIES:
            raise ValueError(f"priority must be one of {JOB_PRIORITIES}")
        return value


class JobCaptureInput(BaseModel):
    """Small automation-friendly upsert payload for browser search sessions."""

    discovery_region: DiscoveryRegion | None = None

    company: str
    role: str
    job_url: str = ""
    source: str = ""
    location: str = ""
    work_mode: str = ""
    status: str | None = None
    fit_score: int | None = Field(default=None, ge=1, le=10)
    jd_text: str = ""
    company_context: str = ""
    why_this_role: str = ""
    notes: str = ""
    next_action: str = ""
    deadline: str = ""
    skip_reason: str = ""
    policy_version: str = ""
    session: str = ""

    @field_validator("company", "role")
    @classmethod
    def _capture_identity_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @field_validator("status")
    @classmethod
    def _known_capture_status(cls, value: str | None) -> str | None:
        if value is not None and value not in JOB_STATUSES:
            raise ValueError(f"status must be one of {JOB_STATUSES}")
        return value


class JobRevision(BaseModel):
    id: str
    reason: str
    changed_fields: list[str] = Field(default_factory=list)
    snapshot: dict[str, Any]
    created_at: str


class JobWorkspace(JobWorkspaceInput):
    id: str
    activities: list[JobActivity] = Field(default_factory=list)
    revisions: list[JobRevision] = Field(default_factory=list)
    created_at: str
    updated_at: str


class JobSummary(BaseModel):
    discovery_region: DiscoveryRegion | None = None
    reviewed_tier: str = ""
    id: str
    company: str
    role: str
    job_url: str
    source: str
    location: str
    work_mode: str = ""
    status: str
    priority: str
    fit_score: int | None
    recommendation: str | None
    next_action: str
    deadline: str
    notes: str = ""
    skip_reason: str = ""
    policy_version: str = ""
    tailored_resume_id: str | None
    has_cover_letter: bool = False
    needs_user_input: bool = False
    person_count: int = 0
    queued_person_count: int = 0
    answer_count: int
    activity_count: int
    revision_count: int
    created_at: str
    updated_at: str

    @computed_field
    @property
    def hiring_priority(self) -> HiringPriority:
        return hiring_priority(self.model_dump(exclude={"hiring_priority"}))


class FollowUpNudge(BaseModel):
    """A read-only, approval-gated application follow-up draft."""

    job_id: str
    company: str
    role: str
    application_date: str
    age_days: int
    state: str
    draft: str
    approval_required: bool = True


class GeneratedApplicationKit(BaseModel):
    analysis: FitAnalysis
    cover_letter: str = ""


class GenerateAnswerRequest(BaseModel):
    question: str
    constraints: str = ""
    session: str = ""
    options: list[str] = Field(default_factory=list)
    kind: str = "text"
    required: bool | None = None

    @field_validator("question")
    @classmethod
    def _generated_question_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("question must not be blank")
        return value.strip()


class GeneratedAnswer(BaseModel):
    answer: str = ""
    source_ids: list[str] = Field(default_factory=list)
    needs_user_input: bool = False
    clarification: str = ""

