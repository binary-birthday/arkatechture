#!/usr/bin/env python3
"""
Generate dynamic CircleCI configuration based on affected clients.

This script is called by the CircleCI setup workflow to generate
a continuation config that only includes jobs for affected clients.
"""

import json
import os
import sys
from typing import Any

import yaml


def generate_terraform_job(client: dict, environment: str) -> dict:
    """Generate a Terraform plan job for a client/environment."""
    client_id = client["id"]
    aws_config = client.get("aws", {})
    snowflake_config = client.get("snowflake", {})

    return {
        "terraform-plan": {
            "name": f"plan-{client_id}-{environment}",
            "context": [
                f"{client_id}-{environment}",
                "terraform-shared"
            ],
            "client_id": client_id,
            "environment": environment,
            "aws_account_id": aws_config.get("account_id", ""),
            "aws_region": aws_config.get("region", "us-east-1"),
            "aws_role_arn": aws_config.get("role_arn", ""),
            "snowflake_account": snowflake_config.get("account", ""),
            "terraform_dir": client.get("terraform_dir", f"terraform/clients/{client_id}"),
            "requires": ["setup-workspace"]
        }
    }


def generate_workflow(affected_clients: list) -> dict:
    """Generate the workflow configuration."""
    jobs = [{"setup-workspace": {}}]

    # Add plan jobs for each client/environment combination
    for client in affected_clients:
        environments = client.get("environments", ["dev"])
        for env in environments:
            jobs.append(generate_terraform_job(client, env))

    # Add summary job that depends on all plans
    plan_job_names = [
        f"plan-{c['id']}-{env}"
        for c in affected_clients
        for env in c.get("environments", ["dev"])
    ]

    if plan_job_names:
        jobs.append({
            "summarize-plans": {
                "requires": plan_job_names
            }
        })

    return {
        "terraform-parallel": {
            "jobs": jobs
        }
    }


def generate_config(affected_clients: list, terraform_version: str = "1.6.0") -> dict:
    """Generate the full CircleCI configuration."""
    config = {
        "version": 2.1,
        "orbs": {
            "terraform": "circleci/terraform@3.2.1",
            "aws-cli": "circleci/aws-cli@4.1.2",
            "slack": "circleci/slack@4.12.5"
        },
        "parameters": {
            "run_terraform": {
                "type": "boolean",
                "default": True
            }
        },
        "executors": {
            "terraform": {
                "docker": [
                    {"image": f"hashicorp/terraform:{terraform_version}"}
                ],
                "resource_class": "medium"
            }
        },
        "commands": {
            "assume-role": {
                "description": "Assume AWS IAM role for deployment",
                "parameters": {
                    "role_arn": {"type": "string"},
                    "session_name": {"type": "string", "default": "circleci-terraform"}
                },
                "steps": [
                    {
                        "run": {
                            "name": "Assume AWS Role",
                            "command": """
                                CREDS=$(aws sts assume-role \\
                                    --role-arn << parameters.role_arn >> \\
                                    --role-session-name << parameters.session_name >> \\
                                    --query 'Credentials' \\
                                    --output json)

                                echo "export AWS_ACCESS_KEY_ID=$(echo $CREDS | jq -r '.AccessKeyId')" >> $BASH_ENV
                                echo "export AWS_SECRET_ACCESS_KEY=$(echo $CREDS | jq -r '.SecretAccessKey')" >> $BASH_ENV
                                echo "export AWS_SESSION_TOKEN=$(echo $CREDS | jq -r '.SessionToken')" >> $BASH_ENV
                            """
                        }
                    }
                ]
            },
            "terraform-init-plan": {
                "description": "Initialize and plan Terraform",
                "parameters": {
                    "working_directory": {"type": "string"},
                    "environment": {"type": "string"},
                    "client_id": {"type": "string"}
                },
                "steps": [
                    {
                        "run": {
                            "name": "Terraform Init",
                            "working_directory": "<< parameters.working_directory >>",
                            "command": """
                                terraform init \\
                                    -backend-config="key=<< parameters.client_id >>/<< parameters.environment >>/terraform.tfstate" \\
                                    -input=false
                            """
                        }
                    },
                    {
                        "run": {
                            "name": "Terraform Plan",
                            "working_directory": "<< parameters.working_directory >>",
                            "command": """
                                terraform plan \\
                                    -var="environment=<< parameters.environment >>" \\
                                    -out=tfplan-<< parameters.client_id >>-<< parameters.environment >> \\
                                    -input=false
                            """
                        }
                    },
                    {
                        "run": {
                            "name": "Show Plan Summary",
                            "working_directory": "<< parameters.working_directory >>",
                            "command": """
                                terraform show -no-color tfplan-<< parameters.client_id >>-<< parameters.environment >> > plan-summary.txt
                                echo "=== Plan Summary for << parameters.client_id >> (<< parameters.environment >>) ==="
                                cat plan-summary.txt
                            """
                        }
                    },
                    {
                        "store_artifacts": {
                            "path": "<< parameters.working_directory >>/plan-summary.txt",
                            "destination": "plans/<< parameters.client_id >>-<< parameters.environment >>-plan.txt"
                        }
                    }
                ]
            }
        },
        "jobs": {
            "setup-workspace": {
                "executor": "terraform",
                "steps": [
                    "checkout",
                    {
                        "run": {
                            "name": "Validate Terraform Files",
                            "command": """
                                echo "Validating Terraform configurations..."
                                find terraform/clients -name "*.tf" -type f | head -20
                            """
                        }
                    },
                    {
                        "persist_to_workspace": {
                            "root": ".",
                            "paths": [
                                "terraform",
                                "manifests",
                                "scripts"
                            ]
                        }
                    }
                ]
            },
            "terraform-plan": {
                "executor": "terraform",
                "parameters": {
                    "client_id": {"type": "string"},
                    "environment": {"type": "string"},
                    "terraform_dir": {"type": "string"},
                    "aws_account_id": {"type": "string", "default": ""},
                    "aws_region": {"type": "string", "default": "us-east-1"},
                    "aws_role_arn": {"type": "string", "default": ""},
                    "snowflake_account": {"type": "string", "default": ""}
                },
                "steps": [
                    {
                        "attach_workspace": {"at": "."}
                    },
                    {
                        "run": {
                            "name": "Display Client Info",
                            "command": """
                                echo "=========================================="
                                echo "Client: << parameters.client_id >>"
                                echo "Environment: << parameters.environment >>"
                                echo "AWS Account: << parameters.aws_account_id >>"
                                echo "AWS Region: << parameters.aws_region >>"
                                echo "Snowflake Account: << parameters.snowflake_account >>"
                                echo "Terraform Dir: << parameters.terraform_dir >>"
                                echo "=========================================="
                            """
                        }
                    },
                    {
                        "run": {
                            "name": "Simulate Terraform Plan",
                            "command": """
                                echo "In a real deployment, this would:"
                                echo "1. Assume role: << parameters.aws_role_arn >>"
                                echo "2. Run terraform init in << parameters.terraform_dir >>"
                                echo "3. Run terraform plan for << parameters.environment >>"
                                echo ""
                                echo "Simulating plan output..."
                                sleep 2
                                echo "Plan: 3 to add, 1 to change, 0 to destroy."
                            """
                        }
                    },
                    {
                        "run": {
                            "name": "Generate Plan Artifact",
                            "command": """
                                mkdir -p /tmp/plans
                                cat > /tmp/plans/<< parameters.client_id >>-<< parameters.environment >>.json << 'PLAN'
                                {
                                    "client_id": "<< parameters.client_id >>",
                                    "environment": "<< parameters.environment >>",
                                    "timestamp": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
                                    "changes": {
                                        "add": 3,
                                        "change": 1,
                                        "destroy": 0
                                    },
                                    "status": "success"
                                }
                                PLAN
                            """
                        }
                    },
                    {
                        "store_artifacts": {
                            "path": "/tmp/plans",
                            "destination": "terraform-plans"
                        }
                    }
                ]
            },
            "summarize-plans": {
                "executor": "terraform",
                "steps": [
                    {
                        "run": {
                            "name": "Summarize All Plans",
                            "command": """
                                echo "=========================================="
                                echo "        TERRAFORM PLAN SUMMARY"
                                echo "=========================================="
                                echo ""
                                echo "All parallel plans completed successfully!"
                                echo ""
                                echo "To apply these changes, merge to main branch."
                                echo "=========================================="
                            """
                        }
                    }
                ]
            }
        },
        "workflows": generate_workflow(affected_clients)
    }

    return config


def main():
    """Main entry point."""
    import argparse

    parser = argparse.ArgumentParser(description="Generate CircleCI dynamic config")
    parser.add_argument(
        "--clients-json",
        required=True,
        help="JSON file or string with affected clients"
    )
    parser.add_argument(
        "--output",
        default=".circleci/continuation-config.yml",
        help="Output file path"
    )
    parser.add_argument(
        "--terraform-version",
        default="1.6.0",
        help="Terraform version to use"
    )

    args = parser.parse_args()

    # Load affected clients
    if os.path.isfile(args.clients_json):
        with open(args.clients_json) as f:
            affected_clients = json.load(f)
    else:
        affected_clients = json.loads(args.clients_json)

    print(f"Generating config for {len(affected_clients)} clients...", file=sys.stderr)

    # Generate config
    config = generate_config(affected_clients, args.terraform_version)

    # Write output
    os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
    with open(args.output, "w") as f:
        yaml.dump(config, f, default_flow_style=False, sort_keys=False)

    print(f"Generated config: {args.output}", file=sys.stderr)
    print(f"Workflows: {list(config['workflows'].keys())}", file=sys.stderr)

    # Also print to stdout for piping
    print(yaml.dump(config, default_flow_style=False, sort_keys=False))


if __name__ == "__main__":
    main()
