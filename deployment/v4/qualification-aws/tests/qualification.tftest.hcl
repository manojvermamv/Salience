mock_provider "aws" {
  override_during = plan

  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }

  mock_data "aws_region" {
    defaults = { region = "us-east-1" }
  }

  mock_resource "aws_ecr_repository" {
    defaults = {
      repository_url = "123456789012.dkr.ecr.us-east-1.amazonaws.com/salience-p1-qual-use1"
    }
  }
}

variables {
  aws_account_id = "123456789012"
  owners = {
    operator          = "qualification-operator"
    evidence_producer = "qualification-producer"
    auditor           = "qualification-auditor"
  }
}

run "bootstrap_does_not_register_worker" {
  command = plan

  assert {
    condition     = output.run_task == null
    error_message = "The bootstrap must not register a task or emit a launch request."
  }
}

run "rejects_wrong_account" {
  command = plan

  variables {
    aws_account_id = "999999999999"
  }

  expect_failures = [aws_ecr_repository.candidate]
}

run "rejects_shared_acceptance_identity" {
  command = plan

  variables {
    owners = {
      operator          = "qualification-operator"
      evidence_producer = "qualification-producer"
      auditor           = "qualification-producer"
    }
  }

  expect_failures = [var.owners]
}

run "registers_an_inert_effects_disabled_task" {
  command = plan

  variables {
    worker = {
      image_digest                        = "sha256:906c7968977a4c6e941b647e055d021c28db227b7e5691b776f08633d829a533"
      route_id                            = "6b9258b0-4097-47f7-858b-6c7e22be15a3"
      slot_id                             = "8edce98f-77b8-41bc-92ac-03ae547a5dba"
      owner_id                            = "acce1930-ee44-4016-9430-7bb44a2a0663"
      database_secret_arn                 = "arn:aws:secretsmanager:us-east-1:123456789012:secret:salience-test-db-abcdef"
      route_authority_database_secret_arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:salience-route-db-ab346f"
      control = {
        file_system_id  = "fs-0123456789abcdef0"
        access_point_id = "fsap-0123456789abcdef0"
      }
      trust = {
        file_system_id  = "fs-1123456789abcdef0"
        access_point_id = "fsap-1123456789abcdef0"
      }
      private_subnet_ids = ["subnet-0123456789abcdef0"]
      security_group_id  = "sg-0123456789abcdef0"
    }
  }

  assert {
    condition     = output.run_task.networkConfiguration.awsvpcConfiguration.assignPublicIp == "DISABLED"
    error_message = "The RunTask request must disable public IP assignment."
  }

  assert {
    condition = alltrue([
      for mount in jsondecode(aws_ecs_task_definition.worker[0].container_definitions)[0].mountPoints :
      mount.readOnly
    ])
    error_message = "The candidate and independently governed trust mounts must both be read only."
  }

  assert {
    condition = contains(
      jsondecode(aws_ecs_task_definition.worker[0].container_definitions)[0].environment,
      { name = "SALIENCE_EFFECTS_ENABLED", value = "false" },
    )
    error_message = "The task must disable effects."
  }

  assert {
    condition = contains(
      jsondecode(aws_ecs_task_definition.worker[0].container_definitions)[0].secrets,
      {
        name      = "SALIENCE_ROUTE_AUTHORITY_DATABASE_URL"
        valueFrom = "arn:aws:secretsmanager:us-east-1:123456789012:secret:salience-route-db-ab346f"
      },
    )
    error_message = "The route authority must have its own database login secret."
  }

  assert {
    condition = endswith(
      jsondecode(aws_ecs_task_definition.worker[0].container_definitions)[0].image,
      "@${var.worker.image_digest}",
    )
    error_message = "The task image must use the specified digest."
  }
}
