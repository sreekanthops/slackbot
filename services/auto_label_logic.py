# services/auto_label_logic.py

import asyncio
import json
import logging
import os
import re
from typing import Dict, List, Tuple, Any

logger = logging.getLogger(__name__)

# Assume the vuln-scan-issues repo is a sibling directory to nettools-bot
# For example:
# parent_dir/
#   ├── nettools-bot/
#   └── vuln-scan-issues/
VULN_SCAN_ISSUES_REPO_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'vuln-scan-issues'))

SERVICE_MAP = {
    "ibm_oculus_netbw": "oculus_netbw",
    "ibm_oculus_ssot": "oculus_ssot",
    "ibm_oculus_prelude": "oculus_prelude",
    "ibm_oculus_nettools": "oculus_nettools",
}

async def _run_command(command: List[str], cwd: str) -> Tuple[int, str, str]:
    """Helper to run a shell command and return its exit code, stdout, and stderr."""
    # Retrieve GITHUB_TOKEN from environment variables
    github_token = os.environ.get("GITHUB_TOKEN")
    if not github_token:
        logger.error("GITHUB_TOKEN environment variable is not set. Cannot run gh commands.")
        return 1, "", "GITHUB_TOKEN not configured."

    # Prepare environment variables for the subprocess call
    # This ensures the gh CLI uses the provided token
    env = os.environ.copy()
    env["GH_TOKEN"] = github_token

    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=env # Pass the modified environment here
        )
        stdout, stderr = await process.communicate()
        return process.returncode, stdout.decode().strip(), stderr.decode().strip()
    except FileNotFoundError:
        return 127, "", f"Command not found: {command[0]}. Ensure it's in your PATH."
    except Exception as e:
        return 1, "", f"Error executing command: {e}"

async def _ensure_label_exists(label_name: str) -> bool:
    """Ensures the GitHub label exists, creating it if necessary."""
    logger.debug(f"Checking for label: {label_name}")
    exit_code, stdout, stderr = await _run_command(
        ["gh", "label", "list", "--limit", "5000"],
        VULN_SCAN_ISSUES_REPO_PATH
    )
    if exit_code != 0:
        logger.error(f"Failed to list labels: {stderr}")
        return False
    
    if label_name in stdout.splitlines(): # gh label list output just lists names
        logger.info(f"Label '{label_name}' already exists.")
        return True
    
    logger.info(f"Label '{label_name}' does not exist, creating...")
    exit_code, stdout, stderr = await _run_command(
        ["gh", "label", "create", label_name, "--description", f"Owner label for {label_name.split(':')[1]}", "--color", "FF9A00"],
        VULN_SCAN_ISSUES_REPO_PATH
    )
    if exit_code == 0:
        logger.info(f"Successfully created label '{label_name}'.")
        return True
    else:
        logger.error(f"Failed to create label '{label_name}': {stderr}")
        return False

async def _get_issues_for_service(service_key: str) -> List[Dict[str, Any]]:
    """Fetches open GitHub issues and filters them based on service matching logic."""
    logger.debug(f"Fetching issues for service: {service_key}")
    exit_code, stdout, stderr = await _run_command(
        ["gh", "issue", "list", "--state", "open", "--limit", "1000", "--json", "number,title"],
        VULN_SCAN_ISSUES_REPO_PATH
    )
    if exit_code != 0:
        logger.error(f"Failed to list issues: {stderr}")
        return []

    try:
        issues = json.loads(stdout)
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse issues JSON: {e}. Raw stdout: {stdout}")
        return []

    matched_issues = []
    for issue in issues:
        title = issue.get('title', '')
        issue_number = issue.get('number')

        matched = False
        if service_key == "ibm_oculus_prelude":
            if re.search(r'netdev-config-mgmt', title, re.IGNORECASE) and re.search(r'prelude', title, re.IGNORECASE):
                matched = True
        elif service_key == "ibm_oculus_netbw":
            if re.search(r'ibm_oculus_netbw', title, re.IGNORECASE):
                matched = True
        elif service_key == "ibm_oculus_ssot":
            if re.search(r'ibm_oculus_ssot', title, re.IGNORECASE):
                matched = True
        elif service_key == "ibm_oculus_nettools":
            if re.search(r'ibm_iaas_nettools|ibm_iaas_networktools', title, re.IGNORECASE):
                matched = True
        
        if matched:
            matched_issues.append(issue)
            logger.debug(f"Issue #{issue_number} matched for {service_key}: {title}")
    
    return matched_issues

async def _add_label_to_issue(issue_number: int, label_name: str) -> Tuple[bool, str]:
    """Adds a label to a specific GitHub issue."""
    logger.debug(f"Checking existing labels for issue #{issue_number}")
    exit_code, stdout, stderr = await _run_command(
        ["gh", "issue", "view", str(issue_number), "--json", "labels", "-q", ".labels[].name"],
        VULN_SCAN_ISSUES_REPO_PATH
    )
    if exit_code != 0:
        logger.warning(f"Failed to get existing labels for #{issue_number}: {stderr}. Proceeding with add attempt.")
        # If we can't view, we'll just try to add, it might fail if label exists
    else:
        existing_labels = stdout.splitlines()
        if label_name in existing_labels:
            logger.info(f"Issue #{issue_number} already has label '{label_name}'.")
            return True, f"✅ Issue #{issue_number} already has label '{label_name}'"

    logger.info(f"Adding label '{label_name}' to issue #{issue_number}")
    exit_code, stdout, stderr = await _run_command(
        ["gh", "issue", "edit", str(issue_number), "--add-label", label_name],
        VULN_SCAN_ISSUES_REPO_PATH
    )
    if exit_code == 0:
        logger.info(f"Successfully added label '{label_name}' to issue #{issue_number}.")
        return True, f"✅ Added label '{label_name}' to issue #{issue_number}"
    else:
        error_msg = f"❌ Failed to add label '{label_name}' to issue #{issue_number}: {stderr}"
        logger.error(error_msg)
        return False, error_msg

async def run_auto_labeling_for_service(service_key: str) -> List[str]:
    """
    Main function to perform auto-labeling for a given service.
    Returns a list of log messages for Slack display.
    """
    output_lines = []
    
    if not os.path.exists(VULN_SCAN_ISSUES_REPO_PATH):
        error_msg = f"❌ Error: `vuln-scan-issues` repository not found at `{VULN_SCAN_ISSUES_REPO_PATH}`.\n" \
                    f"Please ensure it's cloned as a sibling directory to `nettools-bot`."
        output_lines.append(error_msg)
        logger.error(error_msg)
        return output_lines

    if service_key not in SERVICE_MAP:
        error_msg = f"❌ Error: Unknown service key '{service_key}'."
        output_lines.append(error_msg)
        logger.error(error_msg)
        return output_lines
    
    service_name_friendly = service_key.replace('_', ' ').title()
    output_lines.append(f"Starting auto-labeling for *{service_name_friendly}*...")
    logger.info(f"Starting auto-labeling for service: {service_key}")

    label_name = f"owner:{SERVICE_MAP[service_key]}"
    
    # 1. Ensure label exists
    if not await _ensure_label_exists(label_name):
        output_lines.append(f"🚨 Failed to ensure label '{label_name}' exists. Aborting for this service.")
        return output_lines

    # 2. Get and filter issues
    issues_to_label = await _get_issues_for_service(service_key)
    if not issues_to_label:
        output_lines.append(f"🔍 No open issues matched the criteria for *{service_name_friendly}*.")
        return output_lines

    output_lines.append(f"Found {len(issues_to_label)} issues matching *{service_name_friendly}* criteria. Applying label '{label_name}'...")
    
    # 3. Apply labels
    failure_count = 0
    success_count = 0
    for issue in issues_to_label:
        issue_number = issue.get('number')
        title = issue.get('title')
        success, message = await _add_label_to_issue(issue_number, label_name)
        output_lines.append(message)
        if not success:
            failure_count += 1
        else:
            success_count += 1

    output_lines.append(f"\n--- Summary for *{service_name_friendly}* ---")
    output_lines.append(f"✅ Successfully labeled: {success_count}")
    output_lines.append(f"❌ Failed to label: {failure_count}")

    if failure_count > 0:
        output_lines.append("🚨 Please check logs for details on failures.")
    
    return output_lines

async def get_service_options_for_slack() -> List[Dict[str, str]]:
    """Returns the service map as Slack static select options, including an "All" option."""
    options = [{
        "text": {"type": "plain_text", "text": "All Services"},
        "value": "all"
    }]
    for key, _ in SERVICE_MAP.items():
        options.append({
            "text": {"type": "plain_text", "text": key.replace('_', ' ').title()},
            "value": key
        })
    return options
