# Qualification target rollback and recovery preflight

1. Bind the already-deployed exact candidate, launch lock, route, lease owner and epoch, Docker container, PostgreSQL server and migration, and authenticated Temporal namespace and queue to fresh readbacks. Use the host observer's separate mTLS identity and read-only database login.
2. Exercise the installed rollback entry point with effects disabled and the scoped target database. Preserve independent route, runtime and persistence observations and require a stopped, expired slot to deny restart. Preserve the original scope and leave the slot fenced if a compatible approved prior artifact or populated recovery workspace is unavailable.
3. Exercise the deployed recovery boundary and retained exact-head fixture tests. Keep fixture results and live target readbacks attributable to their scope. Record approval, populated-workspace, and live authority gaps before any positive restart. Keep backup and restore deferred and formal acceptance held.

## Restricted PostgreSQL setup

If the deployment installs `pgcrypto` under a bootstrap owner and revokes default public execution, grant the digest overloads to the owner of the inventory functions. The local target uses `p1q_migration` for that role. Keep the worker login restricted to its exact-head read.

```sql
GRANT EXECUTE ON FUNCTION public.digest(text, text), public.digest(bytea, text) TO p1q_migration;
```

Verify that the inventory owner can read v12 and that the worker login is denied direct inventory execution. An empty inventory provides a scope check. A restart also needs a populated recovery workspace, its exact live route claim, independent worker readback, and a reviewed prior artifact compatible with the current head. The standalone rollback launcher needs a deployment-owned authenticated executor in addition to those readbacks.

The rollback executor's deployment composition must supply the expected v2 launch-lock digest from deployment-controlled trust. Supply it independently of the digest in the candidate bundle. The launcher compares them before loading the installed runtime or invoking the rollback verifier or executor.
