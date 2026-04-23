#!/usr/bin/env python3
"""
Detect which clients have changes that require Terraform runs.

Compares the current branch against the base branch to determine:
1. Which client directories have changed
2. Whether shared modules changed (triggers all clients)
3. Filters to only enabled clients from the manifest

Outputs a JSON list of clients that need to run.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Set

import yaml


def get_changed_files(base_branch: str = "main") -> Set[str]:
    """Get list of files changed compared to base branch."""
    try:
        # Fetch the base branch to ensure we have it
        subprocess.run(
            ["git", "fetch", "origin", base_branch],
            capture_output=True,
            check=True
        )

        # Get the merge base
        merge_base = subprocess.run(
            ["git", "merge-base", f"origin/{base_branch}", "HEAD"],
            capture_output=True,
            text=True,
            check=True
        ).stdout.strip()

        # Get changed files
        result = subprocess.run(
            ["git", "diff", "--name-only", merge_base, "HEAD"],
            capture_output=True,
            text=True,
            check=True
        )

        return set(result.stdout.strip().split("\n")) if result.stdout.strip() else set()

    except subprocess.CalledProcessError as e:
        print(f"Warning: Could not get git diff, assuming all files changed: {e}", file=sys.stderr)
        return {"__all__"}


def load_manifest(manifest_path: str) -> dict:
    """Load the client manifest YAML."""
    with open(manifest_path, "r") as f:
        return yaml.safe_load(f)


def matches_pattern(path: str, patterns: list) -> bool:
    """Check if a path matches any of the glob-like patterns."""
    for pattern in patterns:
        # Convert glob pattern to regex
        regex = pattern.replace("**", ".*").replace("*", "[^/]*")
        if re.match(regex, path):
            return True
    return False


def detect_affected_clients(
    changed_files: Set[str],
    manifest: dict,
    project_root: str = ""
) -> list:
    """
    Determine which clients are affected by the changes.

    Returns:
        List of client configurations that need to run
    """
    settings = manifest.get("settings", {})
    clients = manifest.get("clients", {})
    global_triggers = settings.get("global_trigger_paths", [])

    # Adjust paths if we're in a subdirectory
    if project_root:
        changed_files = {
            f.replace(project_root + "/", "") if f.startswith(project_root) else f
            for f in changed_files
        }

    # Check if any global trigger paths changed
    global_change = False
    if "__all__" in changed_files:
        global_change = True
    else:
        for changed_file in changed_files:
            if matches_pattern(changed_file, global_triggers):
                global_change = True
                print(f"Global trigger matched: {changed_file}", file=sys.stderr)
                break

    affected_clients = []

    for client_id, client_config in clients.items():
        # Skip disabled clients
        if not client_config.get("enabled", True):
            print(f"Skipping disabled client: {client_id}", file=sys.stderr)
            continue

        # If global change, include all enabled clients
        if global_change:
            affected_clients.append({
                "id": client_id,
                "reason": "global_change",
                **client_config
            })
            continue

        # Check if client's terraform directory has changes
        terraform_dir = client_config.get("terraform_dir", f"terraform/clients/{client_id}")

        for changed_file in changed_files:
            if changed_file.startswith(terraform_dir):
                affected_clients.append({
                    "id": client_id,
                    "reason": "direct_change",
                    "changed_files": [f for f in changed_files if f.startswith(terraform_dir)],
                    **client_config
                })
                break

    return affected_clients


def main():
    """Main entry point."""
    import argparse

    parser = argparse.ArgumentParser(description="Detect clients affected by changes")
    parser.add_argument(
        "--manifest",
        default="manifests/clients.yaml",
        help="Path to client manifest"
    )
    parser.add_argument(
        "--base-branch",
        default=os.environ.get("CIRCLE_BRANCH", "main"),
        help="Base branch to compare against"
    )
    parser.add_argument(
        "--output",
        choices=["json", "ids", "count"],
        default="json",
        help="Output format"
    )
    parser.add_argument(
        "--project-root",
        default="circleci_parallel_terraform",
        help="Project root directory"
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Force include all clients (ignore diff)"
    )

    args = parser.parse_args()

    # Change to project root if specified
    if args.project_root and os.path.isdir(args.project_root):
        os.chdir(args.project_root)

    # Load manifest
    manifest = load_manifest(args.manifest)

    # Get affected clients
    if args.all:
        changed_files = {"__all__"}
    else:
        changed_files = get_changed_files(args.base_branch)

    print(f"Changed files: {len(changed_files)}", file=sys.stderr)

    affected = detect_affected_clients(changed_files, manifest)

    print(f"Affected clients: {len(affected)}", file=sys.stderr)

    # Output results
    if args.output == "json":
        print(json.dumps(affected, indent=2))
    elif args.output == "ids":
        for client in affected:
            print(client["id"])
    elif args.output == "count":
        print(len(affected))


if __name__ == "__main__":
    main()
