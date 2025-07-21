import asyncio
import logging
import os
import urllib.parse
from typing import List, Tuple

logger = logging.getLogger(__name__)

VULN_SCAN_ISSUES_REPO_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'vuln-scan-issues'))
REPO = "nettools/vuln-scan-issues"
GHE_ISSUE_BASE_URL = f"https://github.ibm.com/{REPO}/issues?q=is%3Aissue+is%3Aopen"

LABELS_TO_CHECK = [
    "due:overdue",
    "owner:oculus_nettools",
    "owner:oculus_ssot",
    "owner:oculus_prelude",
    "due:nettools_overdue",  # special intersection logic
]

# Define composite/intersection labels. Key: "label" output, Value: [labels to AND]
SPECIAL_LABELS = {
    "due:nettools_overdue": ["owner:oculus_nettools", "due:overdue"],
}

def _get_issue_list_url(labels: List[str]) -> str:
    """Get intersection URL for 1 or more labels."""
    encoded = "".join([f"+label%3A{urllib.parse.quote_plus(lbl)}" for lbl in labels])
    return f"{GHE_ISSUE_BASE_URL}{encoded}"

async def _run_command(command: List[str], cwd: str) -> Tuple[int, str, str]:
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

async def get_vuln_ticket_report() -> List[str]:
    report_lines = []

    if not os.path.exists(VULN_SCAN_ISSUES_REPO_PATH):
        error_msg = f"❌ Error: `vuln-scan-issues` repo not found at `{VULN_SCAN_ISSUES_REPO_PATH}`.\n" \
                    f"Please ensure it's cloned as a sibling dir to `nettools-bot`."
        report_lines.append(error_msg)
        logger.error(error_msg)
        return report_lines

    report_lines.append("📊 *All Open Issues per Label*")
    COL_WIDTH_LABEL = 20
    COL_WIDTH_COUNT = 12
    COL_WIDTH_LINK = 11

    header_row = f"{'Label':<{COL_WIDTH_LABEL}} | {'Open Issues':<{COL_WIDTH_COUNT}} | Link"
    report_lines.append(f"```{header_row}")
    separator_row = f"{'-'*COL_WIDTH_LABEL}-+-{'-'*COL_WIDTH_COUNT}-+-{'-'*COL_WIDTH_LINK}"
    report_lines.append(separator_row)

    link_lines = []

    for label in LABELS_TO_CHECK:
        if label in SPECIAL_LABELS:
            label_query = SPECIAL_LABELS[label]
            command = [
                "gh", "issue", "list",
                "--repo", REPO,
            ] + [item for l in label_query for item in ("--label", l)] + [
                "--state", "open",
                "--limit", "1000",
                "--json", "number",
                "--jq", "length"
            ]
            url = _get_issue_list_url(label_query)
        else:
            command = [
                "gh", "issue", "list",
                "--repo", REPO,
                "--label", label,
                "--state", "open",
                "--limit", "1000",
                "--json", "number",
                "--jq", "length"
            ]
            url = _get_issue_list_url([label])

        exit_code, stdout, stderr = await _run_command(command, VULN_SCAN_ISSUES_REPO_PATH)
        count = "Error"
        if exit_code == 0 and stdout.strip().isdigit():
            count = int(stdout.strip())
        else:
            logger.error(f"Failed to get count for label '{label}': {stderr if stderr else 'Unknown error'}")

        display_label = label
        if len(display_label) > COL_WIDTH_LABEL:
            display_label = display_label[:COL_WIDTH_LABEL-3] + "..."

        data_row = f"{display_label:<{COL_WIDTH_LABEL}} | {str(count):<{COL_WIDTH_COUNT}} | <{url}|View Issues>"
        report_lines.append(data_row)
        link_lines.append(f"{label} link→ {url}")

    report_lines.append("```")  # End code block
    report_lines.extend(link_lines)
    return report_lines
