# Acme Corporation - Client Infrastructure
# Enterprise tier client with full AWS + Snowflake stack

terraform {
  required_version = ">= 1.6.0"

  backend "s3" {
    bucket         = "terraform-state-central"
    region         = "us-east-1"
    encrypt        = true
    dynamodb_table = "terraform-locks"
    # key is set dynamically: acme_corp/<environment>/terraform.tfstate
  }

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    snowflake = {
      source  = "Snowflake-Labs/snowflake"
      version = "~> 0.87"
    }
  }
}

variable "environment" {
  description = "Deployment environment (dev, staging, prod)"
  type        = string
}

locals {
  client_id = "acme_corp"

  environment_config = {
    dev = {
      aws_instance_type = "t3.small"
      warehouse_size    = "X-SMALL"
    }
    staging = {
      aws_instance_type = "t3.medium"
      warehouse_size    = "SMALL"
    }
    prod = {
      aws_instance_type = "t3.large"
      warehouse_size    = "MEDIUM"
    }
  }

  config = local.environment_config[var.environment]
}

provider "aws" {
  region = "us-east-1"

  default_tags {
    tags = {
      Client      = local.client_id
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}

# AWS Infrastructure
module "aws_base" {
  source = "../../modules/aws_base"

  client_id   = local.client_id
  environment = var.environment

  tags = {
    Tier = "enterprise"
  }
}

# Snowflake Infrastructure
module "snowflake_base" {
  source = "../../modules/snowflake_base"

  client_id      = local.client_id
  environment    = var.environment
  warehouse_size = local.config.warehouse_size
}

# Client-specific: Additional S3 bucket for reports
resource "aws_s3_bucket" "reports" {
  bucket = "${local.client_id}-${var.environment}-reports"
}

# Client-specific: SNS topic for notifications
resource "aws_sns_topic" "alerts" {
  name = "${local.client_id}-${var.environment}-alerts"
}

output "aws_outputs" {
  value = {
    data_bucket    = module.aws_base.bucket_name
    reports_bucket = aws_s3_bucket.reports.id
    workload_role  = module.aws_base.workload_role_arn
    alerts_topic   = aws_sns_topic.alerts.arn
  }
}

output "snowflake_outputs" {
  value = {
    database  = module.snowflake_base.database_name
    warehouse = module.snowflake_base.warehouse_name
    schemas   = module.snowflake_base.schemas
  }
}
