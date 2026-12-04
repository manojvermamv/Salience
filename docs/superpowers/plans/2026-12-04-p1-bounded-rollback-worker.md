# Bounded rollback worker startup

1. Add an explicit production `rollback-restart-v2` branch to the worker executable. Require effects disabled, a canonical workspace, the fixed v2 launch lock, exact migration `0065`, and complete v12 inventory through the existing compatibility gate. Exit after validation without connecting to Temporal or opening a provider. Preserve the default production refusal and fixture worker behavior.
2. Verify explicit production rollback success and refusal through the worker entry point. Verify the actual compatibility gate on a populated disposable workspace where the existing fixture permits it.
3. Package the candidate and document the scope of the evidence. Target approval and independently observed route and worker readbacks remain separate requirements for the formal procedure.
