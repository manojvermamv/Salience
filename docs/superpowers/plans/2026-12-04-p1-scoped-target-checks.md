# Scoped schedule, recovery, and alert checks

1. Create an isolated fixture database project on the qualification host and a dedicated namespace on its mTLS Temporal server. Pin the namespace UUID and reuse the installed 0065 image. Keep the registration-only slot fenced.
2. Run native schedule adoption, pause, rollback, and due admission. Run publication recovery on the original Temporal execution with the controlled local mock sink. Run the alert delivery, idempotency replay, and acknowledgment checks with fixture authority and a durable mock target.
3. Retain each result and final scope readbacks. Keep the target's production authority, positive rollback, formal gates, and real effects held.
