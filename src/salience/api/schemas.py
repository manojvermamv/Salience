from pydantic import BaseModel, Field, model_validator


from salience.intelligence.video_intent import VideoIntent


class DummyJobRequest(BaseModel):
    dry_run: bool = True
    idempotency_key: str = Field(min_length=1, max_length=255)


class JobResponse(BaseModel):
    job_id: str
    state: str
    dry_run: bool


class JobInspectionResponse(BaseModel):
    job_id: str
    trace_id: str
    audit_events: list[dict[str, object]]
    provenance_records: list[dict[str, object]]
    cost_entries: list[dict[str, object]]


class WorkspaceRequest(BaseModel):
    slug: str = Field(min_length=1, max_length=128, pattern=r"^[a-z0-9-]+$")
    display_name: str = Field(min_length=1, max_length=255)


class WorkspaceResponse(BaseModel):
    workspace_id: str
    slug: str
    display_name: str


class ContentProgramRequest(BaseModel):
    slug: str = Field(min_length=1, max_length=128, pattern=r"^[a-z0-9-]+$")
    name: str = Field(min_length=1, max_length=255)
    niche: str = Field(min_length=1)


class ContentProgramResponse(BaseModel):
    content_program_id: str
    workspace_id: str
    slug: str
    name: str
    niche: str


class AgentResponse(BaseModel):
    agent_id: str
    version: str
    status: str
    supports_sync: bool
    supports_async: bool
    runtime_id: str | None


class IntelligenceRunRequest(BaseModel):
    contract_version: str = "IntelligenceRunRequest@v1"
    workspace_id: str = Field(min_length=1)
    content_program_id: str = Field(min_length=1)
    niche: str = Field(min_length=1, max_length=500)
    video_intent: VideoIntent | None = None
    dry_run: bool = True
    idempotency_key: str = Field(min_length=1, max_length=255)

    @model_validator(mode="after")
    def require_bounded_research_topic(self) -> "IntelligenceRunRequest":
        if self.video_intent is not None:
            self.video_intent.validate_research_topic(self.niche)
        return self


class IntelligenceRunResponse(BaseModel):
    job_id: str
    state: str
    dry_run: bool
    trace_id: str
    output: dict[str, object] = Field(
        default_factory=dict,
        description=(
            "May be empty while the job runs. For a completed job that created a brief, "
            "read output.content_brief_id after the top-level state is succeeded. "
            "The nested output.state can be completed."
        ),
        examples=[{}, {"state": "completed", "content_brief_id": "5fc23823-d276-4774-8b5d-a3cb3a60199d"}],
    )


class ContentBriefResponse(BaseModel):
    brief_id: str
    content_program_id: str
    opportunity_id: str
    package_id: str
    content: dict[str, object]
    claim_ids: list[str]


class CreativeRunResponse(BaseModel):
    job_id: str
    state: str
    dry_run: bool
    trace_id: str
    output: dict[str, object] = Field(default_factory=dict)


class CreativeScriptResponse(BaseModel):
    job_id: str
    trace_id: str
    script_id: str


class CreativeAssetResponse(BaseModel):
    job_id: str
    trace_id: str
    asset_id: str


class CreativePackageResponse(BaseModel):
    job_id: str
    trace_id: str
    ready_package_id: str


class CreativeWebhookResponse(BaseModel):
    receipt_id: str
    provider_job_id: str
    state: str


class PublicationRunResponse(BaseModel):
    job_id: str
    state: str
    dry_run: bool
    trace_id: str
    output: dict[str, object] = Field(default_factory=dict)


class PublicationWebhookResponse(BaseModel):
    receipt_id: str
    publication_attempt_id: str
    state: str
