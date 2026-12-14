# AWS P1 qualification infrastructure

This optional module is for teams that choose infrastructure managed through AWS. Salience development and qualification can use self-hosted PostgreSQL and Temporal on one host.

This Terraform module prepares the ECS portion of `salience-p1-qual-use1` in an isolated AWS account in `us-east-1`. It creates an immutable ECR repository, an ECS cluster, and a CloudWatch log group. The optional `worker` binding registers one Fargate task definition for one approved slot and emits a JSON request for the operator to review. The operator issues the ECS request separately during the signed qualification window. [Deployment wiring runbook](../../../docs/superpowers/plans/2026-12-01-p1-routed-deployment-wiring.md)

## Bootstrap the AWS resources

Use Terraform 1.11 or later. In the deployment owner's Terraform root, configure a state backend and an authenticated AWS provider for the confirmed isolated account. Supply the approved operator, evidence producer, and independent auditor identifiers. These inputs tag resources for attribution. Supply signing keys and the signed manifest through the acceptance process.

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

Review the resulting plan before applying from the deployment root. If platform owners already created the repository, cluster or log group, import them into the respective addresses `module.p1_qualification.aws_ecr_repository.candidate`, `module.p1_qualification.aws_ecs_cluster.qualification` and `module.p1_qualification.aws_cloudwatch_log_group.worker` before planning. The import IDs are the repository name, cluster name and log group name. [Terraform import](https://developer.hashicorp.com/terraform/language/import)

## Register the task definition

Once the deployment owner has approved the run scope, add `worker = var.qualification_worker` to the module call. Supply the fields in [variables.tf](variables.tf) using the signed manifest and the following resources owned by the deployment.

- Push the approved candidate into the repository and verify the linux/amd64 manifest digest in ECR. Set `image_digest` to that digest. Supply the route, slot and boot owner UUIDs bound to the candidate launch lock. The task entry point uses the existing deployment wiring with effects disabled.
- Create or identify a private PostgreSQL 17 primary at the candidate migration head and a scoped runtime database role. Create a separate scoped database login for this slot’s route-authority adapter. Store their respective TLS-verified connection strings in separate Secrets Manager secrets. Supply their full ARNs as `database_secret_arn` and `route_authority_database_secret_arn`. Supply the corresponding customer-managed KMS key ARN for each secret that uses one. The keys may be the same. The ECS execution role fetches the two secrets into `DATABASE_URL` and `SALIENCE_ROUTE_AUTHORITY_DATABASE_URL`. The database owner supplies the CA trust needed to verify the server certificate. [ECS secret injection](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/secrets-envvar-secrets-manager.html)
- Prepare two separately governed EFS access points for the regular files listed in the runbook. The container mounts both paths read-only using EFS IAM authorization and encryption in transit. Configure mount targets, POSIX read permissions, and EFS resource policies for the supplied filesystems. Permit the emitted `worker_role_arn` to mount the two approved access points. Keep write access with the corresponding release or deployment-trust owner. [EFS access controls](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/efs-best-practices.html)
- Supply private subnets and the dedicated task security group in the same VPC. Verify that routing and egress rules restrict traffic to the approved private dependencies. The ECS request disables public IP assignment. Ensure private reachability to ECR API, ECR Docker, the ECR S3 image layers, CloudWatch Logs, Secrets Manager, EFS mount targets, the database and the private Temporal endpoint. [Fargate networking](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/fargate-task-networking.html) · [ECR endpoints](https://docs.aws.amazon.com/AmazonECR/latest/userguide/vpc-endpoints.html)
- Stage the deployment-owned route authority, approved adapter and independent lock and source pins. Supply approved Temporal authentication through the adapter's deployment controls, an independent drain and active-work observer, the separately controlled evidence store, and the authorized mock sink if the procedure needs one. The module's task role grants EFS mount access. Use separately scoped identities outside the task for administering infrastructure, issuing task stops, and collecting independent evidence. [Qualification target requirements](../../../docs/v4/validation.md#proposed-named-p1-qualification-target)

The `run_task` output is a request for one task with ECS Exec disabled. Expose it from the root with `output "p1_run_task" { value = module.p1_qualification.run_task }`. The authorized operator can review the result of `terraform output -json p1_run_task` and pass the reviewed JSON file to `aws ecs run-task --cli-input-json file://run-task.json` during the signed qualification window. Bind the returned task ARN to the boot owner and verify the manifest and current route before proceeding with the runbook. Slot replacement requires a new approved boot owner and the recorded fenced transfer.

## Local verification

```sh
terraform -chdir=deployment/v4/qualification-aws init -backend=false
terraform -chdir=deployment/v4/qualification-aws fmt -check -recursive
terraform -chdir=deployment/v4/qualification-aws validate
terraform -chdir=deployment/v4/qualification-aws test
```

The tests use a mocked AWS provider. Account permissions, endpoint connectivity, the approved adapter and the named-target qualification require live readbacks.

## Enroll a qualification schedule action

In the separate route lease database, install `qualification-route-schema.sql`, `qualification-schedule-authority.sql`, and `qualification-schedule-dispatch.sql` in that order as the deployment owner. Install each once. Use a dedicated runtime login for each slot. In addition to its lease function privileges, grant the two schedule functions to the enrolled login.

```sql
GRANT EXECUTE ON FUNCTION salience_route_qualification.authorize_schedule_action(
    uuid, uuid, uuid, uuid, uuid, bigint, text, text, text, uuid, uuid, text
) TO slot_login;
GRANT EXECUTE ON FUNCTION salience_route_qualification.reserve_schedule_dispatch(
    uuid, uuid, uuid, uuid, uuid, bigint, text, text, text, uuid, uuid, text, uuid, text
) TO slot_login;
```

After verifying the claimed slot and approved action, insert one row into `salience_route_qualification.schedule_grants` as the deployment owner. Bind the signed deployment and environment UUIDs, route and slot UUIDs, current owner and fencing epoch, manifest, artifact-lock and route-tuple SHA-256 digests, operation and permit UUIDs, exact schedule action, and finite expiry. Set `enabled = true` and retain the returned `grant_id`. The grant survives lease renewal within the same epoch. Enroll a new grant after a slot transfer. To revoke an action, set `enabled = false` on the identified grant.

On the self-hosted route, complete the local stop and lease-transfer procedure with a lease-only successor login. That procedure verifies the three lease function privileges before rearming the slot. Add the approved schedule function privilege and exact action grants after the successor claims its new epoch. [Local lease transfer procedure](../../../docs/superpowers/plans/2026-12-01-p1-routed-deployment-wiring.md#local-stop-and-lease-transfer)

For each successful authorization, reconcile the returned decision UUID in the lease database with an owner or independently provisioned evidence reader. The snapshot retains the matched grant scope at decision time, including its expiry, even if the owner subsequently revokes the grant.

```sql
SELECT decision_id, grant_id, login_role, checked_at, lease_expires_at, grant_snapshot
FROM salience_route_qualification.schedule_decisions
WHERE decision_id = :decision_id;
```

A decision records authorization at the database check. Collect the authenticated Temporal target readback separately for evidence of a schedule mutation.

Use the installed `build_schedule_control` factory described in the [schedule implementation plan](../../../docs/superpowers/plans/2026-12-01-p1-routed-deployment-wiring.md#temporal-schedule-control). The schedule adapter reserves a command immediately before attempting its Temporal mutation. The committed receipt links the command UUID and fingerprint to its authorization decision. If the outcome is unknown, retain the receipt and verify the exact command on the authenticated target. A repeat reservation cannot send the same command again.
