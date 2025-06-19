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
import services.oncall as oncall_service # Make sure oncall.py is renamed to oncall_service.py

# Load environment variables from .env file
load_dotenv()

# --- Configuration & Logging ---
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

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
    reminders.initialize_reminder_system(client)
    logger.info("Reminder system initialized.")
    knowledge_base_service.initialize_knowledge_base_system()
    logger.info("Knowledge base service initialized.")
    # Correctly initialize oncall_service with the timezone string
    oncall_service.initialize_oncall_service(BOT_TIMEZONE_STR)
    oncall_service.set_slack_client_for_oncall_service(client) # Set the Slack client for oncall service
    logger.info("On-call service initialized.")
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
    oncall_match = re.match(r"^(oncall|who is oncall)\s*(\d+)?\s*(days?)?$", cleaned_text_lower)
    if oncall_match:
        blocks = []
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
                        }
                    ]
                }
            ]
            fallback_text = "On-call options"

        try:
            # Only send a message if blocks are generated.
            if blocks:
                await say_function(blocks=blocks, text=fallback_text)
        except Exception as e:
            logger.error(f"Error sending on-call message: {e}", exc_info=True)
            await say_function(channel=channel_id, blocks=[
                {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong fetching on-call information. Error: {e}"}},
                {"type": "divider"}
            ])
        await say_function(text="", blocks=[{"type": "divider"}]) # Horizontal line for separation
        return


    # --- TASK LIST COMMANDS ---
    if re.match(r"^(todo|to-do|tasks|task)$", cleaned_text_lower):
        logger.info(f"Received 'todo' command from user {user_id}. Presenting To-Do menu in DM.")
        if client:
            await present_todo_menu(client, user_id)
        else:
            await say_function(channel=channel_id, text="Error: Could not access client for DM. Please try `help`.")
        await say_function(text="", blocks=[{"type": "divider"}]) # Horizontal line for separation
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
        await say_function(text="", blocks=[{"type": "divider"}]) # Horizontal line for separation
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
                        "action_id": "open_todo_menu" # This button will now open the To-Do menu in a DM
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
                            "• `oncall next 30 days`: See the full schedule for the next month." # Added 30 days help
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
                        "style": "primary" # Added style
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
                        "style": "primary" # Added style
                    },
                    { # New button for 30-day on-call in help menu
                        "type": "button",
                        "action_id": "oncall_1month_button_from_help",
                        "text": {
                            "type": "plain_text",
                            "text": "Next 30 Days On-Call",
                            "emoji": True
                        },
                        "value": "1_month_oncall",
                        "style": "primary" # Added style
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
        await say_function(text="", blocks=[{"type": "divider"}]) # Horizontal line for separation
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
        await say_function(text="", blocks=[{"type": "divider"}]) # Horizontal line for separation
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
        await say_function(text="", blocks=[{"type": "divider"}]) # Horizontal line for separation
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
        await say_function(text="", blocks=[{"type": "divider"}]) # Horizontal line for separation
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
    
    await respond(text="Fetching on-call data, please wait...") # Immediate feedback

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
    await client.chat_postMessage(channel=channel_id, text="", blocks=[{"type": "divider"}]) # Horizontal line for separation

@app.action("oncall_1week_button")
@app.action("oncall_1week_button_from_help")
async def handle_oncall_1week_button_click(ack, body, respond, client, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User <@{user_id}> clicked 'Next 7 Days On-Call' button.")

    await respond(text="Fetching on-call data, please wait...") # Immediate feedback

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
    await client.chat_postMessage(channel=channel_id, text="", blocks=[{"type": "divider"}]) # Horizontal line for separation

@app.action("oncall_1month_button") # New action handler for 1-month on-call
@app.action("oncall_1month_button_from_help")
async def handle_oncall_1month_button_click(ack, body, respond, client, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User <@{user_id}> clicked 'Next 30 Days On-Call' button.")

    await respond(text="Fetching on-call data, please wait...") # Immediate feedback

    try:
        # Call the new function in oncall_service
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
    await client.chat_postMessage(channel=channel_id, text="", blocks=[{"type": "divider"}]) # Horizontal line for separation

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
        await say(channel=channel_id, text="", blocks=[{"type": "divider"}]) # Horizontal line for separation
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
    await say(channel=channel_id, text="", blocks=[{"type": "divider"}]) # Horizontal line for separation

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
    await say(channel=channel_id, text="", blocks=[{"type": "divider"}]) # Horizontal line for separation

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
    await say(channel=channel_id, text="", blocks=[{"type": "divider"}]) # Horizontal line for separation

@app.action(re.compile(r"^quick_reminder_(\d+)_(\w+)$"))
async def handle_quick_reminder_button_click(ack, body, say, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    action_id = body["actions"][0]["action_id"]
    logger.info(f"User <@{user_id}> clicked quick reminder button: {action_id}")
    time_value = 0
    time_unit_str = ""
    match = re.match(r"^quick_reminder_(\d+)_(\w+)$", action_id)
    if match:
        time_value = int(match.group(1))
        unit_raw = match.group(2)
        if unit_raw in ["sec", "secs"]:
            time_unit_str = "seconds"
        elif unit_raw in ["min", "mins"]:
            time_unit_str = "minutes"
        elif unit_raw in ["hour", "hours"]:
            time_unit_str = "hours"
        elif unit_raw in ["day", "days"]:
            time_unit_str = "days"
        else:
            logger.error(f"Unrecognized unit_raw '{unit_raw}' from action_id: {action_id}")
            await say(channel=channel_id, text=f"Sorry, I couldn't understand the time unit for '{unit_raw}'. Please try again.")
            await say(channel=channel_id, text="", blocks=[{"type": "divider"}]) # Horizontal line for separation
            return
    else:
        logger.error(f"Action ID '{action_id}' did not match expected quick_reminder_NUM_UNIT pattern.")
        await say(channel=channel_id, text=f"Sorry, there was an unexpected issue with that quick reminder button. Please try again.")
        await say(channel=channel_id, text="", blocks=[{"type": "divider"}]) # Horizontal line for separation
        return

    delta = None
    if time_unit_str == "seconds":
        delta = timedelta(seconds=time_value)
    elif time_unit_str == "minutes":
        delta = timedelta(minutes=time_value)
    elif time_unit_str == "hours":
        delta = timedelta(hours=time_value)
    elif time_unit_str == "days":
        delta = timedelta(days=time_value)
    if delta is None:
        logger.error(f"Final delta calculation failed: delta is None for time_unit_str='{time_unit_str}', time_value='{time_value}' (from action_id: {action_id})")
        await say(channel=channel_id, text=f"Oops, something went wrong trying to open the reminder prompt. Error: {e}")
        await say(channel=channel_id, text="", blocks=[{"type": "divider"}]) # Horizontal line for separation
        return

    current_time_in_bot_tz = datetime.now(pytz.timezone(BOT_TIMEZONE_STR))
    scheduled_time = current_time_in_bot_tz + delta

    payload_for_submit = {
        "time": scheduled_time.timestamp(),
        "channel": user_id,
        "user": user_id
    }
    encoded_payload = json.dumps(payload_for_submit)

    try:
        await app.client.chat_postEphemeral(
            channel=channel_id,
            user=user_id,
            text=f"What should I remind you about in {time_value} {time_unit_str.replace('s', '')}{'s' if time_value > 1 else ''}?",
            blocks=[
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"What should I remind you about in *{time_value} {time_unit_str.replace('s', '')}{'s' if time_value > 1 else ''}*"
                    }
                },
                {
                    "type": "input",
                    "block_id": "reminder_text_input_block",
                    "element": {
                        "type": "plain_text_input",
                        "action_id": "reminder_text_input_action",
                        "placeholder": {"type": "plain_text", "text": "e.g., call client X, review PR, take a break"}
                    },
                    "label": {"type": "plain_text", "text": "Reminder Message:"}
                },
                {
                    "type": "actions",
                    "elements": [
                        {
                            "type": "button",
                            "text": {"type": "plain_text", "text": "Set Reminder", "emoji": True},
                            "style": "primary",
                            "action_id": "submit_quick_reminder_message",
                            "value": encoded_payload
                        }
                    ]
                }
            ]
        )
        logger.info(f"Ephemeral prompt sent to {user_id} for quick reminder message input.")
    except Exception as e:
        logger.error(f"Error sending ephemeral prompt for quick reminder: {e}", exc_info=True)
        await say(channel=channel_id, text=f"Oops, something went wrong trying to open the reminder prompt. Error: {e}")
    await say(channel=channel_id, text="", blocks=[{"type": "divider"}]) # Horizontal line for separation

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
    await say(channel=current_context_channel_id, text="", blocks=[{"type": "divider"}]) # Horizontal line for separation

# --- To-Do List Handlers ---
async def present_todo_menu(client: AsyncWebClient, user_id: str, trigger_id: str = None):
    # If a trigger_id is provided, try to open as a modal (for slash commands)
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
            # Fallback to DM if modal fails (e.g., trigger_id expired)
            await post_to_user_dm(client, user_id, TODO_MENU_BLOCKS, "Your To-Do List Menu")
    else:
        # If no trigger_id, always post to DM (for message events and button clicks)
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
    # Only delete the message if it's NOT a DM to avoid unintended deletions in public channels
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
    # Force the display of the To-Do menu in a DM, similar to typing "todo"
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
        # Prepend the error message to the TODO_MENU_BLOCKS
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": "❌ Task description cannot be empty. Please try again."}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="Task description empty"
        )
        return

    # Split the input by newlines and process each line as a separate task
    tasks_to_add = [line.strip() for line in raw_task_description.splitlines() if line.strip()]
    added_count = 0
    for description in tasks_to_add:
        if description: # Ensure that empty lines resulting from splitlines are not added as tasks
            add_task(user_id, description)
            logger.info(f"Task added for user {user_id}: '{description}'")
            added_count += 1

    if added_count > 0:
        confirmation_text = f"✅ Added {added_count} new task(s)."
        # Prepend the confirmation message to the TODO_MENU_BLOCKS
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": confirmation_text}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text=confirmation_text
        )
    else:
        # Prepend the info message to the TODO_MENU_BLOCKS
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": "No valid tasks were provided."}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="No valid tasks provided"
        )
    # No longer calling view_all_tasks_in_dm here, as the menu with confirmation is enough.
    # If the user wants to view all tasks, they can click the button.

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
            for i, task in enumerate(open_tasks):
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
            for i, task in enumerate(completed_tasks):
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"• ~{task['description']}~"
                    }
                })

    blocks.append({"type": "divider"}) # Add a divider before the menu
    blocks.extend(TODO_MENU_BLOCKS) # Always append the full To-Do menu blocks
    await post_to_user_dm(client, user_id, blocks, "Your To-Do List")

# --- MARK COMPLETE MODAL & HANDLER ---
@app.action("open_mark_complete_modal")
async def open_mark_complete_modal(ack, body, client):
    await ack()
    user_id = body["user"]["id"]
    open_tasks = get_tasks(user_id, completed=False)
    if not open_tasks:
        # Prepend the info message to the TODO_MENU_BLOCKS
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
        # Prepend the confirmation message to the TODO_MENU_BLOCKS
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": f"✅ Task marked complete: *'{selected_task_desc}'*"}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="Task marked complete"
        )
    else:
        # Prepend the error message to the TODO_MENU_BLOCKS
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": "❌ Failed to mark task complete (already complete or not found)."}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="Failed to mark task complete"
        )
    # No longer calling view_all_tasks_in_dm here, as the menu with confirmation is enough.

# --- DELETE TASK MODAL & HANDLER ---
@app.action("open_delete_task_modal")
async def open_delete_task_modal(ack, body, client):
    await ack()
    user_id = body["user"]["id"]
    all_tasks = get_tasks(user_id, completed=None)
    if not all_tasks:
        # Prepend the info message to the TODO_MENU_BLOCKS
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
        # Prepend the confirmation message to the TODO_MENU_BLOCKS
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": f"🗑️ Task deleted: *'{selected_task_desc}'*"}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="Task deleted successfully"
        )
    else:
        # Prepend the error message to the TODO_MENU_BLOCKS
        response_blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": "❌ Failed to delete task (not found)."}}]
        response_blocks.extend(TODO_MENU_BLOCKS)
        await post_to_user_dm(client, user_id,
            blocks=response_blocks,
            text="Failed to delete task"
        )
    # No longer calling view_all_tasks_in_dm here, as the menu with confirmation is enough.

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

# --- Start Bot Function ---
async def start_bot():
    """Main function to initialize services and start the Slack app."""
    logger.info("Bot is starting in Socket Mode...")

    # Ensure environment variables are set
    if not os.environ.get("SLACK_BOT_TOKEN"):
        logger.error("Error: SLACK_BOT_TOKEN environment variable not set.")
        import sys; sys.exit(1)
    if not os.environ.get("SLACK_APP_TOKEN"):
        logger.error("Error: SLACK_APP_TOKEN environment variable not set (required for Socket Mode).")
        import sys; sys.exit(1)
    if not os.environ.get("SLACK_SIGNING_SECRET"):
        logger.error("Error: SLACK_SIGNING_SECRET environment variable not set (required for AsyncApp).")
        import sys; sys.exit(1)

    # Initialize all services
    await initialize_all_services(app.client)

    # Start Socket Mode handler
    handler = AsyncSocketModeHandler(app, os.environ.get("SLACK_APP_TOKEN"))
    await handler.start_async()

if __name__ == "__main__":
    try:
        asyncio.run(start_bot())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user (KeyboardInterrupt).")
    except Exception as e:
        logger.error(f"An unexpected error occurred: {e}", exc_info=True)
