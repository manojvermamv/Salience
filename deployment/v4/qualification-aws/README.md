# AWS P1 qualification infrastructure

An optional Terraform module (1.11 or later) for the routed-publication qualification on AWS. Development and the fixture stack do not need it.

Files: `main.tf`, `iam.tf`, `variables.tf`, `outputs.tf`, `versions.tf` (the module) and `tests/qualification.tftest.hcl` (mocked AWS provider).

In an isolated account in `us-east-1` it creates an immutable ECR repository, an ECS cluster and a CloudWatch log group. With the optional `worker` input it registers one Fargate task definition for one approved slot. Outputs: `ecr_repository_url`, `cluster_arn`, `worker_role_arn`, `run_task`.

## Use

```hcl
provider "aws" {
  region              = "us-east-1"
  allowed_account_ids = [var.qualification_account_id]
}

module "p1_qualification" {
  source         = "./deployment/v4/qualification-aws"
  aws_account_id = var.qualification_account_id
  owners         = var.qualification_owners # operator, evidence_producer, auditor: three distinct values
}
```

Import existing resources into `module.p1_qualification.aws_ecr_repository.candidate`, `.aws_ecs_cluster.qualification` and `.aws_cloudwatch_log_group.worker` before planning. For the task definition, set `worker = var.qualification_worker`; its fields (image digest, route, slot and boot-owner UUIDs, Secrets Manager ARNs, EFS access points, private subnets, security group) are in [variables.tf](variables.tf). `run_task` is a request for one task with ECS Exec disabled and no public IP. Review it, then run it yourself:

```bash
terraform output -json p1_run_task > run-task.json   # after exposing module.p1_qualification.run_task
aws ecs run-task --cli-input-json file://run-task.json
```

## Check locally (tests skip account permissions and connectivity)

```bash
terraform -chdir=deployment/v4/qualification-aws init -backend=false
terraform -chdir=deployment/v4/qualification-aws validate
terraform -chdir=deployment/v4/qualification-aws test
```

## Route lease database

In a separate lease database, as the owner, install once and in order: `../qualification-route-schema.sql`, `../qualification-schedule-authority.sql`, `../qualification-schedule-dispatch.sql`. Each slot has its own login. To allow schedule actions, grant it execute on `authorize_schedule_action` and `reserve_schedule_dispatch` in `salience_route_qualification` (signatures are in the SQL), then insert an enabled row in `schedule_grants`. Set `enabled = false` to revoke. Decisions are recorded in `schedule_decisions`.
