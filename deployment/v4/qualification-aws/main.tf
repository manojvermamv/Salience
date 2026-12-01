data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

locals {
  environment = "salience-p1-qual-use1"
  region      = "us-east-1"
  tags = {
    Environment      = local.environment
    Operator         = var.owners.operator
    EvidenceProducer = var.owners.evidence_producer
    Auditor          = var.owners.auditor
  }

  worker_count = var.worker == null ? 0 : 1
  database_secrets = var.worker == null ? {} : {
    DATABASE_URL = {
      arn     = var.worker.database_secret_arn
      kms_key = var.worker.database_kms_key_arn
    }
    SALIENCE_ROUTE_AUTHORITY_DATABASE_URL = {
      arn     = var.worker.route_authority_database_secret_arn
      kms_key = var.worker.route_authority_database_kms_key_arn
    }
  }
  mounts = var.worker == null ? {} : {
    control = {
      container_path = "/run/salience-control"
      file_system_id = var.worker.control.file_system_id
      access_point   = var.worker.control.access_point_id
    }
    trust = {
      container_path = "/run/salience-deployment"
      file_system_id = var.worker.trust.file_system_id
      access_point   = var.worker.trust.access_point_id
    }
  }
}

resource "aws_ecr_repository" "candidate" {
  name                 = local.environment
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false
  tags                 = local.tags

  image_scanning_configuration {
    scan_on_push = true
  }

  lifecycle {
    precondition {
      condition     = data.aws_caller_identity.current.account_id == var.aws_account_id && data.aws_region.current.region == local.region
      error_message = "The AWS provider must use the confirmed isolated account in us-east-1."
    }
  }
}

resource "aws_ecs_cluster" "qualification" {
  name = local.environment
  tags = local.tags

  depends_on = [aws_ecr_repository.candidate]
}

resource "aws_cloudwatch_log_group" "worker" {
  name              = "/ecs/${local.environment}/publication-worker"
  retention_in_days = 30
  tags              = local.tags

  depends_on = [aws_ecr_repository.candidate]
}

resource "aws_ecs_task_definition" "worker" {
  count                    = local.worker_count
  family                   = "${local.environment}-publication-worker"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = aws_iam_role.execution[0].arn
  task_role_arn            = aws_iam_role.worker[0].arn
  tags                     = local.tags

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  dynamic "volume" {
    for_each = local.mounts
    content {
      name = volume.key

      efs_volume_configuration {
        file_system_id     = volume.value.file_system_id
        transit_encryption = "ENABLED"

        authorization_config {
          access_point_id = volume.value.access_point
          iam             = "ENABLED"
        }
      }
    }
  }

  container_definitions = jsonencode([{
    name                   = "publication-worker"
    image                  = "${aws_ecr_repository.candidate.repository_url}@${var.worker.image_digest}"
    essential              = true
    readonlyRootFilesystem = true
    stopTimeout            = 60
    entryPoint = [
      "/usr/local/bin/python", "-I", "-B", "-S",
      "/run/salience-control/launch-v4-publication-worker.py",
    ]
    command = [
      "--deployment-wiring", "--mode", "current", "--worker-kind", "deployable",
      "--route-id", var.worker.route_id,
      "--slot-id", var.worker.slot_id,
      "--owner-id", var.worker.owner_id,
    ]
    environment = [
      { name = "SALIENCE_DEPLOYMENT_MODE", value = "production" },
      { name = "SALIENCE_EFFECTS_ENABLED", value = "false" },
    ]
    secrets = [
      for name, secret in local.database_secrets : { name = name, valueFrom = secret.arn }
    ]
    mountPoints = [
      for name, mount in local.mounts : {
        sourceVolume  = name
        containerPath = mount.container_path
        readOnly      = true
      }
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.worker.name
        awslogs-region        = local.region
        awslogs-stream-prefix = "publication-worker"
      }
    }
  }])

  lifecycle {
    precondition {
      condition = alltrue([
        for secret in values(local.database_secrets) : try(
          split(":", secret.arn)[4] == var.aws_account_id &&
          (secret.kms_key == null ? true : split(":", secret.kms_key)[4] == var.aws_account_id),
          false,
        )
      ])
      error_message = "The database secrets and any KMS keys must belong to the confirmed qualification account."
    }
  }

  depends_on = [aws_iam_role_policy.execution, aws_iam_role_policy.worker]
}
