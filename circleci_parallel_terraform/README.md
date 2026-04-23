# CircleCI Parallel Terraform Deployments

A demonstration of how to use CircleCI's dynamic configuration to run Terraform plans in parallel across multiple client accounts, with intelligent diff detection to only run for affected clients.

## Overview

```
┌─────────────────────────────────────────────────────────────────────────┐
│                         CircleCI Pipeline                                │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                          │
│   ┌──────────────┐     ┌───────────────┐     ┌────────────────────────┐ │
│   │    Setup     │     │   Generate    │     │  Continuation Config   │ │
│   │   Workflow   │────▶│   Dynamic     │────▶│  (Parallel Terraform)  │ │
│   │              │     │   Config      │     │                        │ │
│   └──────────────┘     └───────────────┘     └────────────────────────┘ │
│          │                                              │                │
│          ▼                                              ▼                │
│   ┌──────────────┐                         ┌─────────────────────────┐  │
│   │ Detect       │                         │  Parallel Plan Jobs:    │  │
│   │ Changes      │                         │  ┌─────┐ ┌─────┐ ┌────┐ │  │
│   │ (git diff)   │                         │  │Acme │ │Globex│ │... │ │  │
│   └──────────────┘                         │  │dev  │ │dev   │ │    │ │  │
│          │                                 │  │stg  │ │prod  │ │    │ │  │
│          ▼                                 │  │prod │ │      │ │    │ │  │
│   ┌──────────────┐                         │  └─────┘ └─────┘ └────┘ │  │
│   │ Filter to    │                         └─────────────────────────┘  │
│   │ Affected     │                                                      │
│   │ Clients Only │                                                      │
│   └──────────────┘                                                      │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

## Features

- **Dynamic Pipeline Generation**: Only runs Terraform for clients with actual changes
- **Parallel Execution**: All affected client/environment combinations run simultaneously
- **Client Manifest**: YAML-based configuration of all clients and their settings
- **Diff Detection**: Compares branch against main to find changed files
- **Global Triggers**: Shared module changes trigger all clients
- **Multi-Cloud**: Supports AWS and Snowflake deployments
- **Environment Matrix**: Each client can have multiple environments (dev, staging, prod)

## How It Works

### 1. Setup Workflow Triggers

When a branch is pushed, the setup workflow runs first:

```yaml
# .circleci/config.yml
setup: true  # This is a setup configuration

workflows:
  setup:
    jobs:
      - detect-and-generate
```

### 2. Detect Changed Clients

The `detect_changes.py` script:

1. Gets the git diff between the branch and main
2. Loads the client manifest
3. Checks if any global trigger paths changed (shared modules)
4. Maps changed files to affected clients
5. Returns only enabled clients that need to run

```bash
# Example output
python scripts/detect_changes.py --output json
[
  {"id": "acme_corp", "reason": "direct_change", ...},
  {"id": "initech", "reason": "global_change", ...}
]
```

### 3. Generate Dynamic Config

The `generate_config.py` script creates a continuation config with:

- One `terraform-plan` job per client/environment combination
- All jobs run in parallel (after workspace setup)
- Summary job waits for all plans to complete

### 4. Continuation Runs Parallel Plans

CircleCI's continuation orb triggers the generated config:

```
┌─────────────────┐
│ setup-workspace │
└────────┬────────┘
         │
    ┌────┴────┬──────────┬──────────┬──────────┐
    ▼         ▼          ▼          ▼          ▼
┌───────┐ ┌───────┐ ┌───────┐ ┌───────┐ ┌───────┐
│ acme  │ │ acme  │ │ acme  │ │globex │ │globex │
│ dev   │ │ stg   │ │ prod  │ │ dev   │ │ prod  │
└───┬───┘ └───┬───┘ └───┬───┘ └───┬───┘ └───┬───┘
    └─────────┴─────────┴─────────┴─────────┘
                        │
                        ▼
               ┌─────────────────┐
               │ summarize-plans │
               └─────────────────┘
```

## Project Structure

```
circleci_parallel_terraform/
├── .circleci/
│   ├── config.yml                    # Setup workflow (entry point)
│   └── continuation-config.example.yml  # Example generated config
├── manifests/
│   └── clients.yaml                  # Client definitions
├── scripts/
│   ├── detect_changes.py             # Diff detection
│   └── generate_config.py            # Dynamic config generator
└── terraform/
    ├── modules/
    │   ├── aws_base/                 # Shared AWS module
    │   └── snowflake_base/           # Shared Snowflake module
    └── clients/
        ├── acme_corp/                # Client-specific terraform
        ├── globex_inc/
        ├── initech/
        └── umbrella_corp/
```

## Client Manifest

The manifest defines all clients and their configurations:

```yaml
clients:
  acme_corp:
    name: "Acme Corporation"
    enabled: true
    environments:
      - dev
      - staging
      - prod
    aws:
      account_id: "111111111111"
      region: "us-east-1"
      role_arn: "arn:aws:iam::111111111111:role/TerraformDeployRole"
    snowflake:
      account: "acme.us-east-1"
      warehouse: "DEPLOY_WH"
    terraform_dir: "terraform/clients/acme_corp"

settings:
  # Paths that trigger ALL clients
  global_trigger_paths:
    - "terraform/modules/**"
    - "manifests/**"
```

## Usage

### Run for Changed Clients Only (Default)

Push a branch with changes to a client's terraform directory:

```bash
git checkout -b update-acme-config
# Edit terraform/clients/acme_corp/main.tf
git commit -m "Update Acme config"
git push origin update-acme-config
# Only acme_corp plans will run
```

### Force Run All Clients

Trigger the pipeline with `force_all` parameter:

```bash
# Via CircleCI API
curl -X POST https://circleci.com/api/v2/project/gh/org/repo/pipeline \
  -H "Circle-Token: $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"parameters": {"force_all": true}}'
```

### Test Locally

```bash
cd circleci_parallel_terraform

# Detect affected clients
python scripts/detect_changes.py --manifest manifests/clients.yaml --output json

# Generate config for specific clients
python scripts/generate_config.py \
  --clients-json '[{"id": "acme_corp", "environments": ["dev"]}]' \
  --output /tmp/test-config.yml
```

## Extending

### Add a New Client

1. Add entry to `manifests/clients.yaml`
2. Create `terraform/clients/<client_id>/main.tf`
3. Push changes - the new client will be detected automatically

### Add Global Trigger Paths

Update `manifests/clients.yaml`:

```yaml
settings:
  global_trigger_paths:
    - "terraform/modules/**"
    - "shared_configs/**"  # Add new paths
```

### Customize Plan Job

Edit `scripts/generate_config.py` to modify the generated job steps.

## Requirements

- CircleCI with dynamic configuration enabled
- Python 3.9+ with PyYAML
- AWS credentials configured in CircleCI contexts
- Snowflake credentials (if using Snowflake modules)
- Terraform state backend (S3 + DynamoDB recommended)

## Notes

- This is a demonstration - the Terraform plans are simulated
- In production, replace simulation commands with actual `terraform init/plan`
- Configure CircleCI contexts for each client/environment with credentials
- Consider adding approval jobs before apply in production workflows
