# Shared Snowflake Base Module
# Reusable database and warehouse components for all clients

terraform {
  required_version = ">= 1.6.0"

  required_providers {
    snowflake = {
      source  = "Snowflake-Labs/snowflake"
      version = "~> 0.87"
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

variable "warehouse_size" {
  description = "Snowflake warehouse size"
  type        = string
  default     = "X-SMALL"
}

locals {
  db_name        = upper("${var.client_id}_${var.environment}_DB")
  warehouse_name = upper("${var.client_id}_${var.environment}_WH")
  schema_name    = upper("${var.environment}")
}

# Client database
resource "snowflake_database" "main" {
  name    = local.db_name
  comment = "Database for ${var.client_id} - ${var.environment}"
}

# Client warehouse
resource "snowflake_warehouse" "main" {
  name           = local.warehouse_name
  warehouse_size = var.warehouse_size
  auto_suspend   = 60
  auto_resume    = true
  comment        = "Warehouse for ${var.client_id} - ${var.environment}"
}

# Schema for environment
resource "snowflake_schema" "main" {
  database = snowflake_database.main.name
  name     = local.schema_name
  comment  = "Schema for ${var.environment} environment"
}

# Raw data schema
resource "snowflake_schema" "raw" {
  database = snowflake_database.main.name
  name     = "RAW"
  comment  = "Raw ingested data"
}

# Staging schema
resource "snowflake_schema" "staging" {
  database = snowflake_database.main.name
  name     = "STAGING"
  comment  = "Staging/transform area"
}

# Analytics schema
resource "snowflake_schema" "analytics" {
  database = snowflake_database.main.name
  name     = "ANALYTICS"
  comment  = "Final analytics tables"
}

output "database_name" {
  description = "Name of the Snowflake database"
  value       = snowflake_database.main.name
}

output "warehouse_name" {
  description = "Name of the Snowflake warehouse"
  value       = snowflake_warehouse.main.name
}

output "schemas" {
  description = "Created schema names"
  value = {
    main      = snowflake_schema.main.name
    raw       = snowflake_schema.raw.name
    staging   = snowflake_schema.staging.name
    analytics = snowflake_schema.analytics.name
  }
}
