# main.py

import asyncio
import json
import logging
import os
import re
from datetime import datetime, timedelta
import pytz
from typing import List, Dict, Any, Optional, Tuple
import sys
import subprocess
import services.auto_assign_issues
from slack_bolt.async_app import AsyncApp
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.errors import SlackApiError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from dotenv import load_dotenv

# --- Import Services ---
from services.task_list import (
    initialize_task_service,
    add_task,
    get_tasks,
    mark_task_complete,
    delete_task
)
import services.tasks.reminders as reminders
import services.knowledge_base as knowledge_base_service

# Placeholder for oncall service - assuming it's available or will be.
# If oncall.py does not exist yet, you'll need to create a dummy file
# or temporarily comment out related lines.
try:
    import services.oncall as oncall_service
except ImportError:
    logger.warning("On-call service not found. On-call features will be disabled.")
    oncall_service = None

# NEW: Import the consolidated vulnerability manager
import services.vulnerability_manager as vulnerability_manager

# Load environment variables from .env file
load_dotenv()

# --- Configuration & Logging ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

os.environ.setdefault("BOT_TIMEZONE", "Asia/Kolkata")
BOT_TIMEZONE_STR = os.environ.get("BOT_TIMEZONE", "UTC")
NETTOOLS_BOT_CHANNEL_ID = os.environ.get("NETTOOLS_BOT_CHANNEL_ID")

logger.info(f"Using BOT_TIMEZONE: '{BOT_TIMEZONE_STR}'")
logger.info(f"Loaded NETTOOLS_BOT_CHANNEL_ID from .env: '{NETTOOLS_BOT_CHANNEL_ID}'")

app = AsyncApp(
    token=os.environ.get("SLACK_BOT_TOKEN"),
    signing_secret=os.environ.get("SLACK_SIGNING_SECRET")
)

# --- Global variable for BOT_USER_ID ---
BOT_USER_ID: Optional[str] = None

# --- Global Data Paths (for services) ---
DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
os.makedirs(DATA_DIR, exist_ok=True)

# --- Global Admin Message Block (for reusability) ---
admin_reload_message_block = {
    "type": "context",
    "elements": [
        {
            "type": "mrkdwn",
            "text": "💡 *Admin*: Use `reload docs` to update the knowledge base."
        }
    ]
}

# --- Initialize Modular Services ---
async def initialize_all_services(client: AsyncWebClient):
    """
    Initializes all modular services.
    This function should be called once the Slack app client is available.
    """
    global BOT_USER_ID
    if BOT_USER_ID is None:
        try:
            bot_info = await client.auth_test()
            BOT_USER_ID = bot_info["user_id"]
            logger.info(f"Fetched BOT_USER_ID: {BOT_USER_ID}")
        except SlackApiError as e:
            logger.error(f"Error fetching bot user ID: {e}", exc_info=True)
            pass

    initialize_task_service(data_dir=DATA_DIR)
    logger.info("Task service initialized.")

    reminders.initialize_reminder_system(client, BOT_TIMEZONE_STR)
    logger.info("Reminder system initialized.")

    knowledge_base_service.initialize_knowledge_base_system()
    logger.info("Knowledge base service initialized.")

    if oncall_service:
        oncall_service.initialize_oncall_service(BOT_TIMEZONE_STR)
        oncall_service.set_slack_client_for_oncall_service(client)
        logger.info("On-call service initialized.")
    else:
        logger.warning("On-call service not initialized (module not found).")

    logger.info("Vulnerability manager module loaded.")

    logger.info("All modular services initialized.")

# --- Custom Middleware (optional, but good for debugging) ---
async def log_middleware_events(body, logger, next):
    logger.debug("--- Incoming Event Body (from middleware) ---")
    logger.debug(json.dumps(body, indent=2))
    logger.debug("---------------------------------------------")
    return await next()

app.use(log_middleware_events)

# --- Helper Function to Post DM ---
async def post_to_user_dm(client: AsyncWebClient, user_id: str, blocks: list, text: str):
    """Helper function to post a message to a user's DM."""
    try:
        response = await client.conversations_open(users=[user_id])
        if response["ok"]:
            dm_channel_id = response["channel"]["id"]
            await client.chat_postMessage(
                channel=dm_channel_id,
                text=text,
                blocks=blocks,
                unfurl_links=False,
                unfurl_media=False
            )
            logger.info(f"Posted DM to user {user_id} in channel {dm_channel_id}")
        else:
            logger.error(f"Could not open DM with user {user_id}: {response['error']}")
    except Exception as e:
        logger.error(f"Error sending DM to user {user_id}: {e}")

# --- Common UI Blocks ---
TODO_MENU_BLOCKS = [
    {
        "type": "header",
        "text": {
            "type": "plain_text",
            "text": ":clipboard: Your Personal To-Do List"
        }
    },
    {
        "type": "section",
        "text": {
            "type": "mrkdwn",
            "text": "What would you like to do with your tasks?"
        }
    },
    {
        "type": "actions",
        "elements": [
            {
                "type": "button",
                "text": {
                    "type": "plain_text",
                    "text": "✍️ Add New Task",
                    "emoji": True
                },
                "style": "primary",
                "action_id": "open_add_task_modal"
            },
            {
                "type": "button",
                "text": {
                    "type": "plain_text",
                    "text": "👀 View All Tasks",
                    "emoji": True
                },
                "action_id": "view_all_tasks"
            },
            {
                "type": "button",
                "text": {
                    "type": "plain_text",
                    "text": "✅ Mark Task Complete",
                    "emoji": True
                },
                "action_id": "open_mark_complete_modal"
            },
            {
                "type": "button",
                "text": {
                    "type": "plain_text",
                    "text": "🗑️ Delete Task",
                    "emoji": True
                },
                "action_id": "open_delete_task_modal"
            }
        ]
    }
]

# --- Base Handlers ---
@app.event("app_home_opened")
async def handle_app_home_opened(client, event, logger):
    try:
        user_id = event["user"]
        await client.views_publish(
            user_id=user_id,
            view={
                "type": "home",
                "blocks": [
                    {
                        "type": "header",
                        "text": {
                            "type": "plain_text",
                            "text": "Welcome to NetTools Bot! :wave:"
                        }
                    },
                    {
                        "type": "section",
                        "text": {
                            "type": "mrkdwn",
                            "text": "I can help you with various tasks, from managing your to-do list to setting reminders and answering questions. Here's what I can do:"
                        }
                    },
                    {
                        "type": "actions",
                        "elements": [
                            {
                                "type": "button",
                                "text": {
                                    "type": "plain_text",
                                    "text": "📝 Manage To-Do List",
                                    "emoji": True
                                },
                                "action_id": "open_todo_menu"
                            },
                            {
                                "type": "button",
                                "text": {
                                    "type": "plain_text",
                                    "text": "⏰ Set Reminder",
                                    "emoji": True
                                },
                                "action_id": "open_reminder_modal"
                            },
                             {
                                "type": "button",
                                "text": {
                                    "type": "plain_text",
                                    "text": "📚 Ask a Question (KB)",
                                    "emoji": True
                                },
                                "action_id": "open_kb_modal"
                            },
                             {
                                "type": "button",
                                "text": {
                                    "type": "plain_text",
                                    "text": "📞 Add On-Call Schedule",
                                    "emoji": True
                                },
                                "action_id": "open_add_oncall_schedule_modal"
                            },
                            {
                                "type": "button",
                                "text": {
                                    "type": "plain_text",
                                    "text": "🛡️ Vulnerability Tools",
                                    "emoji": True
                                },
                                "action_id": "open_vulnerability_menu"
                            }
                        ]
                    },
                    {
                        "type": "divider"
                    },
                    {
                        "type": "section",
                        "text": {
                            "type": "mrkdwn",
                            "text": "You can also use slash commands like `/todo` or mention me with questions."
                        }
                    }
                ]
            }
        )
        logger.info(f"App Home published for user {user_id}")
    except Exception as e:
        logger.error(f"Error publishing App Home: {e}")

@app.event("app_mention")
async def handle_app_mention(body: Dict, say, client: AsyncWebClient):
    text = body["event"]["text"]
    user_id = body["event"]["user"]
    channel_id = body["event"]["channel"]
    logger.info(f"App mention event received from {user_id} in {channel_id}: {text}")

    if BOT_USER_ID is None:
        logger.error("BOT_USER_ID is still None. Cannot process app mention.")
        await say(channel=channel_id, text="Error: Bot not fully initialized. Please try again later.")
        return

    cleaned_text = re.sub(re.escape(f"<@{BOT_USER_ID}>"), "", text).strip()

    await general_message_handler_logic(
        text_raw=cleaned_text,
        user_id=user_id,
        channel_id=channel_id,
        say_function=say,
        is_direct_mention=True,
        client=client
    )

@app.event("message")
async def general_message_handler(message: Dict, say, client: AsyncWebClient):
    user_id = message.get("user")
    channel_id = message.get("channel")
    text_raw = message.get("text")

    if message.get("subtype") == "bot_message" or "bot_id" in message or user_id is None:
        logger.debug(f"Ignoring message from bot or without user: {message.get('subtype') or message.get('bot_id')}")
        return

    if message.get("subtype") and message["subtype"] != "message_changed":
        logger.debug(f"Ignoring message with subtype: {message.get('subtype')} - {text_raw}")
        return

    if text_raw is None:
        logger.debug(f"Ignoring message with no text content: {message}")
        return

    if BOT_USER_ID is None:
        logger.error("BOT_USER_ID is still None. Cannot process general message.")
        if channel_id:
            await say(channel=channel_id, text="Error: Bot not fully initialized. Please try again later.")
        return

    is_direct_mention = BOT_USER_ID and f"<@{BOT_USER_ID}>" in text_raw
    is_dedicated_channel_or_dm = (channel_id == NETTOOLS_BOT_CHANNEL_ID) or (message.get("channel_type") == 'im')

    logger.debug(f"Message received: '{text_raw}' from <@{user_id}> in {channel_id}")
    logger.debug(f"is_direct_mention: {is_direct_mention}")
    logger.debug(f"is_dedicated_channel_or_dm: {is_dedicated_channel_or_dm}")

    if not is_dedicated_channel_or_dm and not is_direct_mention:
        logger.debug(f"Ignoring message (neither dedicated channel/DM nor direct mention).")
        return

    cleaned_text = re.sub(re.escape(f"<@{BOT_USER_ID}>"), "", text_raw).strip() if is_direct_mention else text_raw.strip()

    await general_message_handler_logic(
        text_raw=cleaned_text,
        user_id=user_id,
        channel_id=channel_id,
        say_function=say,
        is_direct_mention=is_direct_mention,
        client=client
    )

async def general_message_handler_logic(text_raw: str, user_id: str, channel_id: str, say_function, is_direct_mention: bool = False, client: AsyncWebClient = None):
    cleaned_text_lower = text_raw.lower()
    logger.info(f"Processing command: '{text_raw}' from <@{user_id}> in {channel_id}")
    logger.debug(f"Cleaned Text for processing: '{text_raw}'")

    # --- ON-CALL COMMANDS ---
    oncall_match = re.match(r"^(oncall|who is oncall)\s*(?:(\d+)\s*(?:days?)?)?$", cleaned_text_lower)
    if oncall_service and oncall_match:
        blocks: List[Dict[str, Any]] = []
        fallback_text = "On-call information"
        num_days = None
        if oncall_match.group(2):
            try:
                num_days = int(oncall_match.group(2))
            except ValueError:
                num_days = None

        if num_days is not None:
            logger.info(f"Detected 'oncall {num_days} days' command. Fetching {num_days} days on-call.")
            await say_function(text=f"Fetching on-call data for the next {num_days} days, please wait...")
            blocks, fallback_text = await oncall_service.get_oncall_for_days_slack_blocks(user_id, num_days)
        elif cleaned_text_lower == "oncall today":
            logger.info("Detected 'oncall today' command. Fetching today's on-call.")
            await say_function(text="Fetching today's on-call data, please wait...")
            blocks, fallback_text = await oncall_service.get_oncall_today_slack_blocks(user_id)
        elif cleaned_text_lower in ["oncall 1 week", "oncall 7 days"]:
            logger.info("Detected 'oncall 1 week' or 'oncall 7 days' command. Fetching 7 days on-call.")
            await say_function(text="Fetching next 7 days on-call data, please wait...")
            blocks, fallback_text = await oncall_service.get_oncall_1week_slack_blocks(user_id)
        elif cleaned_text_lower in ["oncall 1 month", "oncall 30 days"]:
            logger.info("Detected 'oncall 1 month' or 'oncall 30 days' command. Fetching 30 days on-call.")
            await say_function(text="Fetching next 30 days on-call data, please wait...")
            blocks, fallback_text = await oncall_service.get_oncall_1month_slack_blocks(user_id)
        else:
            logger.info("Detected generic 'oncall' command. Presenting on-call options.")
            blocks = [
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"Hey <@{user_id}>! What on-call information are you looking for?"
                    }
                },
                {
                    "type": "actions",
                    "elements": [
                        {
                            "type": "button",
                            "text": {"type": "plain_text", "text": "Today's On-Call", "emoji": True},
                            "value": "today_oncall",
                            "action_id": "oncall_today_button",
                            "style": "primary"
                        },
                        {
                            "type": "button",
                            "text": {"type": "plain_text", "text": "Next 7 Days", "emoji": True},
                            "value": "1_week_oncall",
                            "action_id": "oncall_1week_button",
                            "style": "primary"
                        },
                        {
                            "type": "button",
                            "text": {"type": "plain_text", "text": "Next 30 Days", "emoji": True},
                            "value": "1_month_oncall",
                            "action_id": "oncall_1month_button",
                            "style": "primary"
                        },
                         {
                            "type": "button",
                            "text": {
                                "type": "plain_text",
                                "text": "📞 Add New On-Call",
                                "emoji": True
                            },
                            "action_id": "open_add_oncall_schedule_modal"
                        }
                    ]
                }
            ]
            fallback_text = "On-call options"

        try:
            if blocks:
                await say_function(blocks=blocks, text=fallback_text)
        except Exception as e: # This except should be at the same level as the try
            logger.error(f"Error sending on-call message: {e}", exc_info=True)
            await say_function(channel=channel_id, blocks=[
                {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong fetching on-call information. Error: {e}"}},
                {"type": "divider"}
            ])
        await say_function(text="", blocks=[{"type": "divider"}])
        return
    elif oncall_match: # If oncall_service is None but command was matched
        await say_function(channel=channel_id, text="On-call features are currently disabled. Please contact the bot administrator.")
        return

    # --- ON-CALL SCHEDULE MANAGEMENT (TEXT COMMAND) ---
    if oncall_service and (cleaned_text_lower == "oncall schedule" or cleaned_text_lower == "add oncall schedule"):
        logger.info(f"User {user_id} requested to add on-call schedule via text. Instructing to use button/slash command.")
        await say_function(text="To add an on-call schedule, please use the dedicated `📞 Add On-Call Schedule` button in my App Home, or the `/oncall-schedule` slash command. This feature requires an interactive form.")
        return

    # --- TASK LIST COMMANDS ---
    # --- TASK LIST COMMANDS ---
    if re.match(r"^(todo|to-do|tasks|task)$", cleaned_text_lower):
        logger.info(f"Received 'todo' command from user {user_id}. Presenting To-Do menu in DM.")
        if client:
            await present_todo_menu(client, user_id)
        else:
            await say_function(channel=channel_id, text="Error: Could not access client for DM. Please try `help`.")
        await say_function(text="", blocks=[{"type": "divider"}])
        return

    # --- REMINDER COMMANDS ---
    # --- REMINDER COMMANDS ---
    if cleaned_text_lower.startswith("remind"):
        logger.info("Detected 'remind' command. Dispatching to reminder handler.")
        try:
            await reminders.handle_reminder_command(
                text_after_mention=text_raw,
                user_id=user_id,
                channel_id=channel_id,
                say_function=say_function
            )
        except Exception as e:
            logger.error(f"Error in reminder handler: {e}", exc_info=True)
            await say_function(channel=channel_id, blocks=[
                {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong with the reminder command. Error: {e}"}},
                {"type": "divider"}
            ])
        await say_function(text="", blocks=[{"type": "divider"}])
        return

    # --- VULNERABILITY COMMANDS ---
    # This block for generic "vulnerability" or "vuln" command
    if cleaned_text_lower in ["vulnerability", "vuln"]:
        logger.info(f"User {user_id} requested vulnerability menu via text. Opening modal or showing button.")
        # Instead of opening a modal directly, we show a button, as modals need trigger_id
        await say_function(
            channel=channel_id,
            blocks=[
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": "Click the button to access the Oculus Vulnerabilities:"
                    },
                    "accessory": {
                        "type": "button",
                        "text": {
                            "type": "plain_text",
                            "text": "🎫 View Vuln Tickets",
                            "emoji": True
                        },
                        "action_id": "view_vuln_tickets_report"
                    }
                }
            ]
        )
        await say_function(text="", blocks=[{"type": "divider"}])
        return

    # --- VIEW VULN TICKETS COMMAND (TEXT) ---
    if cleaned_text_lower in ["vuln tickets", "vulnerability tickets"]:
        logger.info(f"User {user_id} requested to view vulnerability tickets via text.")
        # Call the vulnerability manager to get blocks and post directly
        blocks, fallback_text = await vulnerability_manager.view_vuln_tickets_slack_blocks(user_id, client, channel_id)
        if blocks:
            await say_function(channel=channel_id, blocks=blocks, text=fallback_text)
        else:
            await say_function(channel=channel_id, text="Could not retrieve vulnerability tickets.")
        await say_function(text="", blocks=[{"type": "divider"}])
        return

    # --- NEW: MONTHLY ISSUE STATS COMMAND ---
    if cleaned_text_lower in ["monthly issue stats", "monthly vuln stats"]:
        logger.info(f"User {user_id} requested monthly issue statistics.")
        await say_function(channel=channel_id, text="Fetching monthly issue statistics, please wait...")
        stats_blocks = await vulnerability_manager.get_monthly_issue_stats_slack_blocks()
        if stats_blocks:
            await say_function(channel=channel_id, blocks=stats_blocks, text="Monthly Issue Statistics")
        else:
            await say_function(channel=channel_id, text="Could not retrieve monthly issue statistics.")
        await say_function(text="", blocks=[{"type": "divider"}])
        return

    # --- HELP COMMANDS ---
    if cleaned_text_lower.startswith("help"):
        match_general_help = re.match(r"^(help)$", cleaned_text_lower)
        match_service_help = re.match(r"^(help)\s+(.+)$", cleaned_text_lower)

        if match_general_help:
            logger.info("Received general help command.")
            general_text_block = {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"👋 Hey <@{user_id}>! I'm your *Nettools Bot*, here to help. 🤖\n\n"
                        f"I can:"
                    )
                }
            }
            blocks = [general_text_block]
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*🚀 Tasks:*\n"
                            "• `remind me to <message> at <time>`: Set a personal reminder.\n"
                            "• `remind #<channel> tomorrow at 10 AM to start daily standup`\n"
                            "• `remind help`: Get more details on reminder commands."
                }
            })
            blocks.append({
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Reminders ⏰", "emoji": True},
                        "value": "remind_help_command",
                        "action_id": "general_remind_help_button",
                        "style": "primary"
                    },
                    {
                        "type": "button",
                        "text": {
                            "type": "plain_text",
                            "text": "Manage To-Do List 📋",
                            "emoji": True
                        },
                        "style": "primary",
                        "action_id": "open_todo_menu"
                    }
                ]
            })
            blocks.append({"type": "divider"})
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "\n📚 *Knowledge Base Services:*\n"
                            "• `services`: See all available knowledge base topics.\n"
                            "• `kb <topic>`: Search the knowledge base for a specific topic (e.g., `kb alert` for alert docs).\n"
                            "• `help <service name>`: Get detailed help for a specific service (e.g., `help logging`).\n"
                            "Click a button below to explore our documentation for various services."
                }
            })
            kb_service_button_blocks = knowledge_base_service.get_all_services_buttons()
            if kb_service_button_blocks:
                blocks.extend(kb_service_button_blocks)
            else:
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": "_(No knowledge base services currently available. Please ensure .md files exist in your `docs/` directory.)_"
                    }
                })
            blocks.append({"type": "divider"})
            if oncall_service:
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": "*📞 On-Call Information*\n"
                                "Get the current on-call schedule from PagerDuty:\n"
                                "• `oncall today`: See who's primary on-call today.\n"
                                "• `oncall 7 days`: See the full schedule for the next week.\n"
                                "• `oncall 30 days`: See the full schedule for the next month.\n"
                                "• `oncall <number> days`: See schedule for a custom number of days."
                    }
                })
                blocks.append({
                    "type": "actions",
                    "elements": [
                        {
                            "type": "button",
                            "action_id": "oncall_today_button_from_help",
                            "text": {
                                "type": "plain_text",
                                "text": "Today's On-Call",
                                "emoji": True
                            },
                            "value": "today_oncall",
                            "style": "primary"
                        },
                        {
                            "type": "button",
                            "action_id": "oncall_1week_button_from_help",
                            "text": {
                                "type": "plain_text",
                                "text": "Next 7 Days On-Call",
                                "emoji": True
                            },
                            "value": "1_week_oncall",
                            "style": "primary"
                        },
                        {
                            "type": "button",
                            "action_id": "oncall_1month_button_from_help",
                            "text": {
                                "type": "plain_text",
                                "text": "Next 30 Days On-Call",
                                "emoji": True
                            },
                            "value": "1_month_oncall",
                            "style": "primary"
                        },
                         {
                            "type": "button",
                            "text": {
                                "type": "plain_text",
                                "text": "📞 Add New On-Call",
                                "emoji": True
                            },
                            "action_id": "open_add_oncall_schedule_modal"
                        }
                    ]
                })
                blocks.append({"type": "divider"})
            
            blocks.append({ # Vulnerability Help Section
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*🛡️ Vulnerability Tools*\n"
                            "• `vulnerability` or `vuln`: Opens a menu for vulnerability features.\n"
                            "• `vuln tickets`: View vulnerability tickets report.\n"
                            "• `monthly issue stats`: View monthly open/closed issue statistics."
                }
            })
            blocks.append({
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {
                            "type": "plain_text",
                            "text": "🎫 View Vuln Tickets",
                            "emoji": True
                        },
                        "action_id": "view_vuln_tickets_report",
                        "style": "primary"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "✉️ Send Daily Report Now", "emoji": True},
                        "action_id": "send_daily_vuln_report_now"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "✉️ Add Auto Label", "emoji": True},
                        "action_id": "add_auto_label"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "📊 Monthly Issue Stats", "emoji": True},
                        "action_id": "view_monthly_issue_stats_button"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "🤖 Auto Assign"},
                        "action_id": "auto_assign_vuln_issues"
                    }
                ]
            })
            blocks.append({"type": "divider"})
            blocks.append(admin_reload_message_block)
            blocks.append({"type": "divider"})
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "What can I do for you? ✨"
                }
            })
            try:
                await say_function(text="Nettools Bot Help", blocks=blocks)
            except Exception as e:
                logger.error(f"Error sending general help message: {e}", exc_info=True)

        elif match_service_help:
            service_query = match_service_help.group(2).lower()
            matched_service_key = knowledge_base_service.find_matching_service(service_query)

            if matched_service_key:
                logger.info(f"Received help for service: '{matched_service_key}' (original query: '{service_query}').")
                blocks, fallback_text = knowledge_base_service.get_service_help_blocks(matched_service_key, user_id=user_id)
                blocks.append(admin_reload_message_block)
                blocks.append({"type": "divider"})
                try:
                    await say_function(text=fallback_text, blocks=blocks)
                except Exception as e:
                    logger.error(f"Error sending service help message: {e}", exc_info=True)
            else:
                available_services = ", ".join([f"`{s.replace('-', ' ')}`" for s in knowledge_base_service.get_available_service_names()])
                response_blocks = [
                    {"type": "section", "text": {"type": "mrkdwn", "text": f"Sorry <@{user_id}>, I don't have information for service related to `{service_query}`. Available services are: {available_services}."}},
                    admin_reload_message_block,
                    {"type": "divider"}
                ]
                try:
                    await say_function(blocks=response_blocks)
                except Exception as e:
                    logger.error(f"Error sending unknown service help message: {e}", exc_info=True)
        await say_function(text="", blocks=[{"type": "divider"}])
        return

    # --- SERVICES COMMAND ---
    if cleaned_text_lower == "services" or cleaned_text_lower == "service":
        logger.info("Received 'services' command. Displaying available KB services.")
        intro_block = {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": "📚 *Here are the Knowledge Base Services I can help with:*\n"
                        "Click a button below to explore their documentation."
            }
        }
        all_blocks = [intro_block]
        service_buttons_blocks = knowledge_base_service.get_all_services_buttons()
        if service_buttons_blocks:
            all_blocks.extend(service_buttons_blocks)
        else:
            all_blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "_(No knowledge base services currently available. Please ensure .md files exist in your `docs/` directory.)_"
                }
            })
        all_blocks.append(admin_reload_message_block)
        all_blocks.append({"type": "divider"})
        try:
            await say_function(text="Available Services", blocks=all_blocks)
        except Exception as e:
            logger.error(f"Error sending 'services' command response: {e}", exc_info=True)
        await say_function(text="", blocks=[{"type": "divider"}])
        return

    # --- RELOAD DOCS COMMAND ---
    if cleaned_text_lower == "reload docs":
        logger.info(f"Admin command 'reload docs' received from <@{user_id}>. Reloading knowledge base.")
        try:
            knowledge_base_service.initialize_knowledge_base_system()
            response_blocks = [
                {"type": "section", "text": {"type": "mrkdwn", "text": "✅ Knowledge base reloaded successfully!"}},
                {"type": "divider"}
            ]
            await say_function(blocks=response_blocks)
        except Exception as e:
            logger.error(f"Error reloading knowledge base: {e}", exc_info=True)
            response_blocks = [
                {"type": "section", "text": {"type": "mrkdwn", "text": f"❌ Failed to reload knowledge base. Error: {e}"}},
                {"type": "divider"}
            ]
            await say_function(blocks=response_blocks)
        await say_function(text="", blocks=[{"type": "divider"}])
        return

    # --- KNOWLEDGE BASE QUERY (Default Fallback) ---
    else:
        processed, blocks, fallback_text = knowledge_base_service.process_query_command(
            text_raw, user_id
        )
        if processed:
            blocks.append(admin_reload_message_block)
            blocks.append({"type": "divider"})
            try:
                await say_function(text=fallback_text, blocks=blocks)
            except Exception as e:
                logger.error(f"Error sending KB query response: {e}", exc_info=True)
                await say_function(blocks=[
                    {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong when trying to send the knowledge base response. Error: {e}"}},
                    {"type": "divider"}
                ])
        else:
            logger.info(f"Unhandled message from <@{user_id}> in {channel_id}: '{text_raw}'")
            if is_direct_mention or channel_id == NETTOOLS_BOT_CHANNEL_ID:
                response_blocks = [
                    {"type": "section", "text": {"type": "mrkdwn", "text": f"Sorry <@{user_id}>, I didn't understand that. You can try `help` to see what I can do."}},
                    {"type": "divider"}
                ]
                try:
                    await say_function(blocks=response_blocks)
                except Exception as e:
                    logger.error(f"Error sending 'did not understand' message: {e}", exc_info=True)
        await say_function(text="", blocks=[{"type": "divider"}])
        return

# --- Slack Action Handlers ---

# On-call button click handlers
@app.action("oncall_today_button")
@app.action("oncall_today_button_from_help")
async def handle_oncall_today_button_click(ack, body, respond, client, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User <@{user_id}> clicked 'Today's On-Call' button.")
    await respond(text="Fetching on-call data, please wait...")
    if oncall_service:
        try:
            blocks, fallback_text = await oncall_service.get_oncall_today_slack_blocks(user_id)
            await client.chat_postMessage(
                channel=channel_id,
                blocks=blocks,
                text=fallback_text
            )
            logger.info(f"Posted today's on-call schedule to channel {channel_id}.")
        except Exception as e:
            logger.error(f"Failed to handle 'Today's On-Call' button click for user {user_id}: {e}", exc_info=True)
            await respond(f"Oops! I couldn't fetch today's on-call information right now. Error: {e}")
    else:
        await respond("On-call features are currently disabled. Please contact the bot administrator.")
    await client.chat_postMessage(channel=channel_id, text="",  blocks=[{"type": "divider"}])

@app.action("oncall_1week_button")
@app.action("oncall_1week_button_from_help")
async def handle_oncall_1week_button_click(ack, body, respond, client, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User <@{user_id}> clicked 'Next 7 Days On-Call' button.")
    await respond(text="Fetching on-call data, please wait...")
    if oncall_service:
        try:
            blocks, fallback_text = await oncall_service.get_oncall_1week_slack_blocks(user_id)
            await client.chat_postMessage(
                channel=channel_id,
                blocks=blocks,
                text=fallback_text
            )
            logger.info(f"Posted next 7 days on-call schedule to channel {channel_id}.")
        except Exception as e:
            logger.error(f"Failed to handle 'Next 7 Days On-Call' button click for user {user_id}: {e}", exc_info=True)
            await respond(f"Oops! I couldn't fetch the 1-week on-call information right now. Error: {e}")
    else:
        await respond("On-call features are currently disabled. Please contact the bot administrator.")
    await client.chat_postMessage(channel=channel_id, text="", blocks=[{"type": "divider"}])

@app.action("oncall_1month_button")
@app.action("oncall_1month_button_from_help")
async def handle_oncall_1month_button_click(ack, body, respond, client, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User <@{user_id}> clicked 'Next 30 Days On-Call' button.")
    await respond(text="Fetching on-call data, please wait...")
    if oncall_service:
        try:
            blocks, fallback_text = await oncall_service.get_oncall_1month_slack_blocks(user_id)
            await client.chat_postMessage(
                channel=channel_id,
                blocks=blocks,
                text=fallback_text
            )
            logger.info(f"Posted next 30 days on-call schedule to channel {channel_id}.")
        except Exception as e:
            logger.error(f"Failed to handle 'Next 30 Days On-Call' button click for user {user_id}: {e}", exc_info=True)
            await respond(f"Oops! I couldn't fetch the 1-month on-call information right now. Error: {e}")
    else:
        await respond("On-call features are currently disabled. Please contact the bot administrator.")
    await client.chat_postMessage(channel=channel_id, text="", blocks=[{"type": "divider"}])

@app.action(re.compile(r"^([a-zA-Z0-9_-]+)_topic_query_button_.*"))
async def handle_kb_button_click(ack, body, say, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    action_id = body["actions"][0]["action_id"]
    selected_query = body["actions"][0]["value"]

    match = re.match(r"^([a-zA-Z0-9_-]+)_topic_query_button_.*", action_id)
    if not match:
        logger.error(f"Could not parse service name from action_id: {action_id}")
        await say(channel=channel_id, blocks=[
            {"type": "section", "text": {"type": "mrkdwn", "text": "Error: Could not determine service for this action."}},
            {"type": "divider"}
        ])
        await say(channel=channel_id, text="", blocks=[{"type": "divider"}])
        return

    service_name = match.group(1)
    logger.info(f"User <@{user_id}> clicked {service_name} button for query: '{selected_query}' in channel {channel_id}")

    blocks, fallback_text = knowledge_base_service.process_button_query(
        service_name, selected_query, user_id
    )
    blocks.append(admin_reload_message_block)
    blocks.append({"type": "divider"})
    try:
        await say(channel=channel_id, text=fallback_text, blocks=blocks)
    except Exception as e:
        logger.error(f"Error sending button action response: {e}", exc_info=True)
        await say(channel=channel_id, blocks=[
            {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong when trying to send the button response. Error: {e}"}},
            {"type": "divider"}
        ])
    await say(channel=channel_id, text="", blocks=[{"type": "divider"}])

@app.action(re.compile(r"^service_help_button_.*"))
async def handle_service_help_button_click(ack, body, say, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    action_id = body["actions"][0]["action_id"]
    service_key_from_value = body["actions"][0]["value"]
    service_key = service_key_from_value.replace('_', '-')

    logger.info(f"User <@{user_id}> clicked service help button for service: '{service_key}' in channel {channel_id}")

    blocks, fallback_text = knowledge_base_service.get_service_help_blocks(service_key, user_id)
    blocks.append(admin_reload_message_block)
    blocks.append({"type": "divider"})
    try:
        await say(channel=channel_id, text=fallback_text, blocks=blocks)
    except Exception as e:
        logger.error(f"Error sending service help button response: {e}", exc_info=True)
        await say(channel=channel_id, blocks=[
            {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong when trying to send the service help. Error: {e}"}},
            {"type": "divider"}
        ])
    await say(channel=channel_id, text="", blocks=[{"type": "divider"}])

@app.action("general_remind_help_button")
async def handle_general_remind_help_button_click(ack, body, say, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User <@{user_id}> clicked general reminders help button in channel {channel_id}")
    try:
        await reminders.handle_reminder_command(
            text_after_mention="help",
            user_id=user_id,
            channel_id=channel_id,
            say_function=say
        )
    except Exception as e:
        logger.error(f"Error handling general remind help button: {e}", exc_info=True)
        await say(channel=channel_id, blocks=[
            {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong when trying to get reminder help. Error: {e}"}},
            {"type": "divider"}
        ])
    await say(channel=channel_id, text="", blocks=[{"type": "divider"}])


@app.action("submit_quick_reminder_message")
async def handle_submit_quick_reminder_message(ack, body, say, logger):
    await ack()
    user_id = body["user"]["id"]
    current_context_channel_id = body["channel"]["id"]
    try:
        reminder_message = body["state"]["values"]["reminder_text_input_block"]["reminder_text_input_action"]["value"]
        decoded_payload = json.loads(body["actions"][0]["value"])
        scheduled_time_timestamp = decoded_payload["time"]
        target_channel_for_reminder = decoded_payload["channel"]
        target_user_for_reminder = decoded_payload["user"]

        scheduled_time_bot_tz = datetime.fromtimestamp(scheduled_time_timestamp, tz=pytz.timezone(BOT_TIMEZONE_STR))

        logger.info(f"Submitting quick reminder from button for <@{user_id}>: '{reminder_message}' at {scheduled_time_bot_tz} in {target_channel_for_reminder}")

        await reminders.set_new_reminder(
            message=reminder_message,
            scheduled_time=scheduled_time_bot_tz,
            target_channel=target_channel_for_reminder,
            user_id=target_user_for_reminder,
            say_function=say
        )
    except Exception as e:
        logger.error(f"Error processing quick reminder message submission: {e}", exc_info=True)
        await say(channel=current_context_channel_id, text=f"Oops, something went wrong when setting your quick reminder. Error: {e}")
    await say(channel=current_context_channel_id, text="", blocks=[{"type": "divider"}])


@app.action(re.compile(r"^open_quick_reminder_modal_.*"))
async def handle_open_quick_reminder_modal(ack, body, client, logger):
    await ack()
    user_id = body["user"]["id"]
    trigger_id = body["trigger_id"]

    button_value_str = body["actions"][0]["value"]
    button_payload = json.loads(button_value_str)

    time_offset_value = button_payload["time_offset_value"]
    time_offset_unit = button_payload["time_offset_unit"]

    unit_display = time_offset_unit.rstrip('s')
    if time_offset_value > 1:
        unit_display += 's'
    placeholder_text = f"e.g., Remind me to do something in {time_offset_value} {unit_display}"

    private_metadata = json.dumps({
        "time_offset_value": time_offset_value,
        "time_offset_unit": time_offset_unit
    })

    try:
        await client.views_open(
            trigger_id=trigger_id,
            view={
                "type": "modal",
                "callback_id": "submit_quick_reminder_modal_with_message",
                "title": {"type": "plain_text", "text": "Set Quick Reminder"},
                "private_metadata": private_metadata,
                "blocks": [
                    {
                        "type": "section",
                        "text": {
                            "type": "mrkdwn",
                            "text": f"You've chosen a quick reminder for *{time_offset_value} {unit_display}* from now. What should I remind you about?"
                        }
                    },
                    {
                        "type": "input",
                        "block_id": "reminder_message_block",
                        "label": {"type": "plain_text", "text": "Reminder Message"},
                        "element": {
                            "type": "plain_text_input",
                            "action_id": "reminder_message_input",
                            "multiline": True,
                            "placeholder": {"type": "plain_text", "text": placeholder_text}
                        }
                    }
                ],
                "submit": {"type": "plain_text", "text": "Set Reminder"}
            }
        )
        logger.info(f"Opened quick reminder modal for user {user_id} with time offset {time_offset_value} {time_offset_unit}.")
    except Exception as e:
        logger.error(f"Error opening quick reminder modal: {e}", exc_info=True)
        await client.chat_postEphemeral(
            channel=body["channel"]["id"],
            user=user_id,
            text=f"❌ Failed to open reminder form: {e}"
        )

@app.view("submit_quick_reminder_modal_with_message")
async def submit_quick_reminder_modal_with_message(ack, view, client, body, say, logger):
    await ack()
    user_id = body["user"]["id"]

    private_metadata = json.loads(view["private_metadata"])
    time_offset_value = private_metadata["time_offset_value"]
    time_offset_unit = private_metadata["time_offset_unit"]

    reminder_message = view["state"]["values"]["reminder_message_block"]["reminder_message_input"]["value"]

    if not reminder_message or not reminder_message.strip():
        await client.chat_postEphemeral(
            channel=user_id,
            user=user_id,
            text="❌ Reminder message cannot be empty. Please provide a message for your reminder."
        )
        return

    try:
        now_in_bot_tz = datetime.now(pytz.timezone(BOT_TIMEZONE_STR))

        scheduled_time = now_in_bot_tz + timedelta(**{time_offset_unit: time_offset_value})

        success = await reminders.set_new_reminder(
            message=reminder_message,
            scheduled_time=scheduled_time,
            target_channel=user_id,
            user_id=user_id,
            say_function=say
        )

        if success:
            logger.info(f"Quick reminder set successfully by {user_id} for {time_offset_value} {time_offset_unit}.")
        else:
            logger.warning(f"Failed to set quick reminder by {user_id} for {time_offset_value} {time_offset_unit}. (Likely time in past)")

    except Exception as e:
        logger.error(f"Error submitting quick reminder modal: {e}", exc_info=True)
        await client.chat_postEphemeral(
            channel=user_id,
            user=user_id,
            text=f"❌ An error occurred while setting your quick reminder: {e}"
        )

# --- To-Do List Handlers ---
async def present_todo_menu(client: AsyncWebClient, user_id: str, trigger_id: str = None):
    if trigger_id:
        try:
            await client.views_open(
                trigger_id=trigger_id,
                view={
                    "type": "modal",
                    "callback_id": "todo_menu_modal",
                    "title": {"type": "plain_text", "text": "To-Do List Menu"},
                    "blocks": TODO_MENU_BLOCKS
                }
            )
            logger.info(f"Opened To-Do menu modal for user {user_id}")
        except SlackApiError as e:
            logger.error(f"Error opening To-Do menu modal for user {user_id}: {e}")
            await post_to_user_dm(client, user_id, TODO_MENU_BLOCKS, "Your To-Do List Menu")
    else:
        await post_to_user_dm(client, user_id, TODO_MENU_BLOCKS, "Your To-Do List Menu")

@app.command("/todo")
async def handle_todo_slash_command(ack, body, client):
    await ack()
    user_id = body.get("user_id")
    trigger_id = body.get("trigger_id")
    await present_todo_menu(client, user_id, trigger_id)

@app.message("todo|to-do|tasks|task")
async def handle_todo_message(message, client):
    user_id = message["user"]
    if message.get("channel_type") != 'im':
        try:
            await client.chat_delete(channel=message["channel"], ts=message["ts"])
            logger.info(f"Deleted triggering message from user {user_id} in channel {message['channel']}")
        except SlackApiError as e:
            logger.warning(f"Could not delete message for todo command: {e.response['error']}")
    await present_todo_menu(client, user_id)

@app.action("open_todo_menu")
async def handle_open_todo_menu(ack, body, client):
    await ack()
    user_id = body["user"]["id"]
    await present_todo_menu(client, user_id, None)

@app.action("open_add_task_modal")
async def open_add_task_modal(ack, body, client):
    await ack()
    await client.views_open(
        trigger_id=body["trigger_id"],
        view={
            "type": "modal",
            "callback_id": "submit_add_task_modal",
            "title": {"type": "plain_text", "text": "Add a New To-Do Task"},
            "blocks": [
                {
                    "type": "input",
                    "block_id": "task_input_block",
                    "label": {"type": "plain_text", "text": "Task Description"},
                    "element": {
                        "type": "plain_text_input",
                        "action_id": "task_description_input",
                        "multiline": True,
                        "placeholder": {"type": "plain_text", "text": "e.g., Follow up on project X, Prepare Q3 report"}
                    }
                }
            ],
            "submit": {"type": "plain_text", "text": "Add Task"}
        }
    )

@app.view("submit_add_task_modal")
async def submit_add_task_modal(ack, view, client, body):
    await ack()
    user_id = body["user"]["id"]
    raw_task_description = view["state"]["values"]["task_input_block"]["task_description_input"]["value"]

    if not raw_task_description or not raw_task_description.strip():
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": "❌ Task description cannot be empty. Please try again."}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="Task description empty"
        )
        return

    tasks_to_add = [line.strip() for line in raw_task_description.splitlines() if line.strip()]
    added_count = 0
    for description in tasks_to_add:
        if description:
            add_task(user_id, description)
            logger.info(f"Task added for user {user_id}: '{description}'")
            added_count += 1

    if added_count > 0:
        confirmation_text = f"✅ Added {added_count} new task(s)."
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": confirmation_text}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text=confirmation_text
        )
    else:
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": "No valid tasks were provided."}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="No valid tasks provided"
        )

@app.action("view_all_tasks")
async def handle_view_all_tasks(ack, body, client):
    await ack()
    user_id = body["user"]["id"]
    await view_all_tasks_in_dm(client, user_id)

async def view_all_tasks_in_dm(client: AsyncWebClient, user_id: str):
    """Helper to generate and send all tasks to user's DM."""
    open_tasks = get_tasks(user_id, completed=False)
    completed_tasks = get_tasks(user_id, completed=True)
    logger.debug(f"Displaying tasks for user {user_id}. Open: {open_tasks}, Completed: {completed_tasks}")

    blocks = []
    if not open_tasks and not completed_tasks:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "🥳 You have no tasks yet! Use `✍️ Add New Task` to get started."}})
    else:
        blocks.append({"type": "header", "text": {"type": "plain_text", "text": "Your To-Do List"}})
        if open_tasks:
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "*📝 Open Tasks:*"}})
            for task in open_tasks:
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"• {task['description']}"
                    }
                })
        else:
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "🎉 No open tasks! You're all caught up."}})

        if completed_tasks:
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "\n*✅ Completed Tasks:*"}})
            for task in completed_tasks:
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"• ~{task['description']}~"
                    }
                })
    blocks.append({"type": "divider"})
    blocks.extend(TODO_MENU_BLOCKS)
    await post_to_user_dm(client, user_id, blocks, "Your To-Do List")

@app.action("open_mark_complete_modal")
async def open_mark_complete_modal(ack, body, client):
    await ack()
    user_id = body["user"]["id"]
    open_tasks = get_tasks(user_id, completed=False)

    if not open_tasks:
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": "✅ You have no open tasks to mark complete!"}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="No open tasks to complete."
        )
        return

    options = []
    for task in open_tasks:
        options.append({
            "text": {"type": "plain_text", "text": task["description"]},
            "value": task["id"]
        })

    await client.views_open(
        trigger_id=body["trigger_id"],
        view={
            "type": "modal",
            "callback_id": "submit_mark_complete_modal",
            "title": {"type": "plain_text", "text": "Mark Task(s) Complete"},
            "blocks": [
                {
                    "type": "input",
                    "block_id": "task_select_block_complete",
                    "label": {"type": "plain_text", "text": "Select task to mark complete"},
                    "element": {
                        "type": "static_select",
                        "placeholder": {"type": "plain_text", "text": "Choose a task"},
                        "options": options,
                        "action_id": "selected_task_complete_input"
                    }
                }
            ],
            "submit": {"type": "plain_text", "text": "Mark Complete"}
        }
    )

@app.view("submit_mark_complete_modal")
async def submit_mark_complete_modal(ack, view, client, body):
    await ack()
    user_id = body["user"]["id"]
    selected_option = view["state"]["values"]["task_select_block_complete"]["selected_task_complete_input"]["selected_option"]
    selected_task_id = selected_option["value"]
    selected_task_desc = selected_option["text"]["text"]

    success = mark_task_complete(user_id, selected_task_id)
    logger.info(f"Attempted to mark task '{selected_task_id}' for user {user_id} as complete. Success: {success}")

    if success:
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": f"✅ Task marked complete: *'{selected_task_desc}'*"}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="Task marked complete"
        )
    else:
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": "❌ Failed to mark task complete (already complete or not found)."}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="Failed to mark task complete"
        )

@app.action("open_delete_task_modal")
async def open_delete_task_modal(ack, body, client):
    await ack()
    user_id = body["user"]["id"]
    all_tasks = get_tasks(user_id, completed=None)

    if not all_tasks:
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": "🗑️ You have no tasks to delete!"}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="No tasks to delete."
        )
        return

    options = []
    for task in all_tasks:
        status = "(Completed)" if task["completed"] else "(Open)"
        options.append({
            "text": {"type": "plain_text", "text": f"{task['description']} {status}"},
            "value": task["id"]
        })

    await client.views_open(
        trigger_id=body["trigger_id"],
        view={
            "type": "modal",
            "callback_id": "submit_delete_task_modal",
            "title": {"type": "plain_text", "text": "Delete Task"},
            "blocks": [
                {
                    "type": "input",
                    "block_id": "task_select_block_delete",
                    "label": {"type": "plain_text", "text": "Select task to delete"},
                    "element": {
                        "type": "static_select",
                        "placeholder": {"type": "plain_text", "text": "Choose a task"},
                        "options": options,
                        "action_id": "selected_task_delete_input"
                    }
                }
            ],
            "submit": {"type": "plain_text", "text": "Delete Task"}
        }
    )

@app.view("submit_delete_task_modal")
async def submit_delete_task_modal(ack, view, client, body):
    await ack()
    user_id = body["user"]["id"]
    selected_option = view["state"]["values"]["task_select_block_delete"]["selected_task_delete_input"]["selected_option"]
    selected_task_id = selected_option["value"]
    selected_task_desc = selected_option["text"]["text"]

    success = delete_task(user_id, selected_task_id)
    logger.info(f"Attempted to delete task '{selected_task_id}' for user {user_id}. Success: {success}")

    if success:
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": f"🗑️ Task deleted: *'{selected_task_desc}'*"}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="Task deleted successfully"
        )
    else:
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": "❌ Failed to delete task (not found)."}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="Failed to delete task"
        )

@app.action("open_reminder_modal")
async def open_reminder_modal(ack, body, client):
    await ack()
    trigger_id = body["trigger_id"]
    await reminders.open_reminder_modal(client, trigger_id)


@app.view("submit_reminder_modal")
async def submit_reminder_modal(ack, view, client, body):
    await ack()
    user_id = body["user"]["id"]
    await reminders.handle_reminder_submission(client, user_id, view)

@app.action("open_kb_modal")
async def open_kb_modal(ack, body, client):
    await ack()
    trigger_id = body["trigger_id"]
    await knowledge_base_service.open_knowledge_base_modal(client, trigger_id)

@app.view("submit_kb_query_modal")
async def submit_kb_query_modal(ack, view, client, body):
    await ack()
    user_id = body["user"]["id"]
    await knowledge_base_service.handle_knowledge_base_query(client, user_id, view)

@app.action("open_add_oncall_schedule_modal")
async def handle_open_add_oncall_schedule_modal(ack, body, client):
    await ack()
    trigger_id = body.get("trigger_id")
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    if oncall_service:
        await oncall_service.open_add_schedule_modal(client, trigger_id, channel_id, user_id)
    else:
        await client.chat_postEphemeral(
            channel=channel_id,
            user=user_id,
            text="On-call features are currently disabled. Please contact the bot administrator."
        )

@app.view("submit_pagerduty_schedule_modal")
async def submit_pagerduty_schedule_modal(ack, view, client, body):
    await ack()
    user_id = body["user"]["id"]
    if oncall_service:
        await oncall_service.handle_schedule_submission(client, user_id, view)
    else:
        logger.warning(f"On-call service not enabled, skipping schedule submission for user {user_id}.")

@app.options("user_select_action")
async def load_pagerduty_users_options(ack, payload):
    await ack()
    if oncall_service:
        search_query = payload.get("value", "")
        options = await oncall_service.search_pagerduty_users_for_slack_options(search_query)
        return {"options": options}
    else:
        logger.warning("On-call service not enabled, cannot load PagerDuty user options.")
        return {"options": []}

@app.options("schedule_select_action")
async def load_pagerduty_schedules_options(ack, payload):
    await ack()
    if oncall_service:
        search_query = payload.get("value", "")
        options = await oncall_service.search_pagerduty_schedules_for_slack_options(search_query)
        return {"options": options}
    else:
        logger.warning("On-call service not enabled, cannot load PagerDuty schedule options.")
        return {"options": []}

# --- VULNERABILITY FEATURE HANDLERS (Delegating to vulnerability_manager) ---
@app.action("open_vulnerability_menu")
async def handle_open_vulnerability_menu(ack, body, client):
    await ack()
    trigger_id = body["trigger_id"]
    channel_id = body.get('channel', {}).get('id') or body.get('container', {}).get('channel_id')
    logger.info(f"Action 'open_vulnerability_menu' triggered by {body['user']['id']} with trigger_id: {trigger_id}")
    # vulnerability_manager.open_vulnerability_menu is assumed to be defined in your vulnerability_manager.py
    # If not, you might need to implement a modal for this menu within vulnerability_manager.py
    await vulnerability_manager.open_vulnerability_menu(client, trigger_id, channel_id)

@app.action("view_vuln_tickets_report")
async def handle_view_vuln_tickets_report(ack, body, client):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    # Calling the service function, passing client and channel_id
    blocks, fallback_text = await vulnerability_manager.view_vuln_tickets_slack_blocks(user_id, client, channel_id)
    await client.chat_postMessage(channel=channel_id, blocks=blocks, text=fallback_text)
    logger.info(f"View vuln tickets initiated by {user_id}. Output posted to {channel_id}.")

async def run_manual_daily_report(client: AsyncWebClient):
    await vulnerability_manager.send_all_scheduled_vuln_reports(
        client,
        manual_trigger=True
    )

@app.action("send_daily_vuln_report_now")
async def handle_send_daily_vuln_report_now(ack, body, client, respond):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User {user_id} manually triggered 'Send Daily Report Now'.")

    await respond(f"Generating and sending the daily vulnerability report. Please check <#{vulnerability_manager.REPORT_CHANNEL_ID}> for updates.")

    feedback_blocks = await vulnerability_manager.send_all_scheduled_vuln_reports(client, manual_trigger=True)

    if feedback_blocks:
        await client.chat_postEphemeral(
            channel=channel_id,
            user=user_id,
            blocks=feedback_blocks
        )
    logger.info(f"Manual daily report trigger complete for user {user_id}.")

@app.action("add_auto_label")
async def handle_add_auto_label(ack, body, client, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User {user_id} manually triggered 'Add Auto Label'.")

    try:
        feedback_messages = []

        # Part 1: Service-specific auto-labeling (if still desired)
        # This will now use the new httpx-based _ensure_label_exists
        if hasattr(vulnerability_manager, 'SERVICE_MAP'):
            for service_key in vulnerability_manager.SERVICE_MAP.keys():
                logger.info(f"Running service-specific auto-labeling for: {service_key}")
                # run_auto_labeling_for_service still uses _get_issues_for_service (dummy data)
                # If you want this to process real data, replace _get_issues_for_service in vulnerability_manager.py
                service_output_lines = await vulnerability_manager.run_auto_labeling_for_service(service_key)
                feedback_messages.extend(service_output_lines)
        else:
            feedback_messages.append("Error: SERVICE_MAP not found in vulnerability_manager. Cannot perform service-specific auto-labeling.")
            logger.error("SERVICE_MAP not found in vulnerability_manager.")


        # Part 2: Month-year labeling for all issues (uses new httpx-based logic)
        if hasattr(vulnerability_manager, 'label_issues_by_creation_month_year'):
            logger.info("Starting general month-year labeling...")
            month_year_output_lines = await vulnerability_manager.label_issues_by_creation_month_year()
            feedback_messages.extend(month_year_output_lines)
        else:
            feedback_messages.append("Warning: label_issues_by_creation_month_year not found in vulnerability_manager. Skipping month-year labeling.")
            logger.warning("label_issues_by_creation_month_year not found in vulnerability_manager.")


        final_response_text = "\n".join(feedback_messages)
        if not final_response_text:
            final_response_text = "Auto-labeling processes initiated. No specific output received, check logs for details."

        await client.chat_postMessage(channel=channel_id, text=final_response_text)

    except Exception as e:
        logger.error(f"Failed to run auto-labeling from 'Add Auto Label' button: {e}")
        await client.chat_postMessage(channel=channel_id, text=f"Error during auto-labeling: {e}")

@app.action("auto_assign_vuln_issues")
async def handle_auto_assign(ack, body, client, logger):
    await ack()
    channel = body["channel"]["id"]
    user = body["user"]["id"]
    script_path = "./services/auto_assign_issues.py"
    try:
        await client.chat_postMessage(
            channel=channel,
            text=f"🔄 <@{user}> started auto-assigning vulnerability issues using `{script_path}`..."
        )
        process = await asyncio.create_subprocess_exec(
            sys.executable, script_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT
        )
        results_lines = []
        while True:
            line = await process.stdout.readline()
            if not line:
                break
            decoded_line = line.decode().strip()
            # --- START OF FIX ---
            # Only append and send lines that actually have content
            if decoded_line: # Check if the stripped line is not empty
                results_lines.append(decoded_line)
                # If you want to send updates as they come, enable this:
                # await client.chat_postMessage(channel=channel, text=decoded_line)
            # --- END OF FIX ---
        await process.wait()
        # --- START OF FIX ---
        # Send all results in a single message if they're not too long, or send each non-empty line
        if results_lines:
            # Join all lines into a single string for a more compact message
            # If the combined message might be too long for Slack (over 4000 characters),
            # you might need to chunk it or send as a file.
            # For now, let's assume the summary is concise.
            combined_results = "\n".join(results_lines)
            await client.chat_postMessage(channel=channel, text=combined_results)
        else:
            await client.chat_postMessage(channel=channel, text="No significant output from the auto-assign script.")
        # --- END OF FIX ---
        if process.returncode != 0:
            await client.chat_postMessage(
                channel=channel,
                text=f"⚠️ Auto-assign script exited with code {process.returncode}. Check logs for details."
            )
        else:
            await client.chat_postMessage(channel=channel, text="✅ Auto-assign script completed successfully.")
    except FileNotFoundError:
        logger.error(f"Auto-assign script not found at {script_path}", exc_info=True)
        await client.chat_postMessage(
            channel=channel,
            text=f"❌ Error: Auto-assign script not found at `{script_path}`. Please check the path."
        )
    except Exception as e:
        logger.error("Auto-assign failed", exc_info=True)
        await client.chat_postMessage(
            channel=channel,
            text=f"❌ Auto-assign failed: {e}"
        )

# NEW ACTION HANDLER: Trigger monthly issue stats report
@app.action("view_monthly_issue_stats_button")
async def handle_view_monthly_issue_stats_button(ack, body, client):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User {user_id} clicked 'Monthly Issue Stats' button.")
    await client.chat_postMessage(channel=channel_id, text="Fetching monthly issue statistics, please wait...")
    stats_blocks = await vulnerability_manager.get_monthly_issue_stats_slack_blocks()
    if stats_blocks:
        await client.chat_postMessage(channel=channel_id, blocks=stats_blocks, text="Monthly Issue Statistics")
    else:
        await client.chat_postMessage(channel=channel_id, text="Could not retrieve monthly issue statistics.") # Corrected client.chat.postMessage
    logger.info(f"Monthly issue statistics initiated by {user_id}. Output posted to {channel_id}.")

# Initialize APScheduler
scheduler = AsyncIOScheduler(timezone=BOT_TIMEZONE_STR)

async def run_periodic_reports(client: AsyncWebClient):
    logger.info("Running scheduled vulnerability report.")
    await vulnerability_manager.send_all_scheduled_vuln_reports(client, manual_trigger=False)
    logger.info("Scheduled vulnerability report completed.")

async def run_manual_daily_report_via_scheduler(client: AsyncWebClient):
    logger.info("Auto-triggering manual daily vulnerability report (10 AM IST).")
    await vulnerability_manager.send_all_scheduled_vuln_reports(
        client,
        manual_trigger=True
    )
    logger.info("Auto-triggered manual daily report complete (10 AM IST).")

# NEW: Scheduled function for auto-labeling
async def run_auto_labeling_scheduled(client: AsyncWebClient):
    logger.info("Running scheduled auto-labeling (month-year labels).")
    feedback_messages = await vulnerability_manager.label_issues_by_creation_month_year()
    logger.info(f"Scheduled auto-labeling completed with feedback: {feedback_messages}")
    # Optionally post feedback to a specific channel if needed
    # await client.chat_postMessage(channel="YOUR_ADMIN_CHANNEL_ID", text="\n".join(feedback_messages))

# NEW: Scheduled function to fetch and report monthly issue stats
async def fetch_and_report_monthly_issue_stats(client: AsyncWebClient):
    logger.info("Fetching and reporting monthly issue statistics.")
    stats_blocks = await vulnerability_manager.get_monthly_issue_stats_slack_blocks()
    if stats_blocks:
        # You might want a dedicated channel for these periodic reports
        await client.chat_postMessage(
            channel=vulnerability_manager.REPORT_CHANNEL_ID, # Or a dedicated stats channel
            blocks=stats_blocks,
            text="Monthly Vulnerability Issue Statistics"
        )
        logger.info("Monthly issue statistics report sent.")
    else:
        logger.warning("Could not generate monthly issue statistics report.")

# --- Start Bot Function ---
async def start_bot():
    """Main function to initialize services and start the Slack app."""
    logger.info("Bot is starting in Socket Mode...")
    # Environment variable checks
    if not os.environ.get("SLACK_BOT_TOKEN"):
        logger.error("Error: SLACK_BOT_TOKEN environment variable not set. Exiting.")
        sys.exit(1)
    if not os.environ.get("SLACK_APP_TOKEN"):
        logger.error("Error: SLACK_APP_TOKEN environment variable not set (required for Socket Mode). Exiting.")
        sys.exit(1)
    if not os.environ.get("SLACK_SIGNING_SECRET"):
        logger.error("Error: SLACK_SIGNING_SECRET environment variable not set (required for AsyncApp). Exiting.")
        sys.exit(1)
    if "GITHUB_TOKEN" not in os.environ:
        logger.error("Error: GITHUB_TOKEN environment variable is not set. Vulnerability reports and auto-labeling will not work. Exiting.")
        sys.exit(1)
    # Initialize all services
    await initialize_all_services(app.client)
    
    # Schedule existing reports
    scheduler.add_job(run_periodic_reports, CronTrigger(hour=16, minute=5), args=[app.client])
    logger.info(f"Scheduled daily vulnerability report for 7:00 AM {BOT_TIMEZONE_STR} (automated).")
    scheduler.add_job(run_manual_daily_report_via_scheduler, CronTrigger(hour=10, minute=0), args=[app.client])
    logger.info(f"Scheduled daily vulnerability report for 10:00 AM {BOT_TIMEZONE_STR} (auto-triggering 'Send Now' logic).")
    
    # NEW: Schedule auto-labeling to run daily (e.g., at 2 AM)
    scheduler.add_job(run_auto_labeling_scheduled, CronTrigger(hour=2, minute=0), args=[app.client])
    logger.info(f"Scheduled auto-labeling for 2:00 AM {BOT_TIMEZONE_STR} daily.")

    # NEW: Schedule monthly issue statistics report (e.g., 1st day of month at 8 AM)
    scheduler.add_job(fetch_and_report_monthly_issue_stats, CronTrigger(day='1', hour=8, minute=0), args=[app.client])
    logger.info(f"Scheduled monthly issue statistics report for 8:00 AM {BOT_TIMEZONE_STR} on the 1st day of each month.")

    # Start the scheduler
    scheduler.start()
    # Start the Slack Socket Mode handler
    handler = AsyncSocketModeHandler(app, os.environ.get("SLACK_APP_TOKEN"))
    await handler.start_async()

if __name__ == "__main__":
    try:
        # Set a more detailed logging for main.py as well
        logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
        # Set vulnerability_manager logger to DEBUG for more detailed output if needed for debugging
        logging.getLogger('services.vulnerability_manager').setLevel(logging.DEBUG)

        asyncio.run(start_bot())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user (KeyboardInterrupt).")
    except Exception as e:
        logger.error(f"An unexpected error occurred: {e}", exc_info=True)
