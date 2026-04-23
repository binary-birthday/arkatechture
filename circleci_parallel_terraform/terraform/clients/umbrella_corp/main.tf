# Umbrella Corporation - Client Infrastructure
# APAC-based standard tier client

terraform {
  required_version = ">= 1.6.0"

  backend "s3" {
    bucket         = "terraform-state-central"
    region         = "us-east-1"
    encrypt        = true
    dynamodb_table = "terraform-locks"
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
  description = "Deployment environment"
  type        = string
}

locals {
  client_id = "umbrella_corp"

  environment_config = {
    dev = {
      warehouse_size = "X-SMALL"
    }
    prod = {
      warehouse_size = "SMALL"
    }
  }

  config = local.environment_config[var.environment]
}

provider "aws" {
  region = "ap-southeast-1"

  default_tags {
    tags = {
      Client      = local.client_id
      Environment = var.environment
      ManagedBy   = "terraform"
      Region      = "apac"
    }
  }
}

module "aws_base" {
  source = "../../modules/aws_base"

  client_id   = local.client_id
  environment = var.environment

  tags = {
    Tier   = "standard"
    Region = "apac"
  }
}

module "snowflake_base" {
  source = "../../modules/snowflake_base"

  client_id      = local.client_id
  environment    = var.environment
  warehouse_size = local.config.warehouse_size
}

output "aws_outputs" {
  value = {
    data_bucket   = module.aws_base.bucket_name
    workload_role = module.aws_base.workload_role_arn
  }
}

output "snowflake_outputs" {
  value = {
    database  = module.snowflake_base.database_name
    warehouse = module.snowflake_base.warehouse_name
  }
}
