# main.py

import re
import asyncio
import json
from datetime import datetime, timedelta
import pytz
from typing import List, Dict, Any, Optional
import os
import logging

from slack_bolt.async_app import AsyncApp
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_sdk.web.async_client import AsyncWebClient
from slack_sdk.errors import SlackApiError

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
import services.oncall as oncall_service
import services.vulnerability as vulnerability_service
import services.auto_label_logic as auto_label_logic_service


# Load environment variables from .env file
load_dotenv()

# --- Configuration & Logging ---
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Ensure BOT_TIMEZONE is always set from environment, defaulting to Asia/Kolkata
# This global variable will be used consistently across main.py
os.environ.setdefault("BOT_TIMEZONE", "Asia/Kolkata")
BOT_TIMEZONE_STR = os.environ.get("BOT_TIMEZONE", "UTC")
NETTOOLS_BOT_CHANNEL_ID = os.environ.get("NETTOOLS_BOT_CHANNEL_ID")

logger.info(f"Using BOT_TIMEZONE: '{BOT_TIMEZONE_STR}'")
logger.info(f"Loaded NETTOOLS_BOT_CHANNEL_ID from .env: '{NETTOOLS_BOT_CHANNEL_ID}'")

# Initialize Slack App
app = AsyncApp(
    token=os.environ.get("SLACK_BOT_TOKEN"),
    signing_secret=os.environ.get("SLACK_SIGNING_SECRET")
)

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
    Initializes all modular services, passing the app.client to those that need it.
    This function should be called once the Slack app client is available.
    """
    initialize_task_service(data_dir=DATA_DIR)
    logger.info("Task service initialized.")

    # Pass BOT_TIMEZONE_STR to reminders initialization
    reminders.initialize_reminder_system(client, BOT_TIMEZONE_STR)
    logger.info("Reminder system initialized.")

    knowledge_base_service.initialize_knowledge_base_system()
    logger.info("Knowledge base service initialized.")

    oncall_service.initialize_oncall_service(BOT_TIMEZONE_STR)
    oncall_service.set_slack_client_for_oncall_service(client)
    logger.info("On-call service initialized.")

    logger.info("Vulnerability service module loaded.") # No explicit initialization needed for vulnerability_service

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
                            { # NEW BUTTON FOR VULNERABILITY FEATURES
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
async def handle_app_mention(body, say, logger):
    text = body["event"]["text"]
    user_id = body["event"]["user"]
    channel_id = body["event"]["channel"]
    logger.info(f"App mention event received from {user_id} in {channel_id}: {text}")
    bot_user_id = body['context']['bot_user_id']
    cleaned_text = text.split(f"<@{bot_user_id}>", 1)[-1].strip()
    await general_message_handler_logic(
        text_raw=cleaned_text,
        user_id=user_id,
        channel_id=channel_id,
        say_function=say,
        is_direct_mention=True,
        client=app.client
    )

@app.event("message")
async def general_message_handler(message, say, logger):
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

    bot_user_id = None
    try:
        auth_test_response = await app.client.auth_test()
        if auth_test_response and auth_test_response.get('ok'):
            bot_user_id = auth_test_response['user_id']
            logger.debug(f"Bot User ID: {bot_user_id}")
    except Exception as e:
        logger.error(f"Error getting bot user ID: {e}", exc_info=True)
        return

    is_direct_mention = bot_user_id and f"<@{bot_user_id}>" in text_raw
    is_dedicated_channel_or_dm = (channel_id == NETTOOLS_BOT_CHANNEL_ID) or (message.get("channel_type") == 'im')

    logger.debug(f"Message received: '{text_raw}' from <@{user_id}> in {channel_id}")
    logger.debug(f"is_direct_mention: {is_direct_mention}")
    logger.debug(f"is_dedicated_channel_or_dm: {is_dedicated_channel_or_dm}")

    if not is_dedicated_channel_or_dm and not is_direct_mention:
        logger.debug(f"Message not for bot (neither dedicated channel/DM nor direct mention). Ignoring.")
        return

    cleaned_text = re.sub(re.escape(f"<@{bot_user_id}>"), "", text_raw).strip() if is_direct_mention else text_raw.strip()

    await general_message_handler_logic(
        text_raw=cleaned_text,
        user_id=user_id,
        channel_id=channel_id,
        say_function=say,
        is_direct_mention=is_direct_mention,
        client=app.client
    )

async def general_message_handler_logic(text_raw: str, user_id: str, channel_id: str, say_function, is_direct_mention: bool = False, client: AsyncWebClient = None):
    cleaned_text_lower = text_raw.lower()
    logger.info(f"Processing command: '{text_raw}' from <@{user_id}> in {channel_id}")
    logger.debug(f"Cleaned Text for processing: '{text_raw}'")

    # --- ON-CALL COMMANDS ---
    oncall_match = re.match(r"^(oncall|who is oncall)\s*(?:(\d+)\s*(?:days?)?)?$", cleaned_text_lower)
    if oncall_match:
        blocks: List[Dict[str, Any]] = []
        fallback_text = "On-call information"
        num_days = None
        if oncall_match.group(2): # Check if a number of days was provided
            try:
                num_days = int(oncall_match.group(2))
            except ValueError:
                num_days = None # Not a valid number

        if num_days is not None:
            logger.info(f"Detected 'oncall {num_days} days' command. Fetching {num_days} days on-call.")
            await say_function(text=f"Fetching on-call data for the next {num_days} days, please wait...") # Immediate feedback
            blocks, fallback_text = await oncall_service.get_oncall_for_days_slack_blocks(user_id, num_days)
        elif cleaned_text_lower == "oncall today":
            logger.info("Detected 'oncall today' command. Fetching today's on-call.")
            await say_function(text="Fetching today's on-call data, please wait...") # Immediate feedback
            blocks, fallback_text = await oncall_service.get_oncall_today_slack_blocks(user_id)
        elif cleaned_text_lower in ["oncall 1 week", "oncall next 7 days"]:
            logger.info("Detected 'oncall 1 week' or 'oncall next 7 days' command. Fetching 7 days on-call.")
            await say_function(text="Fetching next 7 days on-call data, please wait...") # Immediate feedback
            blocks, fallback_text = await oncall_service.get_oncall_1week_slack_blocks(user_id)
        elif cleaned_text_lower in ["oncall 1 month", "oncall next 30 days"]:
            logger.info("Detected 'oncall 1 month' or 'oncall next 30 days' command. Fetching 30 days on-call.")
            await say_function(text="Fetching next 30 days on-call data, please wait...") # Immediate feedback
            blocks, fallback_text = await oncall_service.get_oncall_1month_slack_blocks(user_id)
        else: # Generic "oncall" or "who is oncall", or unrecognized "oncall X"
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
        except Exception as e:
            logger.error(f"Error sending on-call message: {e}", exc_info=True)
            await say_function(channel=channel_id, blocks=[
                {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong fetching on-call information. Error: {e}"}},
                {"type": "divider"}
            ])
        await say_function(text="", blocks=[{"type": "divider"}])
        return

    # --- ON-CALL SCHEDULE MANAGEMENT (TEXT COMMAND) ---
    if cleaned_text_lower == "oncall schedule" or cleaned_text_lower == "add oncall schedule":
        logger.info(f"User {user_id} requested to add on-call schedule via text. Instructing to use button/slash command.")
        await say_function(text="To add an on-call schedule, please use the dedicated `📞 Add On-Call Schedule` button in my App Home, or the `/oncall-schedule` slash command. This feature requires an interactive form.")
        return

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

    # --- VULNERABILITY COMMANDS (NEW) ---
    if cleaned_text_lower == "vulnerability" or cleaned_text_lower == "vuln":
        logger.info(f"User {user_id} requested vulnerability menu via text. Opening modal.")
        if client:
            if is_direct_mention or channel_id == NETTOOLS_BOT_CHANNEL_ID:
                await say_function(
                    channel=channel_id, 
                    text="To access vulnerability tools, please click the '🛡️ Vulnerability Tools' button in my App Home (find me in your Slack Apps) or use the `/vuln-tools` slash command."
                )
            else:
                await say_function(
                    channel=channel_id,
                    text=f"Hey <@{user_id}>, to access vulnerability tools, please go to my App Home or use the `/vuln-tools` slash command. Alternatively, `@mention` me with `vulnerability`."
                )
        await say_function(text="", blocks=[{"type": "divider"}])
        return
    
    # --- AUTO LABEL COMMAND (TEXT) ---
    if cleaned_text_lower == "auto label" or cleaned_text_lower == "auto-label":
        logger.info(f"User {user_id} requested auto-labeling via text. Opening service selection modal.")
        if client:
            if is_direct_mention or channel_id == NETTOOLS_BOT_CHANNEL_ID:
                await say_function(
                    channel=channel_id,
                    text="To auto-label vulnerability tickets, please use the '🏷️ Auto Label Vuln Tickets' button from the '🛡️ Vulnerability Tools' menu in my App Home, or the `/vuln-tools auto-label` slash command. This feature requires an interactive selection."
                )
            else:
                await say_function(
                    channel=channel_id,
                    text=f"Hey <@{user_id}>, to auto-label vulnerability tickets, please use the appropriate button in my App Home or `/vuln-tools auto-label`."
                )
        await say_function(text="", blocks=[{"type": "divider"}])
        return
    
    # --- VIEW VULN TICKETS COMMAND (TEXT) ---
    if cleaned_text_lower == "vuln tickets" or cleaned_text_lower == "vulnerability tickets":
        logger.info(f"User {user_id} requested to view vulnerability tickets via text.")
        # This will now use the new logic, and posts directly to the channel
        await vulnerability_service.view_vuln_tickets_slack_blocks(user_id, client, channel_id) # Pass client and channel_id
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
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*📞 On-Call Information*\n"
                            "Get the current on-call schedule from PagerDuty:\n"
                            "• `oncall today`: See who's primary on-call today.\n"
                            "• `oncall next 7 days`: See the full schedule for the next week.\n"
                            "• `oncall next 30 days`: See the full schedule for the next month.\n"
                            "• `oncall <number> days`: See schedule for a custom number of days.\n"
                            "• `/oncall-schedule`: Add a new on-call override."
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
            blocks.append({ # NEW SECTION FOR VULNERABILITY HELP
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*🛡️ Vulnerability Tools*\n"
                            "• `vulnerability` or `vuln`: Opens a menu for vulnerability features.\n"
                            "• `/vuln-tools` : Slash command for vuln tools.\n"
                            "• `auto label`: (Opens selection modal) Runs the auto-labeling script for vuln tickets.\n"
                            "• `vuln tickets`: View vulnerability tickets report." # Updated description
                }
            })
            blocks.append({
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {
                            "type": "plain_text",
                            "text": "🛡️ Open Vuln Menu",
                            "emoji": True
                        },
                        "action_id": "open_vulnerability_menu",
                        "style": "primary"
                    },
                    {
                        "type": "button",
                        "text": {
                            "type": "plain_text",
                            "text": "🏷️ Auto Label",
                            "emoji": True
                        },
                        "action_id": "open_auto_label_modal",
                        "style": "primary"
                    },
                    {
                        "type": "button",
                        "text": {
                            "type": "plain_text",
                            "text": "🎫 View Vuln Tickets",
                            "emoji": True
                        },
                        "action_id": "view_vuln_tickets_report", # Changed action ID
                        "style": "primary"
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

    # --- KNOWLEDGE BASE QUERY ---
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
    await client.chat_postMessage(channel=channel_id, text="", blocks=[{"type": "divider"}])

@app.action("oncall_1week_button")
@app.action("oncall_1week_button_from_help")
async def handle_oncall_1week_button_click(ack, body, respond, client, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User <@{user_id}> clicked 'Next 7 Days On-Call' button.")
    await respond(text="Fetching on-call data, please wait...")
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
    await client.chat_postMessage(channel=channel_id, text="", blocks=[{"type": "divider"}])

@app.action("oncall_1month_button")
@app.action("oncall_1month_button_from_help")
async def handle_oncall_1month_button_click(ack, body, respond, client, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User <@{user_id}> clicked 'Next 30 Days On-Call' button.")
    await respond(text="Fetching on-call data, please wait...")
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

        # Ensure scheduled_time_timestamp is used correctly for datetime conversion
        scheduled_time_bot_tz = datetime.fromtimestamp(scheduled_time_timestamp, tz=pytz.timezone(BOT_TIMEZONE_STR))

        logger.info(f"Submitting quick reminder from button for <@{user_id}>: '{reminder_message}' at {scheduled_time_bot_tz} in {target_channel_for_reminder}")

        await reminders.set_new_reminder(
            message=reminder_message,
            scheduled_time=scheduled_time_bot_tz,
            target_channel=target_channel_for_reminder,
            user_id=target_user_for_reminder,
            say_function=say # Use the say function provided by Bolt
        )
    except Exception as e:
        logger.error(f"Error processing quick reminder message submission: {e}", exc_info=True)
        await say(channel=current_context_channel_id, text=f"Oops, something went wrong when setting your quick reminder. Error: {e}")
    await say(channel=current_context_channel_id, text="", blocks=[{"type": "divider"}])


# --- Quick Reminder Button Handlers ---
# Updated to use a regex to catch all action_ids starting with "open_quick_reminder_modal_"
@app.action(re.compile(r"^open_quick_reminder_modal_.*"))
async def handle_open_quick_reminder_modal(ack, body, client, logger):
    await ack()
    user_id = body["user"]["id"]
    trigger_id = body["trigger_id"]
    
    # The 'value' from the button action contains the time offset info as a JSON string
    button_value_str = body["actions"][0]["value"]
    button_payload = json.loads(button_value_str)

    time_offset_value = button_payload["time_offset_value"]
    time_offset_unit = button_payload["time_offset_unit"]

    # Generate a descriptive placeholder for the modal based on the selected time
    # This handles singular/plural for the unit in the placeholder text
    unit_display = time_offset_unit.rstrip('s') # Remove 's' for singular base
    if time_offset_value > 1:
        unit_display += 's' # Add 's' back if value is plural
    placeholder_text = f"e.g., Remind me to do something in {time_offset_value} {unit_display}"

    # Create a private_metadata field to pass the time offset to the view submission handler
    private_metadata = json.dumps({
        "time_offset_value": time_offset_value,
        "time_offset_unit": time_offset_unit
    })

    try:
        await client.views_open(
            trigger_id=trigger_id,
            view={
                "type": "modal",
                "callback_id": "submit_quick_reminder_modal_with_message", # Unique callback_id
                "title": {"type": "plain_text", "text": "Set Quick Reminder"},
                "private_metadata": private_metadata, # Pass the time offset data here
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


@app.view("submit_quick_reminder_modal_with_message") # Handle submission from the new modal
async def submit_quick_reminder_modal_with_message(ack, view, client, body, say, logger):
    await ack()
    user_id = body["user"]["id"]
    
    # Retrieve the private_metadata which contains the time offset info
    private_metadata = json.loads(view["private_metadata"])
    time_offset_value = private_metadata["time_offset_value"]
    time_offset_unit = private_metadata["time_offset_unit"]

    reminder_message = view["state"]["values"]["reminder_message_block"]["reminder_message_input"]["value"]

    if not reminder_message or not reminder_message.strip():
        await client.chat_postEphemeral(
            channel=user_id, # Send to user's DM for modal submission errors
            user=user_id,
            text="❌ Reminder message cannot be empty. Please provide a message for your reminder."
        )
        return

    try:
        # Calculate the scheduled time relative to now in the bot's timezone
        now_in_bot_tz = datetime.now(pytz.timezone(BOT_TIMEZONE_STR))
        
        scheduled_time = now_in_bot_tz + timedelta(**{time_offset_unit: time_offset_value})

        # Call the set_new_reminder function from reminders service
        success = await reminders.set_new_reminder(
            message=reminder_message,
            scheduled_time=scheduled_time,
            target_channel=user_id, # Quick reminders go to user's DM
            user_id=user_id,
            say_function=say # Use the say function provided by Bolt
        )

        if success:
            logger.info(f"Quick reminder set successfully by {user_id} for {time_offset_value} {time_offset_unit}.")
        else:
            logger.warning(f"Failed to set quick reminder by {user_id} for {time_offset_value} {time_offset_unit}. (Likely time in past)")

    except Exception as e:
        logger.error(f"Error submitting quick reminder modal: {e}", exc_info=True)
        await client.chat_postEphemeral(
            channel=user_id, # Send to user's DM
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

# --- ADD TASK MODAL & HANDLER ---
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

# --- VIEW ALL TASKS HANDLER ---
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

# --- MARK COMPLETE MODAL & HANDLER ---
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

# --- DELETE TASK MODAL & HANDLER ---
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

# --- Reminder Handlers ---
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

# --- Knowledge Base Handlers ---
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

# --- NEW ON-CALL SCHEDULE MANAGEMENT HANDLERS ---
@app.command("/oncall-schedule")
async def handle_oncall_schedule_slash_command(ack, body, client):
    await ack()
    trigger_id = body.get("trigger_id")
    user_id = body.get("user_id")
    channel_id = body.get("channel_id")
    await oncall_service.open_add_schedule_modal(client, trigger_id, channel_id, user_id)

@app.action("open_add_oncall_schedule_modal")
async def handle_open_add_oncall_schedule_modal(ack, body, client):
    await ack()
    trigger_id = body.get("trigger_id")
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    await oncall_service.open_add_schedule_modal(client, trigger_id, channel_id, user_id)

@app.view("submit_pagerduty_schedule_modal")
async def submit_pagerduty_schedule_modal(ack, view, client, body):
    await ack()
    user_id = body["user"]["id"]
    await oncall_service.handle_schedule_submission(client, user_id, view)

# Options Load Handler for PagerDuty user search (external_select)
@app.options("user_select_action")
async def load_pagerduty_users_options(ack, payload):
    await ack()
    search_query = payload.get("value", "")
    options = await oncall_service.search_pagerduty_users_for_slack_options(search_query)
    return {"options": options}

# Options Load Handler for PagerDuty schedule search (external_select)
@app.options("schedule_select_action")
async def load_pagerduty_schedules_options(ack, payload):
    await ack()
    search_query = payload.get("value", "")
    options = await oncall_service.search_pagerduty_schedules_for_slack_options(search_query)
    return {"options": options}

# --- NEW VULNERABILITY FEATURE HANDLERS ---
@app.command("/vuln-tools")
async def handle_vuln_tools_slash_command(ack, body, client):
    await ack()
    trigger_id = body.get("trigger_id")
    channel_id = body.get("channel_id")
    await vulnerability_service.open_vulnerability_menu(client, trigger_id, channel_id)

@app.action("open_vulnerability_menu")
async def handle_open_vulnerability_menu(ack, body, client):
    await ack()
    trigger_id = body["trigger_id"]
    channel_id = body["channel"]["id"]
    await vulnerability_service.open_vulnerability_menu(client, trigger_id, channel_id)

@app.action("open_auto_label_modal")
async def handle_open_auto_label_modal(ack, body, client):
    await ack()
    trigger_id = body["trigger_id"]
    channel_id = body["channel"]["id"]
    await vulnerability_service.open_auto_label_modal(client, trigger_id, channel_id)

@app.view("submit_auto_label_selection")
async def submit_auto_label_selection(ack, view, client, body):
    await ack()
    user_id = body["user"]["id"]
    private_metadata = json.loads(view.get("private_metadata", "{}"))
    original_channel_id = private_metadata.get("channel_id", user_id)

    await vulnerability_service.handle_auto_label_submission(client, user_id, view, original_channel_id)


@app.action("view_vuln_tickets_report") # Changed action ID here
async def handle_view_vuln_tickets_report(ack, body, client): # Changed function name
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"] # Get channel ID from the action body
    # Calling the service function, passing client and channel_id
    blocks, fallback_text = await vulnerability_service.view_vuln_tickets_slack_blocks(user_id, client, channel_id)
    # The vulnerability service function already posts the message, so we don't need `say` here.
    # But it returns the blocks for consistency if needed elsewhere.
    await client.chat_postMessage(channel=channel_id, blocks=blocks, text=fallback_text) # Post the report
    logger.info(f"View vuln tickets initiated by {user_id}. Output posted to {channel_id}.")


# --- Start Bot Function ---
async def start_bot():
    """Main function to initialize services and start the Slack app."""
    logger.info("Bot is starting in Socket Mode...")
    if not os.environ.get("SLACK_BOT_TOKEN"):
        logger.error("Error: SLACK_BOT_TOKEN environment variable not set.")
        import sys; sys.exit(1)
    if not os.environ.get("SLACK_APP_TOKEN"):
        logger.error("Error: SLACK_APP_TOKEN environment variable not set (required for Socket Mode).")
        import sys; sys.exit(1)
    if not os.environ.get("SLACK_SIGNING_SECRET"):
        logger.error("Error: SLACK_SIGNING_SECRET environment variable not set (required for AsyncApp).")
        import sys; sys.exit(1)

    # Initialize all services *before* starting the SocketModeHandler
    await initialize_all_services(app.client)

    handler = AsyncSocketModeHandler(app, os.environ.get("SLACK_APP_TOKEN"))
    await handler.start_async()

if __name__ == "__main__":
    try:
        asyncio.run(start_bot())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user (KeyboardInterrupt).")
    except Exception as e:
        logger.error(f"An unexpected error occurred: {e}", exc_info=True)