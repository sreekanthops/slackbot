import os
import re
import logging
import asyncio
import json
from datetime import datetime, timedelta
import pytz

# Ensure BOT_TIMEZONE is set before importing things that might use it implicitly,
# or ensure it's explicitly used with pytz.
# This line is good for development default, but load_dotenv will override if present.
os.environ["BOT_TIMEZONE"] = "Asia/Kolkata"

from dotenv import load_dotenv

from slack_bolt.async_app import AsyncApp
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_sdk.errors import SlackApiError # Import SlackApiError for proper error handling

# Import our modular services
from services.tasks import reminders # Ensure this path is correct
from services import knowledge_base as knowledge_base_service
from services import oncall as oncall_service # NEW: Import the oncall service

# Configure logging for the application
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Load environment variables from .env file
load_dotenv()

# --- Environment Variables ---
SLACK_BOT_TOKEN = os.environ.get("SLACK_BOT_TOKEN")
SLACK_APP_TOKEN = os.environ.get("SLACK_APP_TOKEN")
SLACK_SIGNING_SECRET = os.environ.get("SLACK_SIGNING_SECRET")
NETTOOLS_BOT_CHANNEL_ID = os.environ.get("NETTOOLS_BOT_CHANNEL_ID")
BOT_TIMEZONE_STR = os.environ.get("BOT_TIMEZONE", "UTC") # Get timezone from .env or default to UTC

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
async def initialize_all_services():
    """Initializes all modular services, passing the app.client to those that need it."""
    # Ensure reminders module receives the client for API calls (e.g., users.info)
    # The BOT_TIMEZONE_STR is now managed within reminders.py via os.getenv,
    # so we don't pass it here explicitly anymore, but ensure it's set in the env.
    reminders.initialize_reminder_system(app.client) 
    knowledge_base_service.initialize_knowledge_base_system()
    
    # FIX: Pass BOT_TIMEZONE_STR to the oncall service initialization
    if oncall_service.initialize_oncall_service(BOT_TIMEZONE_STR):
        logger.info("PagerDuty On-Call service initialized successfully.")
    else:
        logger.critical("Failed to initialize PagerDuty On-Call service. Bot may not function correctly without it.")

    logger.info("All modular services initialized.")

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
        is_direct_mention=True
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
        is_direct_mention=is_direct_mention
    )

async def general_message_handler_logic(text_raw: str, user_id: str, channel_id: str, say_function, is_direct_mention: bool = False):
    """
    Contains the core logic for processing message commands,
    shared by `app_mention` and `message` event handlers.
    """
    cleaned_text_lower = text_raw.lower()

    logger.info(f"Processing command: '{text_raw}' from <@{user_id}> in {channel_id}")
    logger.debug(f"Cleaned Text for processing: '{text_raw}'")

    # --- ON-CALL COMMANDS (NEW FEATURE) ---
    if re.match(r"^(oncall|who is oncall|oncall today|oncall 1 week)$", cleaned_text_lower):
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

    # --- REMINDER COMMANDS ---
    # This now directly calls the reminders module's command handler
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

            # --- Tasks Section ---
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*🚀 Tasks:*\n"
                            "• `remind me to <message> at <time>`: Set a personal reminder.\n"
                            "• `remind #<channel> to <message> at <time>`: Set a channel reminder.\n"
                            "• `remind help`: Get more details on reminder commands."
                    # You can add more task-related commands here
                }
            })
            # Add a button for general reminder help as you had
            blocks.append({
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Reminders ⏰", "emoji": True},
                        "value": "remind_help_command",
                        "action_id": "general_remind_help_button",
                        "style": "primary"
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
                    {"type": "section", "text": {"type": "mrkdwn", "text": f"Sorry <@{user_id}>, I didn't understand that. You can try `help` to see what I can do or ask for a specific service like `log alerts alerts`."}},
                    {"type": "divider"}
                ]
                try:
                    await say_function(blocks=response_blocks)
                except Exception as e:
                    logger.error(f"Error sending 'did not understand' message: {e}", exc_info=True)

# --- Action Handlers (for interactive components like buttons) ---

# NEW: On-call button click handlers
# Add the new action IDs from the help message here
@app.action("oncall_today_button")
@app.action("oncall_today_button_from_help") # Handler for the button from the help message
async def handle_oncall_today_button_click(ack, body, respond, client, logger):
    await ack()  # <--- THIS IS THE CRUCIAL LINE FOR ALL BOLT LISTENERS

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

# Add the new action IDs from the help message here
@app.action("oncall_1week_button")
@app.action("oncall_1week_button_from_help") # Handler for the button from the help message
@app.action("oncall_1week_button")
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

        # Map raw unit string to standard timedelta arguments
        if unit_raw in ["sec", "secs"]:
            time_unit_str = "seconds"
        elif unit_raw in ["min", "mins"]:
            time_unit_str = "minutes"
        elif unit_raw in ["hour", "hours"]:
            time_unit_str = "hours"
        elif unit_raw in ["day", "days"]:
            time_unit_str = "days"
        elif unit_raw == "9am": # Special case for tomorrow_9am
            time_unit_str = "tomorrow_9am"
            time_value = 0 # Not a simple delta, handled specially
        else:
            logger.error(f"Unrecognized unit_raw '{unit_raw}' from action_id: {action_id}")
            await say(channel=channel_id, text=f"Sorry, I couldn't understand the time unit for '{unit_raw}'. Please try again.")
            return
    else:
        logger.error(f"Action ID '{action_id}' did not match expected quick_reminder_NUM_UNIT pattern.")
        await say(channel=channel_id, text=f"Sorry, there was an unexpected issue with that quick reminder button. Please try again.")
        return

    # Calculate scheduled_time based on selected quick reminder
    # Use reminders.BOT_TIMEZONE for consistency with reminders.py parsing logic
    current_time_in_bot_tz = datetime.now(reminders.BOT_TIMEZONE) 
    scheduled_time = None

    if time_unit_str == "seconds":
        scheduled_time = current_time_in_bot_tz + timedelta(seconds=time_value)
    elif time_unit_str == "minutes":
        scheduled_time = current_time_in_bot_tz + timedelta(minutes=time_value)
    elif time_unit_str == "hours":
        scheduled_time = current_time_in_bot_tz + timedelta(hours=time_value)
    elif time_unit_str == "days":
        scheduled_time = current_time_in_bot_tz + timedelta(days=time_value)
    elif time_unit_str == "tomorrow_9am":
        tomorrow = current_time_in_bot_tz + timedelta(days=1)
        scheduled_time = tomorrow.replace(hour=9, minute=0, second=0, microsecond=0)
    
    if scheduled_time is None:
        logger.error(f"Failed to calculate scheduled time for action_id: {action_id}")
        await say(channel=channel_id, text=f"Sorry, I had trouble calculating the time for that quick reminder. Please try again.")
        return

    payload_for_submit = {
        "time": scheduled_time.timestamp(),
        "channel": channel_id, # Target channel for the reminder
        "user": user_id      # The user who set the reminder
    }
    encoded_payload = json.dumps(payload_for_submit)

    try:
        await app.client.chat_postEphemeral(
            channel=channel_id,
            user=user_id,
            text=f"What should I remind you about {('in ' + str(time_value) + ' ' + time_unit_str.replace('s', '') + ('s' if time_value > 1 else '')) if time_unit_str != 'tomorrow_9am' else 'tomorrow at 9 AM'}?",
            blocks=[
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"What should I remind you about *{('in ' + str(time_value) + ' ' + time_unit_str.replace('s', '') + ('s' if time_value > 1 else '')) if time_unit_str != 'tomorrow_9am' else 'tomorrow at 9 AM'}*?"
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

        # Convert to a timezone-aware datetime in BOT_TIMEZONE for reminders.set_new_reminder
        # We need to explicitly localize to BOT_TIMEZONE as it's passed as a naive timestamp.
        # `reminders.py`'s `set_new_reminder` expects a timezone-aware datetime.
        scheduled_time_bot_tz = datetime.fromtimestamp(scheduled_time_timestamp, tz=pytz.utc).astimezone(reminders.BOT_TIMEZONE)

        logger.info(f"Submitting quick reminder from button for <@{user_id}>: '{reminder_message}' at {scheduled_time_bot_tz} in {target_channel_for_reminder}")

        # The `set_new_reminder` function in reminders.py now requires `say_function`
        # so it can send ephemeral error messages.
        await reminders.set_new_reminder(
            message=reminder_message,
            scheduled_time=scheduled_time_bot_tz,
            target_channel=target_channel_for_reminder,
            user_id=target_user_for_reminder, # This is the user who set the reminder
            say_function=say # Pass the say_function
        )

        # Delete the ephemeral message after submission
        try:
            if "message" in body and "ts" in body["message"]:
                await app.client.chat_deleteEphemeral(
                    channel=current_context_channel_id,
                    user=user_id,
                    message_ts=body["message"]["ts"]
                )
                logger.info(f"Deleted ephemeral message for user {user_id} in channel {current_context_channel_id}")
        except SlackApiError as e:
            logger.warning(f"Could not delete ephemeral message for user {user_id}: {e}")
        except Exception as e:
            logger.warning(f"Unexpected error when trying to delete ephemeral message: {e}")


        # Send a new ephemeral confirmation message
        # The actual confirmation is now handled by set_new_reminder,
        # but if we removed the ephemeral message, we might want a quick visual.
        # This part can be adjusted based on desired user experience.
        # Since `set_new_reminder` already sends a confirmation,
        # this might be redundant. Let's keep it minimal if `set_new_reminder` confirms.
        # I'll remove this redundant confirmation for now, relying on set_new_reminder.
        pass 

    except Exception as e:
        logger.error(f"Error handling quick reminder message submission for user {user_id}: {e}", exc_info=True)
        await say(channel=current_context_channel_id, text=f"Oops, something went wrong processing your reminder. Error: {e}")


# --- Main entry point ---
async def main():
    """
    Main asynchronous function to initialize services and start the bot.
    """
    # 1. Initialize all services within this main async context
    await initialize_all_services()
    logger.info("All modular services initialized and ready.")

    # 2. Start your app in Socket Mode
    logger.info("Starting Nettools Bot in Socket Mode...")
    handler = AsyncSocketModeHandler(app, SLACK_APP_TOKEN)
    # The start_async() method itself will run and manage the event loop
    await handler.start_async()

if __name__ == "__main__":
    # Run the main asynchronous function
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user (KeyboardInterrupt).")
    except Exception as e:
        logger.error(f"An unhandled error occurred: {e}", exc_info=True)