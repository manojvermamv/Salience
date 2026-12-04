# Local P1 qualification route

**Goal.** Provision and verify a private, effects-disabled registration route on the current host. Use a fresh PostgreSQL cluster, a dedicated Temporal namespace and queue over mTLS, and a separately stored deployment trust directory. Keep the development stack online.

1. Provision PostgreSQL and Temporal in the private qualification network. Apply the image's migrations with a separate role. Limit the application login to exact-head readback and the lease login to the three route functions. Verify the Temporal namespace UUID and empty queue over mTLS.
2. Freeze the application commit, wheel, exact image, namespace and queue, route and slot IDs, and boot owner. Build the v2 control bundle against the installed runtime. Store the expected lock digest and adapter pin under deployment control. Enroll the slot with the scoped lease login.
3. Verify denied launch inputs before a claim. Start the existing routed Compose worker on the private network. Verify the registered workflow and activity pollers, matching lease owner and epoch, private ports, and zero canonical publication records. Preserve redacted evidence and the deployed configuration paths.
4. Record the independently controlled stop and active-work observer, release approval and formal acceptance as pending. Keep producer bindings empty and real effects disabled.
