# AWS P1 qualification infrastructure

An optional Terraform module (1.11 or later) that prepares the ECS side of a routed-publication qualification target on AWS. Development, the fixture stack and the base contract do not need it; a self-hosted target works too. The full worker procedure (launch, stop, lease transfer, rollback, schedules, acceptance) is in the [routed publication runbook](../../../docs/dev/routed-publication.md).

Files: `main.tf`, `iam.tf`, `variables.tf`, `outputs.tf`, `versions.tf` and `tests/qualification.tftest.hcl` (mocked AWS provider).

In an isolated account in `us-east-1` it creates an immutable ECR repository, an ECS cluster and a CloudWatch log group. With the optional `worker` input it registers one Fargate task definition for one approved slot and emits a `run_task` request for the operator to review. Outputs: `ecr_repository_url`, `cluster_arn`, `worker_role_arn`, `run_task`.

## 1. Bootstrap

In your own Terraform root, configure a state backend and an AWS provider pinned to the isolated account. `owners` takes three distinct identifiers (operator, evidence producer, auditor); they only tag resources. Signing keys and the signed manifest go through the acceptance process, not Terraform.

```hcl
provider "aws" {
  region              = "us-east-1"
  allowed_account_ids = [var.qualification_account_id]
}

module "p1_qualification" {
  source         = "./deployment/v4/qualification-aws"
  aws_account_id = var.qualification_account_id
  owners         = var.qualification_owners
}
```

Review the plan before applying. If the repository, cluster or log group already exist, import them first into `module.p1_qualification.aws_ecr_repository.candidate`, `module.p1_qualification.aws_ecs_cluster.qualification` and `module.p1_qualification.aws_cloudwatch_log_group.worker` (import IDs: repository name, cluster name, log group name).

## 2. Register the task definition

After the run scope is approved, add `worker = var.qualification_worker` to the module call. Its fields ([variables.tf](variables.tf)) and what to prepare for each:

| Field | Prepare |
| --- | --- |
| `image_digest` | Push the approved candidate; take the linux/amd64 manifest digest from ECR |
| `route_id`, `slot_id`, `owner_id` | UUIDs bound to the candidate launch lock |
| `database_secret_arn`, `database_kms_key_arn` | Private PostgreSQL 17 primary at the candidate head (`0067_base_contract`), scoped runtime role, TLS-verified URL in Secrets Manager; injected as `DATABASE_URL` |
| `route_authority_database_secret_arn`, `route_authority_database_kms_key_arn` | Separate login for the slot's route-authority adapter, its own secret; injected as `SALIENCE_ROUTE_AUTHORITY_DATABASE_URL`. The two KMS keys may be the same |
| `control`, `trust` (`file_system_id`, `access_point_id`) | Two separately governed EFS access points holding the files listed in the runbook (section 2). Mounted read-only with IAM auth and TLS. Allow `worker_role_arn` to mount them; keep write access with the release and deployment-trust owners |
| `private_subnet_ids`, `security_group_id` | Private subnets and a dedicated group in one VPC. No public IP. Egress only to ECR API, ECR Docker, ECR S3 layers, CloudWatch Logs, Secrets Manager, EFS mount targets, the database and the private Temporal endpoint |

The database owner supplies the CA trust for the server certificate. Stage the route authority, the approved adapter and the independent lock and source pins; supply Temporal authentication through the adapter. Use identities outside the task for infrastructure administration, task stops and evidence collection; the task role only mounts EFS.

## 3. Run the task

`run_task` requests one task with ECS Exec disabled and no public IP. Expose it from your root, review it, then run it yourself during the approved window:

```hcl
output "p1_run_task" { value = module.p1_qualification.run_task }
```

```bash
terraform output -json p1_run_task > run-task.json
aws ecs run-task --cli-input-json file://run-task.json
```

Bind the returned task ARN to the boot owner and verify the manifest and current route before continuing with the runbook. Replacing the slot needs a new approved boot owner and the fenced transfer.

## 4. Check locally

The tests use a mocked provider, so account permissions, endpoint reachability and the adapter still need live readbacks.

```bash
terraform -chdir=deployment/v4/qualification-aws init -backend=false
terraform -chdir=deployment/v4/qualification-aws fmt -check -recursive
terraform -chdir=deployment/v4/qualification-aws validate
terraform -chdir=deployment/v4/qualification-aws test
```

## 5. Enroll a schedule action

In the separate lease database, as owner, install once and in order: [qualification-route-schema.sql](../qualification-route-schema.sql), [qualification-schedule-authority.sql](../qualification-schedule-authority.sql), [qualification-schedule-dispatch.sql](../qualification-schedule-dispatch.sql). Each slot has its own runtime login. Besides its lease functions, grant it:

```sql
GRANT EXECUTE ON FUNCTION salience_route_qualification.authorize_schedule_action(
    uuid, uuid, uuid, uuid, uuid, bigint, text, text, text, uuid, uuid, text
) TO slot_login;
GRANT EXECUTE ON FUNCTION salience_route_qualification.reserve_schedule_dispatch(
    uuid, uuid, uuid, uuid, uuid, bigint, text, text, text, uuid, uuid, text, uuid, text
) TO slot_login;
```

After verifying the claimed slot and the approved action, insert one row into `salience_route_qualification.schedule_grants` binding the deployment and environment UUIDs, route and slot, current owner and epoch, manifest, artifact-lock and route-tuple SHA-256s, operation and permit UUIDs, the exact action and a finite expiry, with `enabled = true`. Keep the returned `grant_id`. Grants survive renewal in the same epoch; enroll new ones after a transfer. Revoke with `enabled = false`.

On a self-hosted route, finish the local lease transfer (runbook section 5) with a lease-only successor login first, then add the schedule privileges and grants once the successor holds its new epoch.

Reconcile each successful authorization with an owner or independent reader. The snapshot keeps the grant as it was at decision time, even if revoked later:

```sql
SELECT decision_id, grant_id, login_role, checked_at, lease_expires_at, grant_snapshot
FROM salience_route_qualification.schedule_decisions
WHERE decision_id = :decision_id;
```

A decision proves authorization only. Take an authenticated Temporal readback as evidence of the schedule change itself. The schedule adapter reserves a command just before sending; if the outcome is unknown, keep the receipt and check that exact command on the target. A reserved command is never sent twice.
