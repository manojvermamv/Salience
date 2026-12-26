"""Everything that was there before the base, as one step.

This replaces the first 66 migrations. It makes only what the current code uses: workspaces and programs, jobs with
their record, research and claims, budgets and what was spent. The base's own tables come in the migrations after it.

A database from before this file has these tables already, and more: `0075_first_design_removed` takes the rest away.
"""

from alembic import op


revision = "0066_baseline"
down_revision = None
branch_labels = None
depends_on = None

STATEMENTS = (
    """\
CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public
""",
    """\
CREATE FUNCTION public.assert_audit_sequence_monotonic() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.run_id, 0));
    IF EXISTS (
        SELECT 1 FROM audit_events
        WHERE run_id = NEW.run_id AND sequence_no >= NEW.sequence_no
    ) THEN
        RAISE EXCEPTION 'audit sequence must increase for run %', NEW.run_id;
    END IF;
    RETURN NEW;
END;
$$
""",
    """\
CREATE TABLE public.agent_delegations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    parent_agent_run_id uuid NOT NULL,
    child_agent_run_id uuid NOT NULL,
    delegated_scopes jsonb DEFAULT '[]'::jsonb NOT NULL,
    delegated_authority jsonb DEFAULT '{}'::jsonb NOT NULL
)
""",
    """\
CREATE TABLE public.agent_runs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid,
    agent_version_id uuid NOT NULL,
    job_id uuid,
    parent_agent_run_id uuid,
    state character varying(32) DEFAULT 'queued'::character varying NOT NULL,
    input_payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    output_payload jsonb,
    runtime_mapping jsonb DEFAULT '{}'::jsonb NOT NULL,
    artifact_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    trace_id character varying(64) NOT NULL,
    span_id character varying(32),
    started_at timestamp with time zone,
    finished_at timestamp with time zone
)
""",
    """\
CREATE TABLE public.agent_versions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    agent_id character varying(128) NOT NULL,
    version character varying(64) NOT NULL,
    status character varying(32) DEFAULT 'enabled'::character varying NOT NULL,
    input_schema jsonb NOT NULL,
    output_schema jsonb NOT NULL,
    tool_scopes jsonb DEFAULT '[]'::jsonb NOT NULL,
    memory_scopes jsonb DEFAULT '[]'::jsonb NOT NULL,
    effect_classification character varying(64) NOT NULL,
    supports_sync boolean NOT NULL,
    supports_async boolean NOT NULL,
    timeout_seconds integer NOT NULL,
    protocol_compatibility jsonb DEFAULT '{}'::jsonb NOT NULL,
    trust_classification character varying(64) DEFAULT 'unclassified'::character varying NOT NULL,
    delegated_authority_scopes jsonb DEFAULT '[]'::jsonb NOT NULL,
    health jsonb DEFAULT '{}'::jsonb NOT NULL
)
""",
    """\
CREATE TABLE public.approval_requests (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    job_id uuid,
    policy_version_id uuid,
    effect_type character varying(128) NOT NULL,
    status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    request_context jsonb DEFAULT '{}'::jsonb NOT NULL,
    requested_by character varying(255) NOT NULL,
    decided_by character varying(255),
    decided_at timestamp with time zone,
    decision_reason text
)
""",
    """\
CREATE TABLE public.audit_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    job_id uuid,
    run_id character varying(255) NOT NULL,
    sequence_no bigint NOT NULL,
    actor_kind character varying(64) NOT NULL,
    actor_id character varying(255),
    action character varying(255) NOT NULL,
    resource_type character varying(128) NOT NULL,
    resource_id character varying(255),
    outcome character varying(64) NOT NULL,
    trace_id character varying(64) NOT NULL,
    span_id character varying(32),
    details jsonb DEFAULT '{}'::jsonb NOT NULL
)
""",
    """\
CREATE TABLE public.budget_reservations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    budget_id uuid NOT NULL,
    job_id uuid,
    external_effect_id uuid,
    reservation_key character varying(255) NOT NULL,
    estimated_amount numeric(18,6) NOT NULL,
    reserved_amount numeric(18,6) NOT NULL,
    status character varying(32) DEFAULT 'reserved'::character varying NOT NULL,
    expires_at timestamp with time zone
)
""",
    """\
CREATE TABLE public.budgets (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid,
    name character varying(128) NOT NULL,
    scope character varying(64) NOT NULL,
    currency character varying(3) DEFAULT 'USD'::character varying NOT NULL,
    limit_amount numeric(18,6) NOT NULL,
    period_start timestamp with time zone,
    period_end timestamp with time zone,
    status character varying(32) DEFAULT 'active'::character varying NOT NULL
)
""",
    """\
CREATE TABLE public.claim_evidence (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    claim_id uuid NOT NULL,
    research_evidence_id uuid NOT NULL,
    relation character varying(32) NOT NULL,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    trace_id character varying(64),
    span_id character varying(32)
)
""",
    """\
CREATE TABLE public.claims (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid NOT NULL,
    fingerprint character varying(128) NOT NULL,
    claim_text text NOT NULL,
    verification_status character varying(64) DEFAULT 'unverified'::character varying NOT NULL,
    confidence numeric(5,4) DEFAULT 0.5000 NOT NULL,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    trace_id character varying(64),
    span_id character varying(32)
)
""",
    """\
CREATE TABLE public.content_brief_versions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid NOT NULL,
    brief_key character varying(255) NOT NULL,
    version integer NOT NULL,
    topic_opportunity_id uuid NOT NULL,
    strategic_package_id uuid NOT NULL,
    strategy_version_id uuid,
    content jsonb NOT NULL,
    claim_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    trace_id character varying(64),
    span_id character varying(32)
)
""",
    """\
CREATE TABLE public.content_programs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    slug character varying(128) NOT NULL,
    name character varying(255) NOT NULL,
    niche text NOT NULL,
    constraints jsonb DEFAULT '{}'::jsonb NOT NULL,
    status character varying(32) DEFAULT 'active'::character varying NOT NULL,
    dry_run_default boolean DEFAULT true NOT NULL,
    data_classification character varying(32) DEFAULT 'internal'::character varying NOT NULL,
    retention_policy character varying(128),
    delete_after timestamp with time zone,
    domain_policy_ref character varying(255)
)
""",
    """\
CREATE TABLE public.content_queue_entries (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid NOT NULL,
    topic_opportunity_id uuid NOT NULL,
    strategy_version_id uuid,
    priority integer NOT NULL,
    status character varying(32) DEFAULT 'queued'::character varying NOT NULL,
    scheduled_for timestamp with time zone,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL
)
""",
    """\
CREATE TABLE public.cost_ledger_entries (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    budget_reservation_id uuid NOT NULL,
    job_id uuid,
    provider_name character varying(128),
    provider_reference character varying(255),
    estimated_amount numeric(18,6) NOT NULL,
    actual_amount numeric(18,6),
    currency character varying(3) DEFAULT 'USD'::character varying NOT NULL,
    usage jsonb DEFAULT '{}'::jsonb NOT NULL,
    recorded_at timestamp with time zone NOT NULL
)
""",
    """\
CREATE TABLE public.external_effects (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    job_id uuid NOT NULL,
    effect_type character varying(128) NOT NULL,
    effect_classification character varying(64) NOT NULL,
    idempotency_key character varying(255) NOT NULL,
    status character varying(32) DEFAULT 'planned'::character varying NOT NULL,
    provider_name character varying(128),
    provider_reference character varying(255),
    request_fingerprint character varying(128) NOT NULL,
    reconciliation_state jsonb DEFAULT '{}'::jsonb NOT NULL,
    effect_result jsonb,
    attempted_at timestamp with time zone,
    completed_at timestamp with time zone
)
""",
    """\
CREATE TABLE public.job_checkpoints (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    job_id uuid NOT NULL,
    sequence_no bigint NOT NULL,
    state character varying(64) NOT NULL,
    checkpoint_payload jsonb NOT NULL,
    resume_reason character varying(255),
    trace_id character varying(64) NOT NULL,
    span_id character varying(32)
)
""",
    """\
CREATE TABLE public.jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid,
    parent_job_id uuid,
    job_type character varying(128) NOT NULL,
    state character varying(32) DEFAULT 'queued'::character varying NOT NULL,
    workflow_run_id character varying(255) NOT NULL,
    task_queue character varying(128) NOT NULL,
    idempotency_key character varying(255) NOT NULL,
    input_payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    output_payload jsonb,
    retry_policy jsonb DEFAULT '{}'::jsonb NOT NULL,
    attempt integer DEFAULT 0 NOT NULL,
    max_attempts integer DEFAULT 3 NOT NULL,
    timeout_seconds integer,
    scheduled_for timestamp with time zone,
    started_at timestamp with time zone,
    finished_at timestamp with time zone,
    dry_run boolean DEFAULT true NOT NULL,
    trace_id character varying(64) NOT NULL,
    span_id character varying(32),
    policy_version_id uuid,
    budget_id uuid,
    actor_kind character varying(64) DEFAULT 'system'::character varying NOT NULL,
    actor_id character varying(255),
    delegated_authority jsonb DEFAULT '{}'::jsonb NOT NULL
)
""",
    """\
CREATE TABLE public.package_evaluations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    strategic_package_id uuid NOT NULL,
    evaluation_key character varying(128) NOT NULL,
    deterministic_score numeric(7,3) NOT NULL,
    semantic_score numeric(7,3),
    status character varying(32) DEFAULT 'evaluated'::character varying NOT NULL,
    reason text NOT NULL,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    trace_id character varying(64),
    span_id character varying(32)
)
""",
    """\
CREATE TABLE public.provenance_records (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    job_id uuid,
    artifact_id uuid,
    parent_provenance_id uuid,
    origin_type character varying(64) NOT NULL,
    source_uri text,
    source_hash character varying(128),
    verification_status character varying(64) NOT NULL,
    captured_at timestamp with time zone,
    c2pa_manifest jsonb DEFAULT '{}'::jsonb NOT NULL,
    lineage jsonb DEFAULT '{}'::jsonb NOT NULL,
    trace_id character varying(64),
    span_id character varying(32)
)
""",
    """\
CREATE TABLE public.research_evidence (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid NOT NULL,
    source_uri text NOT NULL,
    source_hash character varying(128),
    fetched_at timestamp with time zone NOT NULL,
    content jsonb NOT NULL,
    trust_level character varying(64) NOT NULL,
    verification_status character varying(64) NOT NULL,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    data_classification character varying(32) DEFAULT 'internal'::character varying NOT NULL,
    retention_policy character varying(128),
    expires_at timestamp with time zone,
    research_source_id uuid,
    research_fetch_id uuid,
    source_trust character varying(64),
    content_hash character varying(128),
    idempotency_key character varying(255),
    published_at timestamp with time zone,
    source_identity text
)
""",
    """\
CREATE TABLE public.research_fetches (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid NOT NULL,
    research_source_id uuid NOT NULL,
    resource_identity character varying(1024) NOT NULL,
    window_key character varying(255) NOT NULL,
    request_fingerprint character varying(128) NOT NULL,
    canonical_url text NOT NULL,
    raw_content_hash character varying(128),
    cursor_value character varying(1024),
    status character varying(64) NOT NULL,
    fetched_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    trace_id character varying(64),
    span_id character varying(32)
)
""",
    """\
CREATE TABLE public.research_sources (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid NOT NULL,
    source_key character varying(255) NOT NULL,
    version character varying(64) NOT NULL,
    connector character varying(128) NOT NULL,
    trust_level character varying(64) NOT NULL,
    configuration jsonb DEFAULT '{}'::jsonb NOT NULL,
    network_scope jsonb DEFAULT '[]'::jsonb NOT NULL,
    rate_limit jsonb DEFAULT '{}'::jsonb NOT NULL,
    protocol_metadata jsonb DEFAULT '{}'::jsonb NOT NULL
)
""",
    """\
CREATE TABLE public.signal_support (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    signal_id uuid NOT NULL,
    research_evidence_id uuid NOT NULL,
    research_fetch_id uuid NOT NULL,
    research_source_id uuid NOT NULL,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    trace_id character varying(64),
    span_id character varying(32)
)
""",
    """\
CREATE TABLE public.signals (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid NOT NULL,
    fingerprint character varying(128) NOT NULL,
    topic text NOT NULL,
    features jsonb DEFAULT '{}'::jsonb NOT NULL,
    feature_availability jsonb DEFAULT '{}'::jsonb NOT NULL,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    trace_id character varying(64),
    span_id character varying(32)
)
""",
    """\
CREATE TABLE public.strategic_packages (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid NOT NULL,
    topic_opportunity_id uuid NOT NULL,
    diversity_fingerprint character varying(128) NOT NULL,
    status character varying(32) DEFAULT 'candidate'::character varying NOT NULL,
    package jsonb NOT NULL,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    trace_id character varying(64),
    span_id character varying(32)
)
""",
    """\
CREATE TABLE public.strategy_versions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid NOT NULL,
    version integer NOT NULL,
    status character varying(32) DEFAULT 'provisional'::character varying NOT NULL,
    strategy jsonb NOT NULL,
    assumptions jsonb DEFAULT '[]'::jsonb NOT NULL,
    evidence_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    idempotency_key character varying(255)
)
""",
    """\
CREATE TABLE public.topic_opportunities (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    workspace_id uuid NOT NULL,
    content_program_id uuid NOT NULL,
    fingerprint character varying(128) NOT NULL,
    topic text NOT NULL,
    status character varying(32) DEFAULT 'candidate'::character varying NOT NULL,
    score numeric(7,3) NOT NULL,
    base_score numeric(7,3),
    semantic_adjustment numeric(6,3),
    supporting_signal_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    feature_availability jsonb DEFAULT '{}'::jsonb NOT NULL,
    explanation text NOT NULL,
    risks jsonb DEFAULT '[]'::jsonb NOT NULL,
    provenance jsonb DEFAULT '{}'::jsonb NOT NULL,
    trace_id character varying(64),
    span_id character varying(32)
)
""",
    """\
CREATE TABLE public.workspaces (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    tenant_id uuid,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    slug character varying(128) NOT NULL,
    display_name character varying(255) NOT NULL,
    status character varying(32) DEFAULT 'active'::character varying NOT NULL,
    data_classification character varying(32) DEFAULT 'internal'::character varying NOT NULL,
    retention_policy character varying(128),
    delete_after timestamp with time zone,
    domain_policy_ref character varying(255),
    jurisdiction_refs jsonb DEFAULT '{}'::jsonb NOT NULL,
    attributes jsonb DEFAULT '{}'::jsonb NOT NULL
)
""",
    """\
ALTER TABLE ONLY public.agent_delegations
    ADD CONSTRAINT agent_delegations_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.agent_runs
    ADD CONSTRAINT agent_runs_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.agent_versions
    ADD CONSTRAINT agent_versions_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.approval_requests
    ADD CONSTRAINT approval_requests_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.budget_reservations
    ADD CONSTRAINT budget_reservations_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.budgets
    ADD CONSTRAINT budgets_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.claim_evidence
    ADD CONSTRAINT claim_evidence_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.claims
    ADD CONSTRAINT claims_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.content_brief_versions
    ADD CONSTRAINT content_brief_versions_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.content_programs
    ADD CONSTRAINT content_programs_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.content_queue_entries
    ADD CONSTRAINT content_queue_entries_content_program_id_topic_opportunity__key UNIQUE (content_program_id, topic_opportunity_id)
""",
    """\
ALTER TABLE ONLY public.content_queue_entries
    ADD CONSTRAINT content_queue_entries_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.cost_ledger_entries
    ADD CONSTRAINT cost_ledger_entries_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.external_effects
    ADD CONSTRAINT external_effects_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.job_checkpoints
    ADD CONSTRAINT job_checkpoints_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_workflow_run_id_key UNIQUE (workflow_run_id)
""",
    """\
ALTER TABLE ONLY public.package_evaluations
    ADD CONSTRAINT package_evaluations_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.provenance_records
    ADD CONSTRAINT provenance_records_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.research_evidence
    ADD CONSTRAINT research_evidence_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.research_fetches
    ADD CONSTRAINT research_fetches_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.research_sources
    ADD CONSTRAINT research_sources_content_program_id_source_key_version_key UNIQUE (content_program_id, source_key, version)
""",
    """\
ALTER TABLE ONLY public.research_sources
    ADD CONSTRAINT research_sources_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.signal_support
    ADD CONSTRAINT signal_support_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.signals
    ADD CONSTRAINT signals_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.strategic_packages
    ADD CONSTRAINT strategic_packages_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.strategy_versions
    ADD CONSTRAINT strategy_versions_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.topic_opportunities
    ADD CONSTRAINT topic_opportunities_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.agent_delegations
    ADD CONSTRAINT uq_agent_delegations_parent_child UNIQUE (parent_agent_run_id, child_agent_run_id)
""",
    """\
ALTER TABLE ONLY public.agent_versions
    ADD CONSTRAINT uq_agent_versions_agent_version UNIQUE (agent_id, version)
""",
    """\
ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT uq_audit_events_run_sequence UNIQUE (run_id, sequence_no)
""",
    """\
ALTER TABLE ONLY public.budget_reservations
    ADD CONSTRAINT uq_budget_reservations_budget_key UNIQUE (budget_id, reservation_key)
""",
    """\
ALTER TABLE ONLY public.budgets
    ADD CONSTRAINT uq_budgets_workspace_name UNIQUE (workspace_id, name)
""",
    """\
ALTER TABLE ONLY public.claim_evidence
    ADD CONSTRAINT uq_claim_evidence_relation UNIQUE (claim_id, research_evidence_id, relation)
""",
    """\
ALTER TABLE ONLY public.claims
    ADD CONSTRAINT uq_claims_program_fingerprint UNIQUE (content_program_id, fingerprint)
""",
    """\
ALTER TABLE ONLY public.content_brief_versions
    ADD CONSTRAINT uq_content_brief_versions_program_key_version UNIQUE (content_program_id, brief_key, version)
""",
    """\
ALTER TABLE ONLY public.content_programs
    ADD CONSTRAINT uq_content_programs_workspace_slug UNIQUE (workspace_id, slug)
""",
    """\
ALTER TABLE ONLY public.external_effects
    ADD CONSTRAINT uq_external_effects_workspace_idempotency UNIQUE (workspace_id, idempotency_key)
""",
    """\
ALTER TABLE ONLY public.job_checkpoints
    ADD CONSTRAINT uq_job_checkpoints_job_sequence UNIQUE (job_id, sequence_no)
""",
    """\
ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT uq_jobs_workspace_idempotency UNIQUE (workspace_id, idempotency_key)
""",
    """\
ALTER TABLE ONLY public.package_evaluations
    ADD CONSTRAINT uq_package_evaluations_package_key UNIQUE (strategic_package_id, evaluation_key)
""",
    """\
ALTER TABLE ONLY public.research_evidence
    ADD CONSTRAINT uq_research_evidence_program_idempotency UNIQUE (content_program_id, idempotency_key)
""",
    """\
ALTER TABLE ONLY public.research_fetches
    ADD CONSTRAINT uq_research_fetch_source_resource_window UNIQUE (research_source_id, resource_identity, window_key)
""",
    """\
ALTER TABLE ONLY public.signal_support
    ADD CONSTRAINT uq_signal_support_lineage UNIQUE (signal_id, research_evidence_id, research_fetch_id)
""",
    """\
ALTER TABLE ONLY public.signals
    ADD CONSTRAINT uq_signals_program_fingerprint UNIQUE (content_program_id, fingerprint)
""",
    """\
ALTER TABLE ONLY public.strategic_packages
    ADD CONSTRAINT uq_strategic_packages_opportunity_fingerprint UNIQUE (topic_opportunity_id, diversity_fingerprint)
""",
    """\
ALTER TABLE ONLY public.strategy_versions
    ADD CONSTRAINT uq_strategy_versions_program_idempotency UNIQUE (content_program_id, idempotency_key)
""",
    """\
ALTER TABLE ONLY public.strategy_versions
    ADD CONSTRAINT uq_strategy_versions_program_version UNIQUE (content_program_id, version)
""",
    """\
ALTER TABLE ONLY public.topic_opportunities
    ADD CONSTRAINT uq_topic_opportunities_program_fingerprint UNIQUE (content_program_id, fingerprint)
""",
    """\
ALTER TABLE ONLY public.workspaces
    ADD CONSTRAINT workspaces_pkey PRIMARY KEY (id)
""",
    """\
ALTER TABLE ONLY public.workspaces
    ADD CONSTRAINT workspaces_slug_key UNIQUE (slug)
""",
    """\
CREATE INDEX ix_approval_requests_job_id ON public.approval_requests USING btree (job_id)
""",
    """\
CREATE INDEX ix_approval_requests_policy_version_id ON public.approval_requests USING btree (policy_version_id)
""",
    """\
CREATE INDEX ix_approval_requests_tenant_id ON public.approval_requests USING btree (tenant_id)
""",
    """\
CREATE INDEX ix_approval_requests_workspace_id ON public.approval_requests USING btree (workspace_id)
""",
    """\
CREATE INDEX ix_audit_events_job_id ON public.audit_events USING btree (job_id)
""",
    """\
CREATE INDEX ix_audit_events_run_id ON public.audit_events USING btree (run_id)
""",
    """\
CREATE INDEX ix_audit_events_tenant_id ON public.audit_events USING btree (tenant_id)
""",
    """\
CREATE INDEX ix_audit_events_trace_id ON public.audit_events USING btree (trace_id)
""",
    """\
CREATE INDEX ix_audit_events_workspace_id ON public.audit_events USING btree (workspace_id)
""",
    """\
CREATE INDEX ix_budget_reservations_budget_id ON public.budget_reservations USING btree (budget_id)
""",
    """\
CREATE INDEX ix_budget_reservations_external_effect_id ON public.budget_reservations USING btree (external_effect_id)
""",
    """\
CREATE INDEX ix_budget_reservations_job_id ON public.budget_reservations USING btree (job_id)
""",
    """\
CREATE INDEX ix_budget_reservations_tenant_id ON public.budget_reservations USING btree (tenant_id)
""",
    """\
CREATE INDEX ix_budgets_content_program_id ON public.budgets USING btree (content_program_id)
""",
    """\
CREATE INDEX ix_budgets_tenant_id ON public.budgets USING btree (tenant_id)
""",
    """\
CREATE INDEX ix_budgets_workspace_id ON public.budgets USING btree (workspace_id)
""",
    """\
CREATE INDEX ix_content_brief_versions_program ON public.content_brief_versions USING btree (content_program_id)
""",
    """\
CREATE INDEX ix_content_programs_tenant_id ON public.content_programs USING btree (tenant_id)
""",
    """\
CREATE INDEX ix_content_programs_workspace_id ON public.content_programs USING btree (workspace_id)
""",
    """\
CREATE INDEX ix_cost_ledger_entries_budget_reservation_id ON public.cost_ledger_entries USING btree (budget_reservation_id)
""",
    """\
CREATE INDEX ix_cost_ledger_entries_job_id ON public.cost_ledger_entries USING btree (job_id)
""",
    """\
CREATE INDEX ix_cost_ledger_entries_tenant_id ON public.cost_ledger_entries USING btree (tenant_id)
""",
    """\
CREATE INDEX ix_external_effects_job_id ON public.external_effects USING btree (job_id)
""",
    """\
CREATE INDEX ix_external_effects_tenant_id ON public.external_effects USING btree (tenant_id)
""",
    """\
CREATE INDEX ix_external_effects_workspace_id ON public.external_effects USING btree (workspace_id)
""",
    """\
CREATE INDEX ix_job_checkpoints_job_id ON public.job_checkpoints USING btree (job_id)
""",
    """\
CREATE INDEX ix_job_checkpoints_tenant_id ON public.job_checkpoints USING btree (tenant_id)
""",
    """\
CREATE INDEX ix_jobs_content_program_id ON public.jobs USING btree (content_program_id)
""",
    """\
CREATE INDEX ix_jobs_parent_job_id ON public.jobs USING btree (parent_job_id)
""",
    """\
CREATE INDEX ix_jobs_scheduled_for ON public.jobs USING btree (scheduled_for)
""",
    """\
CREATE INDEX ix_jobs_tenant_id ON public.jobs USING btree (tenant_id)
""",
    """\
CREATE INDEX ix_jobs_trace_id ON public.jobs USING btree (trace_id)
""",
    """\
CREATE INDEX ix_jobs_workspace_id ON public.jobs USING btree (workspace_id)
""",
    """\
CREATE INDEX ix_provenance_records_artifact_id ON public.provenance_records USING btree (artifact_id)
""",
    """\
CREATE INDEX ix_provenance_records_job_id ON public.provenance_records USING btree (job_id)
""",
    """\
CREATE INDEX ix_provenance_records_parent_provenance_id ON public.provenance_records USING btree (parent_provenance_id)
""",
    """\
CREATE INDEX ix_provenance_records_tenant_id ON public.provenance_records USING btree (tenant_id)
""",
    """\
CREATE INDEX ix_provenance_records_trace_id ON public.provenance_records USING btree (trace_id)
""",
    """\
CREATE INDEX ix_provenance_records_workspace_id ON public.provenance_records USING btree (workspace_id)
""",
    """\
CREATE INDEX ix_research_evidence_program ON public.research_evidence USING btree (content_program_id)
""",
    """\
CREATE INDEX ix_research_fetches_program ON public.research_fetches USING btree (content_program_id)
""",
    """\
CREATE INDEX ix_research_sources_program ON public.research_sources USING btree (content_program_id)
""",
    """\
CREATE INDEX ix_signals_program ON public.signals USING btree (content_program_id)
""",
    """\
CREATE INDEX ix_topic_opportunities_program ON public.topic_opportunities USING btree (content_program_id)
""",
    """\
CREATE INDEX ix_workspaces_tenant_id ON public.workspaces USING btree (tenant_id)
""",
    """\
CREATE UNIQUE INDEX uq_avatar_scope_content_programs ON public.content_programs USING btree (workspace_id, id)
""",
    """\
CREATE TRIGGER audit_sequence_monotonic BEFORE INSERT ON public.audit_events FOR EACH ROW EXECUTE FUNCTION public.assert_audit_sequence_monotonic()
""",
    """\
ALTER TABLE ONLY public.agent_delegations
    ADD CONSTRAINT agent_delegations_child_agent_run_id_fkey FOREIGN KEY (child_agent_run_id) REFERENCES public.agent_runs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.agent_delegations
    ADD CONSTRAINT agent_delegations_parent_agent_run_id_fkey FOREIGN KEY (parent_agent_run_id) REFERENCES public.agent_runs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.agent_runs
    ADD CONSTRAINT agent_runs_agent_version_id_fkey FOREIGN KEY (agent_version_id) REFERENCES public.agent_versions(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.agent_runs
    ADD CONSTRAINT agent_runs_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.agent_runs
    ADD CONSTRAINT agent_runs_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE SET NULL
""",
    """\
ALTER TABLE ONLY public.agent_runs
    ADD CONSTRAINT agent_runs_parent_agent_run_id_fkey FOREIGN KEY (parent_agent_run_id) REFERENCES public.agent_runs(id)
""",
    """\
ALTER TABLE ONLY public.agent_runs
    ADD CONSTRAINT agent_runs_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.approval_requests
    ADD CONSTRAINT approval_requests_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE SET NULL
""",
    """\
ALTER TABLE ONLY public.approval_requests
    ADD CONSTRAINT approval_requests_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE SET NULL
""",
    """\
ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.budget_reservations
    ADD CONSTRAINT budget_reservations_budget_id_fkey FOREIGN KEY (budget_id) REFERENCES public.budgets(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.budget_reservations
    ADD CONSTRAINT budget_reservations_external_effect_id_fkey FOREIGN KEY (external_effect_id) REFERENCES public.external_effects(id) ON DELETE SET NULL
""",
    """\
ALTER TABLE ONLY public.budget_reservations
    ADD CONSTRAINT budget_reservations_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE SET NULL
""",
    """\
ALTER TABLE ONLY public.budgets
    ADD CONSTRAINT budgets_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.budgets
    ADD CONSTRAINT budgets_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.claim_evidence
    ADD CONSTRAINT claim_evidence_claim_id_fkey FOREIGN KEY (claim_id) REFERENCES public.claims(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.claim_evidence
    ADD CONSTRAINT claim_evidence_research_evidence_id_fkey FOREIGN KEY (research_evidence_id) REFERENCES public.research_evidence(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.claims
    ADD CONSTRAINT claims_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.claims
    ADD CONSTRAINT claims_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.content_brief_versions
    ADD CONSTRAINT content_brief_versions_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.content_brief_versions
    ADD CONSTRAINT content_brief_versions_strategic_package_id_fkey FOREIGN KEY (strategic_package_id) REFERENCES public.strategic_packages(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.content_brief_versions
    ADD CONSTRAINT content_brief_versions_strategy_version_id_fkey FOREIGN KEY (strategy_version_id) REFERENCES public.strategy_versions(id) ON DELETE SET NULL
""",
    """\
ALTER TABLE ONLY public.content_brief_versions
    ADD CONSTRAINT content_brief_versions_topic_opportunity_id_fkey FOREIGN KEY (topic_opportunity_id) REFERENCES public.topic_opportunities(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.content_brief_versions
    ADD CONSTRAINT content_brief_versions_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.content_programs
    ADD CONSTRAINT content_programs_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.content_queue_entries
    ADD CONSTRAINT content_queue_entries_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.content_queue_entries
    ADD CONSTRAINT content_queue_entries_strategy_version_id_fkey FOREIGN KEY (strategy_version_id) REFERENCES public.strategy_versions(id) ON DELETE SET NULL
""",
    """\
ALTER TABLE ONLY public.content_queue_entries
    ADD CONSTRAINT content_queue_entries_topic_opportunity_id_fkey FOREIGN KEY (topic_opportunity_id) REFERENCES public.topic_opportunities(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.content_queue_entries
    ADD CONSTRAINT content_queue_entries_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.cost_ledger_entries
    ADD CONSTRAINT cost_ledger_entries_budget_reservation_id_fkey FOREIGN KEY (budget_reservation_id) REFERENCES public.budget_reservations(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.cost_ledger_entries
    ADD CONSTRAINT cost_ledger_entries_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE SET NULL
""",
    """\
ALTER TABLE ONLY public.external_effects
    ADD CONSTRAINT external_effects_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.external_effects
    ADD CONSTRAINT external_effects_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.job_checkpoints
    ADD CONSTRAINT job_checkpoints_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_budget_id_fkey FOREIGN KEY (budget_id) REFERENCES public.budgets(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_parent_job_id_fkey FOREIGN KEY (parent_job_id) REFERENCES public.jobs(id)
""",
    """\
ALTER TABLE ONLY public.jobs
    ADD CONSTRAINT jobs_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.package_evaluations
    ADD CONSTRAINT package_evaluations_strategic_package_id_fkey FOREIGN KEY (strategic_package_id) REFERENCES public.strategic_packages(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.provenance_records
    ADD CONSTRAINT provenance_records_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.jobs(id) ON DELETE SET NULL
""",
    """\
ALTER TABLE ONLY public.provenance_records
    ADD CONSTRAINT provenance_records_parent_provenance_id_fkey FOREIGN KEY (parent_provenance_id) REFERENCES public.provenance_records(id) ON DELETE SET NULL
""",
    """\
ALTER TABLE ONLY public.provenance_records
    ADD CONSTRAINT provenance_records_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.research_evidence
    ADD CONSTRAINT research_evidence_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.research_evidence
    ADD CONSTRAINT research_evidence_research_fetch_id_fkey FOREIGN KEY (research_fetch_id) REFERENCES public.research_fetches(id) ON DELETE SET NULL
""",
    """\
ALTER TABLE ONLY public.research_evidence
    ADD CONSTRAINT research_evidence_research_source_id_fkey FOREIGN KEY (research_source_id) REFERENCES public.research_sources(id) ON DELETE SET NULL
""",
    """\
ALTER TABLE ONLY public.research_evidence
    ADD CONSTRAINT research_evidence_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.research_fetches
    ADD CONSTRAINT research_fetches_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.research_fetches
    ADD CONSTRAINT research_fetches_research_source_id_fkey FOREIGN KEY (research_source_id) REFERENCES public.research_sources(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.research_fetches
    ADD CONSTRAINT research_fetches_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.research_sources
    ADD CONSTRAINT research_sources_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.research_sources
    ADD CONSTRAINT research_sources_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.signal_support
    ADD CONSTRAINT signal_support_research_evidence_id_fkey FOREIGN KEY (research_evidence_id) REFERENCES public.research_evidence(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.signal_support
    ADD CONSTRAINT signal_support_research_fetch_id_fkey FOREIGN KEY (research_fetch_id) REFERENCES public.research_fetches(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.signal_support
    ADD CONSTRAINT signal_support_research_source_id_fkey FOREIGN KEY (research_source_id) REFERENCES public.research_sources(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.signal_support
    ADD CONSTRAINT signal_support_signal_id_fkey FOREIGN KEY (signal_id) REFERENCES public.signals(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.signals
    ADD CONSTRAINT signals_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.signals
    ADD CONSTRAINT signals_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.strategic_packages
    ADD CONSTRAINT strategic_packages_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.strategic_packages
    ADD CONSTRAINT strategic_packages_topic_opportunity_id_fkey FOREIGN KEY (topic_opportunity_id) REFERENCES public.topic_opportunities(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.strategic_packages
    ADD CONSTRAINT strategic_packages_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.strategy_versions
    ADD CONSTRAINT strategy_versions_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.strategy_versions
    ADD CONSTRAINT strategy_versions_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
    """\
ALTER TABLE ONLY public.topic_opportunities
    ADD CONSTRAINT topic_opportunities_content_program_id_fkey FOREIGN KEY (content_program_id) REFERENCES public.content_programs(id) ON DELETE CASCADE
""",
    """\
ALTER TABLE ONLY public.topic_opportunities
    ADD CONSTRAINT topic_opportunities_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE RESTRICT
""",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("The baseline cannot be taken back. Restore a backup, or make a new database.")
