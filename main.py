import os
import re
import logging
import asyncio
import json
from datetime import datetime, timedelta
import pytz
from typing import List, Dict, Any, Optional

# Ensure BOT_TIMEZONE is set before importing things that might use it implicitly,
# or ensure it's explicitly used with pytz.
# This line is good for development default, but load_dotenv will override if present.
os.environ["BOT_TIMEZONE"] = "Asia/Kolkata"

from dotenv import load_dotenv

from slack_bolt.async_app import AsyncApp
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_sdk.errors import SlackApiError
from slack_sdk.web.async_client import AsyncWebClient

# Import our modular services
from services.tasks import reminders
from services import knowledge_base as knowledge_base_service
from services import oncall as oncall_service
import services.task_list as task_list_service # NEW: Import task_list service

# Configure logging for the application
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Load environment variables from .env file
load_dotenv()

# --- Environment Variables ---
SLACK_BOT_TOKEN = os.environ.get("SLACK_BOT_TOKEN")
SLACK_APP_TOKEN = os.environ.get("SLACK_APP_TOKEN")
SLACK_SIGNING_SECRET = os.environ.get("SLACK_SIGNING_SECRET")
NETTOOLS_BOT_CHANNEL_ID = os.environ.get("NETTOOLS_BOT_CHANNEL_ID")
BOT_TIMEZONE_STR = os.environ.get("BOT_TIMEZONE", "UTC")

logger.info(f"Loaded NETTOOLS_BOT_CHANNEL_ID from .env: '{NETTOOLS_BOT_CHANNEL_ID}'")
logger.info(f"Using BOT_TIMEZONE: '{BOT_TIMEZONE_STR}'")

# Initializes your app with your bot token and socket mode handler
app = AsyncApp(
    token=SLACK_BOT_TOKEN,
    signing_secret=SLACK_SIGNING_SECRET
)

# --- GLOBAL ADMIN MESSAGE BLOCK (Moved to global scope) ---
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
@app.middleware
async def initialize_all_services_middleware(body, logger, next):
    """
    Middleware to ensure all modular services are initialized for each request.
    This pattern ensures the `app.client` is available when services need it.
    """
    try:
        # Ensure reminders module receives the client for API calls (e.g., users.info)
        reminders.initialize_reminder_system(app.client)
        knowledge_base_service.initialize_knowledge_base_system()

        # Pass BOT_TIMEZONE_STR to the oncall service initialization
        if oncall_service.initialize_oncall_service(BOT_TIMEZONE_STR):
            logger.debug("PagerDuty On-Call service initialized successfully.")
        else:
            logger.critical("Failed to initialize PagerDuty On-Call service. Bot may not function correctly without it.")

        # NEW: Initialize Task List Service
        task_list_service.initialize_task_service()
        logger.debug("Task List service initialized successfully.")

        logger.debug("All modular services initialized via middleware.")
    except Exception as e:
        logger.error(f"Error during service initialization in middleware: {e}", exc_info=True)
        # Depending on severity, you might want to stop processing or respond with an error

    await next()

# --- Middleware for Logging ---
@app.middleware
async def log_middleware_events(body, logger, next):
    """
    Logs the incoming event body from Slack.
    """
    logger.debug("--- Incoming Event Body (from middleware) ---")
    logger.debug(json.dumps(body, indent=2))
    logger.debug("---------------------------------------------")
    await next()

# --- Utility Function for DMing User ---
async def post_to_user_dm(client: AsyncWebClient, user_id: str, blocks: List[Dict], text: str):
    """Posts a message to the user's direct message channel."""
    try:
        # Open a DM conversation if one doesn't exist
        im_response = await client.conversations_open(users=[user_id])
        if im_response["ok"]:
            dm_channel_id = im_response["channel"]["id"]
            await client.chat_postMessage(
                channel=dm_channel_id,
                blocks=blocks,
                text=text,
                unfurl_links=False,
                unfurl_media=False
            )
            logger.info(f"Posted DM to user {user_id} in channel {dm_channel_id}")
        else:
            logger.error(f"Failed to open DM with user {user_id}: {im_response.get('error')}")
    except Exception as e:
        logger.error(f"Error posting DM to user {user_id}: {e}", exc_info=True)


# --- Slack Event Handlers ---

@app.event("app_mention")
async def handle_app_mention(body, say, logger):
    """
    Handles mentions of the bot in a channel.
    This event is triggered specifically when the bot is @mentioned.
    It can delegate to the general_message_handler for consistency.
    """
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
        client=app.client # Pass client for DM functionality
    )


@app.event("message")
async def general_message_handler(message, say, logger):
    """
    Handles all incoming Slack messages, filtering for bot mentions
    or messages in the dedicated bot channel, and dispatches commands
    to appropriate service modules.
    """
    user_id = message.get("user")
    channel_id = message.get("channel")
    text_raw = message.get("text")

    # Filter out bot's own messages or messages with specific subtypes (like message_changed)
    if message.get("subtype") == "bot_message" or "bot_id" in message or user_id is None:
        logger.debug(f"Ignoring message from bot or without user: {message.get('subtype') or message.get('bot_id')}")
        return

    # Ignoring specific subtypes that are not direct user messages (e.g., edits, joins)
    if message.get("subtype") and message["subtype"] != "message_changed":
        logger.debug(f"Ignoring message with subtype: {message.get('subtype')} - {text_raw}")
        return

    if text_raw is None: # Handle cases where message has no text (e.g., file upload without comment)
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
    # Check if it's a direct message (im) or in the dedicated channel
    is_dedicated_channel_or_dm = (channel_id == NETTOOLS_BOT_CHANNEL_ID) or (message.get("channel_type") == 'im')

    logger.debug(f"Message received: '{text_raw}' from <@{user_id}> in {channel_id}")
    logger.debug(f"is_direct_mention: {is_direct_mention}")
    logger.debug(f"is_dedicated_channel_or_dm: {is_dedicated_channel_or_dm}")

    # Only process if bot is directly mentioned, or if it's in the dedicated channel/DM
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
        client=app.client # Pass client for DM functionality
    )

async def general_message_handler_logic(text_raw: str, user_id: str, channel_id: str, say_function, is_direct_mention: bool = False, client: AsyncWebClient = None):
    """
    Contains the core logic for processing message commands,
    shared by `app_mention` and `message` event handlers.
    """
    cleaned_text_lower = text_raw.lower()

    logger.info(f"Processing command: '{text_raw}' from <@{user_id}> in {channel_id}")
    logger.debug(f"Cleaned Text for processing: '{text_raw}'")

    # --- ON-CALL COMMANDS ---
    # This now uses the button-based selection for clarity.
    if re.match(r"^(oncall|who is oncall|oncall today|oncall 1 week|oncall next 7 days)$", cleaned_text_lower):
        logger.info("Detected 'oncall' command. Presenting on-call options.")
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
                        "value": "today_oncall", # Value passed to the action handler
                        "action_id": "oncall_today_button" # Unique ID for this button action
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Next 7 Days", "emoji": True},
                        "value": "1_week_oncall", # Value passed to the action handler
                        "action_id": "oncall_1week_button" # Unique ID for this button action
                    }
                ]
            }
        ]
        try:
            await say_function(blocks=blocks, text="On-call options")
        except Exception as e:
            logger.error(f"Error sending on-call options message: {e}", exc_info=True)
            await say_function(channel=channel_id, blocks=[
                {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong presenting on-call options. Error: {e}"}},
                {"type": "divider"}
            ])
        return

    # --- NEW: TASK LIST COMMANDS ---
    if re.match(r"^(todo|to-do|tasks|task)$", cleaned_text_lower):
        logger.info(f"Received 'todo' command from user {user_id}. Presenting To-Do menu in DM.")
        if client: # Ensure client is available for DM
            await present_todo_menu(client, user_id)
        else:
            await say_function(channel=channel_id, text="Error: Could not access client for DM. Please try `help`.")
        return

    # --- REMINDER COMMANDS ---
    if cleaned_text_lower.startswith("remind") or cleaned_text_lower.startswith("reminder") or cleaned_text_lower.startswith("reminders"):
        logger.info("Detected 'remind' command. Dispatching to reminder handler.")
        try:
            await reminders.handle_reminder_command(
                text_after_mention=text_raw, # Pass the raw text as `handle_reminder_command` now expects it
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

            # --- Tasks Section (Reminders + To-Do) ---
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*🚀 Tasks:*\n"
                            "• `remind me to <message> at <time>`: Set a personal reminder.\n"
                            "• `remind #<channel> to <message> at <time>`: Set a channel reminder.\n"
                            "• `remind help`: Get more details on reminder commands.\n"
                            "• `todo` or `tasks`: Manage your personal To-Do list." # NEW: To-Do help
                }
            })
            # Add buttons for general reminder help AND To-Do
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
                            "text": "Manage To-Do List 📋", # NEW: To-Do Button
                            "emoji": True
                        },
                        "style": "primary",
                        "action_id": "open_todo_menu"
                    }
                ]
            })
            blocks.append({"type": "divider"})

            # --- Knowledge Base Services Section ---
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

            # --- On-Call Information Section ---
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*📞 On-Call Information*\n"
                            "Get the current on-call schedule from PagerDuty:\n"
                            "• `oncall today`: See who's primary on-call today.\n"
                            "• `oncall next 7 days`: See the full schedule for the next week."
                }
            })
            # Buttons for immediate on-call actions within the help message
            blocks.append({
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "action_id": "oncall_today_button_from_help", # New action_id to distinguish
                        "text": {
                            "type": "plain_text",
                            "text": "Today's On-Call",
                            "emoji": True
                        },
                        "value": "today_oncall"
                    },
                    {
                        "type": "button",
                        "action_id": "oncall_1week_button_from_help", # New action_id to distinguish
                        "text": {
                            "type": "plain_text",
                            "text": "Next 7 Days On-Call",
                            "emoji": True
                        },
                        "value": "1_week_oncall"
                    }
                ]
            })
            blocks.append({"type": "divider"})

            # --- Admin message block (Optional, can be conditionally shown) ---
            blocks.append(admin_reload_message_block)
            blocks.append({"type": "divider"})

            # --- Closing message ---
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

# --- Action Handlers (for interactive components like buttons) ---

# On-call button click handlers
@app.action("oncall_today_button")
@app.action("oncall_today_button_from_help") # Handler for the button from the help message
async def handle_oncall_today_button_click(ack, body, respond, client, logger):
    await ack() # <--- THIS IS THE CRUCIAL LINE FOR ALL BOLT LISTENERS

    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]

    logger.info(f"User <@{user_id}> clicked 'Today's On-Call' button.")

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

@app.action("oncall_1week_button")
@app.action("oncall_1week_button_from_help") # Handler for the button from the help message
async def handle_oncall_1week_button_click(ack, body, respond, client, logger):
    await ack() # <--- THIS IS THE CRUCIAL LINE FOR ALL BOLT LISTENERS

    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]

    logger.info(f"User <@{user_id}> clicked 'Next 7 Days On-Call' button.")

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

@app.action(re.compile(r"^([a-zA-Z0-9_-]+)_topic_query_button_.*"))
async def handle_kb_button_click(ack, body, say, logger):
    """
    Handles clicks on dynamic knowledge base topic buttons by delegating to the KB service.
    (These are buttons within a *specific* service's help or query response)
    """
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

@app.action(re.compile(r"^service_help_button_.*"))
async def handle_service_help_button_click(ack, body, say, logger):
    """
    Handles clicks on the new top-level service help buttons.
    (These are buttons from the general `help` command that lead to a specific service's help)
    """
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

@app.action("general_remind_help_button")
async def handle_general_remind_help_button_click(ack, body, say, logger):
    """
    Handles the click on the 'Reminders' button from the general help menu.
    """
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

# --- DEDICATED HANDLER FOR QUICK REMINDER BUTTONS (e.g., 5 sec, 5 min, 1 hour) ---
# This handler is specific to the quick reminder buttons. It opens an ephemeral message for text input.
@app.action(re.compile(r"^quick_reminder_(\d+)_(\w+)$"))
async def handle_quick_reminder_button_click(ack, body, say, logger):
    await ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"] # Original channel for ephemeral response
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
        elif unit_raw == "9am":
            time_unit_str = "tomorrow_9am"
            time_value = 0
        else:
            logger.error(f"Unrecognized unit_raw '{unit_raw}' from action_id: {action_id}")
            await say(channel=channel_id, text=f"Sorry, I couldn't understand the time unit for '{unit_raw}'. Please try again.")
            return
    else:
        logger.error(f"Action ID '{action_id}' did not match expected quick_reminder_NUM_UNIT pattern.")
        await say(channel=channel_id, text=f"Sorry, there was an unexpected issue with that quick reminder button.")
        return

    # Prepare context data to be passed to the modal submission
    # We'll encode it as a JSON string to fit into a plain_text_input element
    context_data = {
        "time_value": time_value,
        "time_unit_str": time_unit_str,
        "target_channel_id": channel_id # Store the original channel where the button was clicked
    }
    context_data_json = json.dumps(context_data) # Convert dict to JSON string

    modal_view = {
        "type": "modal",
        "callback_id": "submit_quick_reminder_modal",
        "title": {"type": "plain_text", "text": "Set Quick Reminder"},
        "submit": {"type": "plain_text", "text": "Set Reminder"},
        "blocks": [
            {
                "type": "input",
                "block_id": "reminder_text_block",
                "label": {"type": "plain_text", "text": "What should I remind you about?"},
                "element": {
                    "type": "plain_text_input",
                    "action_id": "reminder_text_input",
                    "multiline": True,
                    "placeholder": {"type": "plain_text", "text": "e.g., Call team for project update"}
                }
            },
            {
                # THIS IS THE CHANGE: Use a hidden input block instead of a context block
                "type": "input",
                "block_id": "hidden_context_input_block", # New block ID
                "element": {
                    "type": "plain_text_input",
                    "action_id": "context_data_input", # New action ID
                    "initial_value": context_data_json, # Pass the JSON string here
                    "placeholder": {"type": "plain_text", "text": "Hidden context"},
                    "dispatch_action_config": {
                        "trigger_actions_on": [] # Do not dispatch on input change
                    }
                },
                "label": {"type": "plain_text", "text": " "}, # Label can be empty or a single space to make it visually hidden
                "hint": {"type": "plain_text", "text": " "}, # Hint can also be empty
                "optional": True # Make it optional so user doesn't see error if they accidentally interact
            },
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        # Display the readable time information to the user in a *visible* context block
                        "text": f"This reminder will be set for *{time_value} {time_unit_str.replace('_', ' ')}* from now."
                    }
                ]
            }
        ]
    }

    try:
        await app.client.views_open(
            trigger_id=body["trigger_id"],
            view=modal_view
        )
        logger.info(f"Opened quick reminder modal for user {user_id}.")
    except SlackApiError as e:
        logger.error(f"Error opening quick reminder modal: {e}", exc_info=True)
        await say(channel=channel_id, text=f"Sorry, I couldn't open the reminder form right now. Error: {e.response['error']}")


@app.view("submit_quick_reminder_modal")
async def handle_submit_quick_reminder_modal(ack, view, body, say, logger):
    await ack() # Acknowledge the view submission immediately

    user_id = body["user"]["id"]

    reminder_text = view["state"]["values"]["reminder_text_block"]["reminder_text_input"]["value"]

    # Extract hidden context from the view submission
    context_value_input = None
    # Iterate through all blocks in the view state
    for block_id, block_data in view["state"]["values"].items():
        if block_id == "hidden_context_block":
            for action_id, action_data in block_data.items():
                if 'value' in action_data: # Look for the 'value' within the action data
                    context_value_input = action_data['value']
                    break
        if context_value_input:
            break

    if not context_value_input:
        logger.error("Could not find hidden context block value in modal submission.")
        await say(channel=user_id, text="❌ Failed to set your reminder. Missing context information.", ephemeral=True)
        return

    # Parse context string
    context_dict = dict(item.split("=") for item in context_value_input.split(","))
    time_value = int(context_dict.get("time_value", 0))
    time_unit_str = context_dict.get("time_unit_str", "")
    target_channel_id = context_dict.get("target_channel_id", user_id) # Default to user DM if channel not found

    logger.info(f"Submitting quick reminder from modal: '{reminder_text}' for {time_value} {time_unit_str}")

    # Construct the full reminder command string
    command_prefix = f"remind {'#' + target_channel_id if target_channel_id != user_id else 'me'}"

    # Calculate target time for the reminder
    target_time_dt = datetime.now(pytz.timezone(BOT_TIMEZONE_STR)) # Make it timezone-aware

    if time_unit_str == "seconds":
        target_time_dt += timedelta(seconds=time_value)
    elif time_unit_str == "minutes":
        target_time_dt += timedelta(minutes=time_value)
    elif time_unit_str == "hours":
        target_time_dt += timedelta(hours=time_value)
    elif time_unit_str == "days":
        target_time_dt += timedelta(days=time_value)
    elif time_unit_str == "tomorrow_9am":
        tomorrow = target_time_dt.date() + timedelta(days=1)
        target_time_dt = target_time_dt.replace(year=tomorrow.year, month=tomorrow.month, day=tomorrow.day, hour=9, minute=0, second=0, microsecond=0)
        # If tomorrow 9am is already past (e.g. if current time is past 9am tomorrow due to TZ issues), push to next day
        if target_time_dt <= datetime.now(pytz.timezone(BOT_TIMEZONE_STR)):
            target_time_dt += timedelta(days=1)

    # Format target time as a Slack-compatible string
    # E.g., <!date^1678886400^{date} at {time}|February 16th, 2023 at 9:00 AM PST>
    # Using 'seconds' epoch for Slack API
    timestamp_epoch = int(target_time_dt.timestamp())
    slack_time_format = f"<!date^{timestamp_epoch}^" \
                        f"{{date_short}} at {{time}}|{target_time_dt.strftime('%b %d, %Y at %I:%M %p %Z')}>"


    full_reminder_command = f"{command_prefix} to {reminder_text} at {slack_time_format}"

    logger.info(f"Simulating reminder command: {full_reminder_command}")

    try:
        # Now, call the actual reminder handler with the constructed command
        await reminders.handle_reminder_command(
            text_after_mention=full_reminder_command,
            user_id=user_id,
            channel_id=target_channel_id, # Use target_channel_id for where the reminder should appear
            say_function=say # say_function might need to be adjusted to respond to target_channel_id directly
        )
        # Also send an ephemeral confirmation to the user who set the reminder
        await say(channel=target_channel_id, text=f"✅ Your reminder has been set: \"{reminder_text}\" for {slack_time_format}", ephemeral=True, user=user_id)

    except Exception as e:
        logger.error(f"Error setting quick reminder from modal: {e}", exc_info=True)
        await say(channel=user_id, text=f"❌ Failed to set your reminder. Error: {e}")

# --- NEW: TASK LIST HANDLERS ---

# Helper function to present the main To-Do menu
async def present_todo_menu(client: AsyncWebClient, user_id: str):
    """Presents the main To-Do List menu to the user in DM."""
    blocks = [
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
    await post_to_user_dm(client, user_id, blocks, "Your To-Do List Menu")


# Handler for /todo command (Slash Command)
@app.command("/todo")
async def handle_todo_slash_command(ack, body, client):
    await ack()
    user_id = body.get("user_id")
    await present_todo_menu(client, user_id)

# Handler for 'todo' message (regular message)
@app.message("todo|to-do|tasks|task") # Listen for multiple keywords
async def handle_todo_message(ack, say, client, message):
    await ack()
    user_id = message["user"]
    # Optionally, delete the triggering message to keep the channel clean if it's not a DM
    if message.get("channel_type") != 'im':
        try:
            await client.chat_delete(channel=message["channel"], ts=message["ts"])
        except SlackApiError as e:
            logger.warning(f"Could not delete message for todo command: {e.response['error']}")
    await present_todo_menu(client, user_id)

# Handler for 'Manage To-Do List' button from help menu
@app.action("open_todo_menu")
async def handle_open_todo_menu(ack, body, client):
    await ack()
    user_id = body["user"]["id"]
    await present_todo_menu(client, user_id)


# --- NEW: ADD TASK MODAL & HANDLER ---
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
    task_description = view["state"]["values"]["task_input_block"]["task_description_input"]["value"]

    if not task_description.strip():
        await post_to_user_dm(client, user_id,
            blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": "❌ Task description cannot be empty. Please try again."}}],
            text="Task description empty"
        )
        return

    task_list_service.add_task(user_id, task_description)

    await post_to_user_dm(client, user_id,
        blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": f"✅ Task added: *'{task_description}'*"}}],
        text="Task added successfully"
    )
    # Optionally, after adding, show the updated list
    await view_all_tasks_in_dm(client, user_id)


# --- NEW: VIEW ALL TASKS HANDLER ---
@app.action("view_all_tasks")
async def handle_view_all_tasks(ack, body, client):
    await ack()
    user_id = body["user"]["id"]
    await view_all_tasks_in_dm(client, user_id)

async def view_all_tasks_in_dm(client: AsyncWebClient, user_id: str):
    """Helper to generate and send all tasks to user's DM."""
    open_tasks = task_list_service.get_tasks(user_id, completed=False)
    completed_tasks = task_list_service.get_tasks(user_id, completed=True)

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
                        "text": f"• {task['description']} (ID: `{task['id'][:8]}`)" # Show first 8 chars of ID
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
                        "text": f"• ~{task['description']}~ (ID: `{task['id'][:8]}`)"
                    }
                })

    # Add back to main menu button for convenience
    blocks.append({"type": "actions", "elements": [{
        "type": "button",
        "text": {"type": "plain_text", "text": "⬅️ Back to To-Do Menu", "emoji": True},
        "action_id": "open_todo_menu"
    }]})

    await post_to_user_dm(client, user_id, blocks, "Your To-Do List")


# --- NEW: MARK COMPLETE MODAL & HANDLER ---
@app.action("open_mark_complete_modal")
async def open_mark_complete_modal(ack, body, client):
    await ack()
    user_id = body["user"]["id"]
    open_tasks = task_list_service.get_tasks(user_id, completed=False)

    if not open_tasks:
        await post_to_user_dm(client, user_id,
            blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": "✅ You have no open tasks to mark complete!"}}],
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
                        "type": "static_select", # Can use multi_static_select for multiple if needed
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

    # For a static_select, value is directly accessible
    selected_option = view["state"]["values"]["task_select_block_complete"]["selected_task_complete_input"]["selected_option"]
    selected_task_id = selected_option["value"]
    selected_task_desc = selected_option["text"]["text"]

    success = task_list_service.mark_task_complete(user_id, selected_task_id)

    if success:
        await post_to_user_dm(client, user_id,
            blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": f"✅ Task marked complete: *'{selected_task_desc}'*"}}],
            text="Task marked complete"
        )
    else:
        await post_to_user_dm(client, user_id,
            blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": "❌ Failed to mark task complete (already complete or not found)."}}],
            text="Failed to mark task complete"
        )
    await view_all_tasks_in_dm(client, user_id) # Show updated list

# --- NEW: DELETE TASK MODAL & HANDLER ---
@app.action("open_delete_task_modal")
async def open_delete_task_modal(ack, body, client):
    await ack()
    user_id = body["user"]["id"]
    all_tasks = task_list_service.get_tasks(user_id, completed=None) # Get all tasks for deletion

    if not all_tasks:
        await post_to_user_dm(client, user_id,
            blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": "🗑️ You have no tasks to delete!"}}],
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


    success = task_list_service.delete_task(user_id, selected_task_id)

    if success:
        await post_to_user_dm(client, user_id,
            blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": f"🗑️ Task deleted: *'{selected_task_desc}'*"}}],
            text="Task deleted successfully"
        )
    else:
        await post_to_user_dm(client, user_id,
            blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": "❌ Failed to delete task (not found)."}}],
            text="Failed to delete task"
        )
    await view_all_tasks_in_dm(client, user_id) # Show updated list

# --- Start the App ---
async def async_main():
    """
    Main asynchronous function to start the Slack Bolt app.
    """
    app_token = os.environ.get("SLACK_APP_TOKEN")
    if not app_token:
        logger.error("SLACK_APP_TOKEN environment variable not set.")
        raise ValueError("SLACK_APP_TOKEN must be set.")

    logger.info("Starting AsyncSocketModeHandler...")
    handler = AsyncSocketModeHandler(app, app_token)
    await handler.start_async() # Use start_async() for async context

if __name__ == "__main__":
    try:
        asyncio.run(async_main())
    except KeyboardInterrupt:
        logger.info("Bot stopped manually by KeyboardInterrupt.")
    except Exception as e:
        logger.critical(f"Unhandled exception in main execution: {e}", exc_info=True)