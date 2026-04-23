# Shared AWS Base Module
# Reusable infrastructure components for all clients

terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

variable "client_id" {
  description = "Client identifier"
  type        = string
}

variable "environment" {
  description = "Deployment environment"
  type        = string
}

variable "tags" {
  description = "Additional tags"
  type        = map(string)
  default     = {}
}

locals {
  common_tags = merge(
    {
      Client      = var.client_id
      Environment = var.environment
      ManagedBy   = "terraform"
      Project     = "multi-tenant-platform"
    },
    var.tags
  )
}

# Example: S3 bucket for client data
resource "aws_s3_bucket" "data" {
  bucket = "${var.client_id}-${var.environment}-data"

  tags = local.common_tags
}

resource "aws_s3_bucket_versioning" "data" {
  bucket = aws_s3_bucket.data.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  bucket = aws_s3_bucket.data.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Example: IAM role for client workloads
resource "aws_iam_role" "workload" {
  name = "${var.client_id}-${var.environment}-workload-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Action = "sts:AssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "ecs-tasks.amazonaws.com"
        }
      }
    ]
  })

  tags = local.common_tags
}

output "bucket_name" {
  description = "Name of the data bucket"
  value       = aws_s3_bucket.data.id
}

output "bucket_arn" {
  description = "ARN of the data bucket"
  value       = aws_s3_bucket.data.arn
}

output "workload_role_arn" {
  description = "ARN of the workload IAM role"
  value       = aws_iam_role.workload.arn
}
