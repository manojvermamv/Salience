# Exact rollback trust candidate

1. Freeze the reviewed launcher and routing test patch on an isolated source commit. Build the wheel and image, retain OCI provenance, and rebuild a v2 lock for a local candidate rehearsal. Preserve the open qualification and development deployments.
2. Exercise the installed launcher's trust boundaries. Verify absent and mismatched independent pins deny before execution and a matching pin reaches the next fail-closed gate without authorizing restart. Run the candidate's routing regressions.
3. Record candidate and executor approval prerequisites, then verify the target authority and formal acceptance still fail closed. Prepare the handoff with the exact artifact digests. Defer backup and restore.
