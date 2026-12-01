output "ecr_repository_url" {
  description = "ECR repository destination for the approved candidate image."
  value       = aws_ecr_repository.candidate.repository_url
}

output "cluster_arn" {
  description = "Qualification ECS cluster ARN."
  value       = aws_ecs_cluster.qualification.arn
}

output "worker_role_arn" {
  description = "ECS runtime role to allow as a read-only mount client in the deployment-owned EFS policies."
  value       = try(aws_iam_role.worker[0].arn, null)
}

output "run_task" {
  description = "Inert ECS RunTask API request for the operator to review against the signed manifest."
  value = var.worker == null ? null : {
    cluster              = aws_ecs_cluster.qualification.arn
    taskDefinition       = aws_ecs_task_definition.worker[0].arn
    launchType           = "FARGATE"
    platformVersion      = "1.4.0"
    count                = 1
    enableExecuteCommand = false
    clientToken          = var.worker.owner_id
    networkConfiguration = {
      awsvpcConfiguration = {
        subnets        = sort(tolist(var.worker.private_subnet_ids))
        securityGroups = [var.worker.security_group_id]
        assignPublicIp = "DISABLED"
      }
    }
  }
}
