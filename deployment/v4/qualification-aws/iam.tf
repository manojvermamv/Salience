locals {
  ecs_assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = var.aws_account_id }
        ArnLike      = { "aws:SourceArn" = "arn:aws:ecs:${local.region}:${var.aws_account_id}:*" }
      }
    }]
  })
}

resource "aws_iam_role" "execution" {
  count              = local.worker_count
  name               = "${local.environment}-execution"
  assume_role_policy = local.ecs_assume_role_policy
  tags               = local.tags

  depends_on = [aws_ecr_repository.candidate]
}

resource "aws_iam_role_policy" "execution" {
  count = local.worker_count
  name  = "publication-worker-bootstrap"
  role  = aws_iam_role.execution[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken"
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
        Resource = aws_ecr_repository.candidate.arn
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.worker.arn}:log-stream:publication-worker/publication-worker/*"
      },
      {
        Effect   = "Allow"
        Action   = "secretsmanager:GetSecretValue"
        Resource = [for secret in values(local.database_secrets) : secret.arn]
      },
      ], [
      for secret in values(local.database_secrets) : {
        Effect   = "Allow"
        Action   = "kms:Decrypt"
        Resource = secret.kms_key
        Condition = {
          StringEquals = {
            "kms:ViaService"                  = "secretsmanager.${local.region}.amazonaws.com"
            "kms:EncryptionContext:SecretARN" = secret.arn
          }
        }
      } if secret.kms_key != null
    ])
  })
}

resource "aws_iam_role" "worker" {
  count              = local.worker_count
  name               = "${local.environment}-worker"
  assume_role_policy = local.ecs_assume_role_policy
  tags               = local.tags

  depends_on = [aws_ecr_repository.candidate]
}

resource "aws_iam_role_policy" "worker" {
  count = local.worker_count
  name  = "read-qualification-artifacts"
  role  = aws_iam_role.worker[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      for mount in values(local.mounts) : {
        Effect   = "Allow"
        Action   = "elasticfilesystem:ClientMount"
        Resource = "arn:aws:elasticfilesystem:${local.region}:${var.aws_account_id}:file-system/${mount.file_system_id}"
        Condition = {
          StringEquals = {
            "elasticfilesystem:AccessPointArn" = "arn:aws:elasticfilesystem:${local.region}:${var.aws_account_id}:access-point/${mount.access_point}"
          }
          Bool = { "aws:SecureTransport" = "true" }
        }
      }
    ]
  })
}
