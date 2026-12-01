variable "aws_account_id" {
  description = "Deployment owner's confirmed AWS account ID for the isolated qualification environment."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "Supply the confirmed 12-digit AWS account ID."
  }
}

variable "owners" {
  description = "Distinct approved operator, evidence producer and independent auditor identifiers for resource attribution."
  type = object({
    operator          = string
    evidence_producer = string
    auditor           = string
  })
  nullable = false

  validation {
    condition = try(
      length(toset([for owner in values(var.owners) : lower(trimspace(owner))])) == 3 &&
      alltrue([for owner in values(var.owners) : owner == trimspace(owner) && length(owner) > 0 && length(owner) <= 256]),
      false,
    )
    error_message = "Supply three distinct, nonempty approved owner identifiers of at most 256 characters."
  }
}

variable "worker" {
  description = "Approved worker slot binding. Leave unset during AWS bootstrap and supply after the exact image and deployment artifacts are staged."
  type = object({
    image_digest                         = string
    route_id                             = string
    slot_id                              = string
    owner_id                             = string
    database_secret_arn                  = string
    database_kms_key_arn                 = optional(string)
    route_authority_database_secret_arn  = string
    route_authority_database_kms_key_arn = optional(string)
    control = object({
      file_system_id  = string
      access_point_id = string
    })
    trust = object({
      file_system_id  = string
      access_point_id = string
    })
    private_subnet_ids = set(string)
    security_group_id  = string
  })
  default = null

  validation {
    condition     = var.worker == null ? true : can(regex("^sha256:[0-9a-f]{64}$", var.worker.image_digest))
    error_message = "Supply the lowercase SHA-256 digest of the approved linux/amd64 image manifest."
  }

  validation {
    condition = var.worker == null ? true : alltrue([
      for id in [var.worker.route_id, var.worker.slot_id, var.worker.owner_id] :
      can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", id))
    ])
    error_message = "Supply the approved lowercase route, slot and boot owner UUIDs."
  }

  validation {
    condition = var.worker == null ? true : try(
      var.worker.database_secret_arn != var.worker.route_authority_database_secret_arn &&
      alltrue([
        for arn in [var.worker.database_secret_arn, var.worker.route_authority_database_secret_arn] :
        can(regex("^arn:aws:secretsmanager:us-east-1:[0-9]{12}:secret:[A-Za-z0-9/_+=.@-]+-[A-Za-z0-9]{6}$", arn))
      ]) &&
      alltrue([
        for arn in [var.worker.database_kms_key_arn, var.worker.route_authority_database_kms_key_arn] :
        arn == null || can(regex("^arn:aws:kms:us-east-1:[0-9]{12}:key/[A-Za-z0-9-]+$", arn))
      ]),
      false,
    )
    error_message = "Supply distinct complete us-east-1 Secrets Manager ARNs for the application and route authority logins and any customer-managed KMS key ARNs."
  }

  validation {
    condition = var.worker == null ? true : try(
      var.worker.control.access_point_id != var.worker.trust.access_point_id &&
      alltrue([
        for mount in [var.worker.control, var.worker.trust] :
        can(regex("^fs-([0-9a-f]{8}|[0-9a-f]{17})$", mount.file_system_id)) &&
        can(regex("^fsap-[0-9a-f]{17}$", mount.access_point_id))
      ]),
      false,
    )
    error_message = "Supply separately controlled EFS access points for candidate control and deployment trust."
  }

  validation {
    condition = var.worker == null ? true : try(
      length(var.worker.private_subnet_ids) >= 1 && length(var.worker.private_subnet_ids) <= 16 &&
      alltrue([for id in var.worker.private_subnet_ids : can(regex("^subnet-([0-9a-f]{8}|[0-9a-f]{17})$", id))]) &&
      can(regex("^sg-([0-9a-f]{8}|[0-9a-f]{17})$", var.worker.security_group_id)),
      false,
    )
    error_message = "Supply 1 to 16 approved private subnet IDs and one worker security group ID."
  }
}
