# Structured video intent

1. Reproduce the missing requirement at the API, research agent, package, and immutable brief boundaries. Keep the research topic short and pass the original production requirements separately.
2. Persist a versioned intent in the canonical job and Temporal request. Record research questions with their locale, carry the exact intent through strategy, and select only format-compatible concepts. Keep existing niche-only entry points and Temporal histories compatible.
3. Fail closed on production paths until an adapter and review workflow can substantiate the requested video properties. Verify a durable denial and zero submission for an unsupported request.
4. Test the intake, evidence lineage, format preservation, denial and legacy compatibility on the disposable stack. A subsequent isolated renderer qualification must demonstrate real shot motion, continuity, sound, rights and semantic review on exported footage before enabling structured production.

The effects-disabled fixture intake accepts an optional `video_intent` on `POST /v1/intelligence/runs`. The authenticated legacy fixture route accepts the same object alongside its governed goal and cycle request. Keep the niche to the research topic and put production requirements in the intent.

```json
{
  "contract_version": "VideoIntent@v1",
  "objective": "Show an office worker checking soil before watering a desk plant",
  "visual_style": "live_action_style",
  "audience": "desk plant owners",
  "language": "en",
  "region": "GB",
  "duration_seconds": 35,
  "required_actions": ["Show Maya speaking and checking the soil", "Show water draining"],
  "requires_subject_motion": true,
  "allow_still_fallback": false
}
```

Research connectors with the structured interface receive the topic, locale, audience and questions. Existing connectors report topic-only retrieval. The fixture path does not verify claim-level evidence or provide localized live retrieval. An empty structured result records `video_research_no_findings`. The versioned intent and research plan are retained in the brief when research returns findings.

Creative production records `video_intent_production_unavailable` before invoking any writer, allocating budget or submitting a provider job. To enable a real footage test, wire an approved production adapter and a review of the exact exported asset against the brief. Review required action coverage, within-shot subject motion, continuity, dialogue, audio and rights. Record a failed or held review until these criteria have evidence.

## Research-driven concepts

Use canonical observations for structured package choices. Preserve their evidence IDs and review status. The user's format, duration, actions and motion requirements remain authoritative. Research titles can suggest a focus. Review source text before promoting it to narration or production instructions. Treat generic local previews as fixtures. Report an explicit block when production cannot satisfy the brief.

## Deployment and evidence wiring

1. Pass the existing research settings through the deployable Compose worker. Keep offline fixtures as the default. Keep the authenticated legacy fixture worker offline.
2. Bind structured package observations to the selected opportunity's canonical signals. Verify that the package's evidence resolves through the same source and fetch lineage as the brief. Hold when that opportunity has no observations from the current run.
3. Exercise the Compose configuration and the API-to-brief path with a multi-item feed over the isolated PostgreSQL and Temporal stack.
4. Implement claim proposals and review against exact source excerpts before factual scripting. Add configurable search adapters for broader discovery. Then qualify a shot-aware renderer and review actual exported footage before enabling rendering for structured briefs.

## Claim proposals and production preparation

1. Carry bounded exact source excerpts into a review queue in the immutable brief. Store each proposal and supporting evidence link in PostgreSQL; source text alone grants no factual authority.
2. Produce a shot plan from the exact intent and retain the review requirements when there is no qualified renderer. Keep the existing render denial until an approved adapter can produce and validate actual footage.
3. Verify the handoff from research to claim proposal and production preparation in the isolated fixture stack. Qualify real search and render endpoints separately when their configuration and test resources are available.

For local review verification, save the creative job's `production_plan` object as JSON and run `content creative verify-review --plan PLAN.json --asset VIDEO.mp4 --review REVIEW.json`. The review uses `VideoReview@v1`, SHA-256 values for the canonical plan JSON and exact media bytes, and one `pass` or `fail` entry with evidence per required check. The verifier checks identity and completeness. The evidence entries still require examination by the review authority.

## Resume from an existing research job

The initial request can return `state=running` with an empty `output`. Poll `GET /v1/intelligence/runs/{job_id}`. When the outer `state` is `succeeded`, read `output.content_brief_id`. The nested `output.state` can be `completed`. The brief response itself uses `brief_id`.

Set `SALIENCE_CONTROL_URL` to the API base and use an already-authorized token with `SALIENCE_CONTROL_SCOPES=control:read`. Run `content intelligence resume-brief JOB_ID` to print the existing brief and lineage together. The command issues only GET requests. Compare the full `brief.content.video_intent` with the submitted intent, including ordered actions, and inspect the lineage and claim review queue before any creative request. A claim proposed for review does not authorize it for narration.

For a new structured run, pass the intent object with `IntelligenceClient.start(video_intent=intent, ...)` or `content intelligence start --video-intent-json INTENT.json` alongside the normal workspace, program, niche and idempotency arguments. Keep `dry_run` set for preview testing.
