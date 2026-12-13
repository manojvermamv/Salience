# Changelog

## Unreleased

- Added revisioned creative projects, pinned provider and worker routes, approved Temporal jobs, hash-bound review and local video export checks.
- Added program ownership and versioned avatar records in migration `0066_avatar_inventory`. The optional signed fixture checks program access again at execution and delivery. Personal-media execution remains blocked.
- Restricted the generated preview bearer to the API container for new self-host builds. Existing saved deployments retain their original configuration.

- Added a fixture self-hosting launcher that builds a clean source commit, binds the API to loopback, and saves configuration and worker artifacts for repeat starts.
- Added a disposable startup and recreation smoke for authenticated health, workflow readback, and database persistence. The optional Garage service requires an existing configuration file.
- Added self-hosting and deployment guides, tested fixture API examples, and separate management and qualification references.
