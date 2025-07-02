# services/view_vuln_tickets_logic.py

import asyncio
import json
import logging
import os
import urllib.parse
from typing import List, Dict, Any, Tuple

logger = logging.getLogger(__name__)

# Assume the vuln-scan-issues repo is a sibling directory to nettools-bot
VULN_SCAN_ISSUES_REPO_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'vuln-scan-issues'))

# --- Configuration ---
# Labels to check for the main report
LABELS_TO_CHECK = [
    "due:overdue",
    "owner:oculus_nettools",
    "owner:oculus_ssot",
    "owner:oculus_prelude",
]

REPO = "nettools/vuln-scan-issues"
# The GHE_ISSUE_BASE_URL will be used to construct links to filtered issue lists
# Example: https://github.ibm.com/nettools/vuln-scan-issues/issues?q=is%3Aissue+is%3Aopen+label%3A<encoded_label>
GHE_ISSUE_BASE_URL = f"https://github.ibm.com/{REPO}/issues?q=is%3Aissue+is%3Aopen+label%3A"

async def _run_command(command: List[str], cwd: str) -> Tuple[int, str, str]:
    """Helper to run a shell command and return its exit code, stdout, and stderr."""
    github_token = os.environ.get("GITHUB_TOKEN")
    if not github_token:
        logger.error("GITHUB_TOKEN environment variable is not set. Cannot run gh commands.")
        return 1, "", "GITHUB_TOKEN not configured."

    env = os.environ.copy()
    env["GH_TOKEN"] = github_token

    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=env
        )
        stdout, stderr = await process.communicate()
        return process.returncode, stdout.decode().strip(), stderr.decode().strip()
    except FileNotFoundError:
        return 127, "", f"Command not found: {command[0]}. Ensure it's in your PATH."
    except Exception as e:
        return 1, "", f"Error executing command: {e}"

def _get_issue_list_url(label: str) -> str:
    """Encodes label for URL and constructs the full GitHub issue list URL for a given label."""
    encoded_label = urllib.parse.quote_plus(label)
    return f"{GHE_ISSUE_BASE_URL}{encoded_label}"

async def get_vuln_ticket_report() -> List[str]:
    """
    Generates the vulnerability ticket report, fetching data via gh CLI.
    Returns a list of formatted strings, ready for Slack display.
    """
    report_lines = []

    if not os.path.exists(VULN_SCAN_ISSUES_REPO_PATH):
        error_msg = f"❌ Error: `vuln-scan-issues` repository not found at `{VULN_SCAN_ISSUES_REPO_PATH}`.\n" \
                    f"Please ensure it's cloned as a sibling directory to `nettools-bot`."
        report_lines.append(error_msg)
        logger.error(error_msg)
        return report_lines
    
    # Header for the report
    report_lines.append("📊 *All Open Issues per Label*")
    
    # Table header using Slack's fixed-width formatting
    # Adjust column widths based on your image and expected max content
    # Label: max 20 chars (e.g., owner:oculus_nettools)
    # Open Issues: max 12 chars (e.g., 9999999999)
    # Link: "View Issues" is fixed, so 11 chars
    
    # Max widths for columns to ensure alignment
    COL_WIDTH_LABEL = 20
    COL_WIDTH_COUNT = 12
    COL_WIDTH_LINK = 11 # For "View Issues"

    # Header Row
    header_row = f"{'Label':<{COL_WIDTH_LABEL}} | {'Open Issues':<{COL_WIDTH_COUNT}} | Link"
    report_lines.append(f"```{header_row}") # Start code block

    # Separator Row (dynamic based on header widths)
    separator_row = f"{'-'*COL_WIDTH_LABEL}-+-{'-'*COL_WIDTH_COUNT}-+-{'-'*COL_WIDTH_LINK}"
    report_lines.append(separator_row)

    # Data Rows
    for label in LABELS_TO_CHECK:
        command = [
            "gh", "issue", "list",
            "--repo", REPO,
            "--label", label,
            "--state", "open",
            "--limit", "1000",
            "--json", "number",
            "--jq", "length"
        ]
        exit_code, stdout, stderr = await _run_command(command, VULN_SCAN_ISSUES_REPO_PATH)
        
        count = "Error"
        if exit_code == 0 and stdout.strip().isdigit():
            count = int(stdout.strip())
        else:
            logger.error(f"Failed to get count for label '{label}': {stderr if stderr else 'Unknown error'}")

        issue_list_url = _get_issue_list_url(label)
        # Format for display: shorten label if necessary, ensure count is string
        display_label = label
        if len(display_label) > COL_WIDTH_LABEL:
            display_label = display_label[:COL_WIDTH_LABEL-3] + "..." # Truncate if too long

        data_row = f"{display_label:<{COL_WIDTH_LABEL}} | {str(count):<{COL_WIDTH_COUNT}} | <{issue_list_url}|View Issues>"
        report_lines.append(data_row)
    
    report_lines.append("```") # End code block

    # The "Filtered" section has been removed as per your request.
    # If it needs to be added back later, it can be re-inserted here.

    return report_lines
