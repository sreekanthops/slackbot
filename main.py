import os
import re
import logging
import asyncio # Important for async operations
import json
os.environ["BOT_TIMEZONE"] = "Asia/Kolkata" 

from dotenv import load_dotenv

from slack_bolt.async_app import AsyncApp # Changed to AsyncApp
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler # Changed to AsyncSocketModeHandler

# Import our modular services
from services.tasks import reminders
from services import knowledge_base as knowledge_base_service

from datetime import datetime, timedelta
import pytz

# Configure logging for the application
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s') # Set to DEBUG
logger = logging.getLogger(__name__)

# Load environment variables from .env file
load_dotenv()

# --- Environment Variables ---
SLACK_BOT_TOKEN = os.environ.get("SLACK_BOT_TOKEN")
SLACK_APP_TOKEN = os.environ.get("SLACK_APP_TOKEN")
SLACK_SIGNING_SECRET = os.environ.get("SLACK_SIGNING_SECRET") # Added SLACK_SIGNING_SECRET for AsyncApp
NETTOOLS_BOT_CHANNEL_ID = os.environ.get("NETTOOLS_BOT_CHANNEL_ID")
BOT_TIMEZONE_STR = os.environ.get("BOT_TIMEZONE", "UTC") # Get timezone from .env or default to UTC

logger.info(f"Loaded NETTOOLS_BOT_CHANNEL_ID from .env: '{NETTOOLS_BOT_CHANNEL_ID}'")
logger.info(f"Using BOT_TIMEZONE: '{BOT_TIMEZONE_STR}'")

# Initializes your app with your bot token and socket mode handler
app = AsyncApp( # Changed to AsyncApp
    token=SLACK_BOT_TOKEN,
    signing_secret=SLACK_SIGNING_SECRET # Signing secret is required for AsyncApp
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
async def initialize_all_services(): # Made async to allow awaiting reminder system init
    """Initializes all modular services, passing the app.client to those that need it."""
    # Ensure reminders module receives the client for API calls (e.g., users.info)
    reminders.initialize_reminder_system(app.client) # Pass app.client instead of app
    knowledge_base_service.initialize_knowledge_base_system()
    logger.info("All modular services initialized.")

# --- Middleware for Logging ---
@app.middleware
async def log_middleware_events(body, logger, next): # Made async
    """
    Logs the incoming event body from Slack.
    """
    logger.debug("--- Incoming Event Body (from middleware) ---")
    logger.debug(json.dumps(body, indent=2)) # Pretty print JSON
    logger.debug("---------------------------------------------")
    await next() # Await next

# --- Slack Event Handlers ---

@app.event("app_mention")
async def handle_app_mention(body, say, logger): # Made async
    """
    Handles mentions of the bot in a channel.
    This event is triggered specifically when the bot is @mentioned.
    It can delegate to the general_message_handler for consistency.
    """
    text = body["event"]["text"]
    user_id = body["event"]["user"]
    channel_id = body["event"]["channel"]
    logger.info(f"App mention event received from {user_id} in {channel_id}: {text}")

    bot_user_id = body['context']['bot_user_id'] # Context is available in async app_mention
    cleaned_text = text.split(f"<@{bot_user_id}>", 1)[-1].strip()

    await general_message_handler_logic( # Await
        text_raw=cleaned_text,
        user_id=user_id,
        channel_id=channel_id,
        say_function=say,
        is_direct_mention=True
    )


@app.event("message")
async def general_message_handler(message, say, logger): # Made async
    """
    Handles all incoming Slack messages, filtering for bot mentions
    or messages in the dedicated bot channel, and dispatches commands
    to appropriate service modules.
    """
    user_id = message.get("user") # Use .get for safety, as some subtypes might lack 'user'
    channel_id = message.get("channel")
    text_raw = message.get("text")

    # Filter out bot's own messages or messages with specific subtypes (like message_changed)
    if message.get("subtype") == "bot_message" or "bot_id" in message or user_id is None:
        logger.debug(f"Ignoring message from bot or without user: {message.get('subtype') or message.get('bot_id')}")
        return

    # Ignoring specific subtypes that are not direct user messages (e.g., edits, joins)
    if message.get("subtype") and message["subtype"] != "message_changed": # message_changed means an edit, where text might be null for file uploads etc.
        logger.debug(f"Ignoring message with subtype: {message.get('subtype')} - {text_raw}")
        return

    if text_raw is None: # Handle cases where message has no text (e.g., file upload without comment)
        logger.debug(f"Ignoring message with no text content: {message}")
        return

    bot_user_id = None
    try:
        auth_test_response = await app.client.auth_test() # Await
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
    
    await general_message_handler_logic( # Await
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

    # --- REMINDER COMMANDS ---
    if cleaned_text_lower.startswith("remind"):
        logger.info("Detected 'remind' command. Dispatching to reminder handler.")
        try:
            await reminders.handle_reminder_command( # Await
                text_after_mention=text_raw,
                user_id=user_id,
                channel_id=channel_id, # Keep this to allow explicit channel reminders
                say_function=say_function
            )
        except Exception as e:
            logger.error(f"Error in reminder handler: {e}", exc_info=True)
            await say_function(channel=channel_id, blocks=[ # Explicitly pass channel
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

            tasks_section_header = {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*Tasks:*"
                }
            }
            blocks.append(tasks_section_header)

            reminders_button_block = {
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
            }
            blocks.append(reminders_button_block)
            
            blocks.append({"type": "divider"})

            kb_section_header = {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "\n📚 *Knowledge Base Services:*\nClick a button below to explore our documentation for various services."
                }
            }
            blocks.append(kb_section_header)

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
            
            blocks.append(admin_reload_message_block)

            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "\nWhat can I do for you? ✨"
                }
            })

            blocks.append({"type": "divider"})

            try:
                await say_function(text="Nettools Bot Help", blocks=blocks) # Await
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
                    await say_function(text=fallback_text, blocks=blocks) # Await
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
                    await say_function(blocks=response_blocks) # Await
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
            await say_function(text="Available Services", blocks=all_blocks) # Await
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
            await say_function(blocks=response_blocks) # Await
        except Exception as e:
            logger.error(f"Error reloading knowledge base: {e}", exc_info=True)
            response_blocks = [
                {"type": "section", "text": {"type": "mrkdwn", "text": f"❌ Failed to reload knowledge base. Error: {e}"}},
                {"type": "divider"}
            ]
            await say_function(blocks=response_blocks) # Await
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
                await say_function(text=fallback_text, blocks=blocks) # Await
            except Exception as e:
                logger.error(f"Error sending KB query response: {e}", exc_info=True)
                await say_function(blocks=[ # Await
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
                    await say_function(blocks=response_blocks) # Await
                except Exception as e:
                    logger.error(f"Error sending 'did not understand' message: {e}", exc_info=True)

# --- Action Handlers (for interactive components like buttons) ---

@app.action(re.compile(r"^([a-zA-Z0-9_-]+)_topic_query_button_.*"))
async def handle_kb_button_click(ack, body, say, logger): # Made async
    """
    Handles clicks on dynamic knowledge base topic buttons by delegating to the KB service.
    (These are buttons within a *specific* service's help or query response)
    """
    await ack() # Await
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    
    action_id = body["actions"][0]["action_id"]
    selected_query = body["actions"][0]["value"] # The value of the button is the query string.

    # Extract the service name from the action_id using regex group 1.
    match = re.match(r"^([a-zA-Z0-9_-]+)_topic_query_button_.*", action_id)
    if not match:
        logger.error(f"Could not parse service name from action_id: {action_id}")
        await say(channel=channel_id, blocks=[ # Explicitly pass channel
            {"type": "section", "text": {"type": "mrkdwn", "text": "Error: Could not determine service for this action."}},
            {"type": "divider"}
        ])
        return
    
    service_name = match.group(1)

    logger.info(f"User <@{user_id}> clicked {service_name} button for query: '{selected_query}' in channel {channel_id}")

    # Delegate button query processing to the knowledge base service
    blocks, fallback_text = knowledge_base_service.process_button_query(
        service_name, selected_query, user_id
    )
    
    # Add admin message here for KB button click responses
    blocks.append(admin_reload_message_block)

    # Add the horizontal divider at the end of the response
    blocks.append({"type": "divider"})

    # Send the response to the channel where the button was clicked.
    try:
        await say(channel=channel_id, text=fallback_text, blocks=blocks) # Await, Explicitly pass channel
    except Exception as e:
        logger.error(f"Error sending button action response: {e}", exc_info=True)
        await say(channel=channel_id, blocks=[ # Await, Explicitly pass channel
            {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong when trying to send the button response. Error: {e}"}},
            {"type": "divider"}
        ])

@app.action(re.compile(r"^service_help_button_.*"))
async def handle_service_help_button_click(ack, body, say, logger): # Made async
    """
    Handles clicks on the new top-level service help buttons.
    (These are buttons from the general `help` command that lead to a specific service's help)
    """
    await ack() # Await
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    
    action_id = body["actions"][0]["action_id"]
    # The value of this button is the service_key itself, but it needs underscore->hyphen conversion
    service_key_from_value = body["actions"][0]["value"]
    service_key = service_key_from_value.replace('_', '-') # Convert underscores to hyphens for lookup

    logger.info(f"User <@{user_id}> clicked service help button for service: '{service_key}' in channel {channel_id}")

    # Use the existing get_service_help_blocks to display help and topic buttons for this service
    blocks, fallback_text = knowledge_base_service.get_service_help_blocks(service_key, user_id)
    
    # Add admin message here for top-level service help button responses
    blocks.append(admin_reload_message_block)

    # Add the horizontal divider at the end of the response
    blocks.append({"type": "divider"})

    try:
        await say(channel=channel_id, text=fallback_text, blocks=blocks) # Await, Explicitly pass channel
    except Exception as e:
        logger.error(f"Error sending service help button response: {e}", exc_info=True)
        await say(channel=channel_id, blocks=[ # Await, Explicitly pass channel
            {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong when trying to send the service help. Error: {e}"}},
            {"type": "divider"}
        ])

@app.action("general_remind_help_button")
async def handle_general_remind_help_button_click(ack, body, say, logger): # Made async
    """
    Handles the click on the 'Reminders' button from the general help menu.
    """
    await ack() # Await
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User <@{user_id}> clicked general reminders help button in channel {channel_id}")
    
    # Directly call the reminder handler's help function
    # The reminders service's handle_reminder_command expects 'help' as the text_after_mention for its help.
    try:
        await reminders.handle_reminder_command( # Await
            text_after_mention="help",
            user_id=user_id,
            channel_id=channel_id,
            say_function=say
        )
    except Exception as e:
        logger.error(f"Error handling general remind help button: {e}", exc_info=True)
        await say(channel=channel_id, blocks=[ # Await, Explicitly pass channel
            {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong when trying to get reminder help. Error: {e}"}},
            {"type": "divider"}
        ])

# --- DEDICATED HANDLER FOR QUICK REMINDER BUTTONS (e.g., 5 sec, 5 min, 1 hour) ---
# This handler is specific to the quick reminder buttons. It opens an ephemeral message for text input.
@app.action(re.compile(r"^quick_reminder_(\d+)_(\w+)$"))
async def handle_quick_reminder_button_click(ack, body, say, logger): # Made async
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
        else:
            logger.error(f"Unrecognized unit_raw '{unit_raw}' from action_id: {action_id}")
            await say(channel=channel_id, text=f"Sorry, I couldn't understand the time unit for '{unit_raw}'. Please try again.")
            return
    else:
        logger.error(f"Action ID '{action_id}' did not match expected quick_reminder_NUM_UNIT pattern.")
        await say(channel=channel_id, text=f"Sorry, there was an unexpected issue with that quick reminder button. Please try again.")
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
        await say(channel=channel_id, text=f"Sorry, I had trouble calculating the time for that quick reminder. Please try again.")
        return
    
    current_time_in_bot_tz = datetime.now(pytz.timezone(BOT_TIMEZONE_STR))
    scheduled_time = current_time_in_bot_tz + delta
    
    payload_for_submit = {
        "time": scheduled_time.timestamp(),
        "channel": user_id, # Target channel for the reminder is the user's DM
        "user": user_id     # The user who set the reminder
    }
    encoded_payload = json.dumps(payload_for_submit)

    try:
        await app.client.chat_postEphemeral( # Await
            channel=channel_id,
            user=user_id,
            text=f"What should I remind you about in {time_value} {time_unit_str.replace('s', '')}{'s' if time_value > 1 else ''}?",
            blocks=[
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"What should I remind you about in *{time_value} {time_unit_str.replace('s', '')}{'s' if time_value > 1 else ''}*?"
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
async def handle_submit_quick_reminder_message(ack, body, say, logger): # Made async
    await ack()

    user_id = body["user"]["id"]
    current_context_channel_id = body["channel"]["id"] 
    
    try:
        reminder_message = body["state"]["values"]["reminder_text_input_block"]["reminder_text_input_action"]["value"]
        decoded_payload = json.loads(body["actions"][0]["value"])
        
        scheduled_time_timestamp = decoded_payload["time"]
        target_channel_for_reminder = decoded_payload["channel"] 
        target_user_for_reminder = decoded_payload["user"]
        
        # Convert to a timezone-aware datetime in BOT_TIMEZONE
        scheduled_time_bot_tz = datetime.fromtimestamp(scheduled_time_timestamp, tz=pytz.timezone(BOT_TIMEZONE_STR))

        logger.info(f"Submitting quick reminder from button for <@{user_id}>: '{reminder_message}' at {scheduled_time_bot_tz} in {target_channel_for_reminder}")

        await reminders.set_new_reminder( # Await
            message=reminder_message,
            scheduled_time=scheduled_time_bot_tz, # Pass the timezone-aware datetime
            target_channel=target_channel_for_reminder,
            user_id=target_user_for_reminder,
            say_function=say 
        )
        
    except Exception as e:
        logger.error(f"Error processing quick reminder message submission: {e}", exc_info=True)
        await say(channel=current_context_channel_id, text=f"Oops, something went wrong when setting your quick reminder. Error: {e}")


# --- Start Your Bot (main entry point) ---
async def start_bot(): # Made async
    """Main async function to start the Slack bot."""
    if not SLACK_BOT_TOKEN:
        logger.error("Error: SLACK_BOT_TOKEN environment variable not set.")
        import sys; sys.exit(1)
    if not SLACK_APP_TOKEN:
        logger.error("Error: SLACK_APP_TOKEN environment variable not set (required for Socket Mode).")
        import sys; sys.exit(1)
    if not SLACK_SIGNING_SECRET:
        logger.error("Error: SLACK_SIGNING_SECRET environment variable not set (required for AsyncApp).")
        import sys; sys.exit(1)
    if not NETTOOLS_BOT_CHANNEL_ID:
        logger.warning("Warning: NETTOOLS_BOT_CHANNEL_ID environment variable not set. Bot will only respond to direct mentions or DMs.")
    if not BOT_TIMEZONE_STR:
        logger.warning("Warning: BOT_TIMEZONE environment variable not set. Defaulting to 'UTC'.")


    logger.info("Bot is starting in Socket Mode...")
    await initialize_all_services() # Await initialization
    
    handler = AsyncSocketModeHandler(app, SLACK_APP_TOKEN) # Changed to AsyncSocketModeHandler
    await handler.start_async() # Await start

if __name__ == "__main__":
    try:
        asyncio.run(start_bot()) # Use asyncio.run to run the async main function
    except KeyboardInterrupt:
        logger.info("Bot stopped by user (KeyboardInterrupt).")
    except Exception as e:
        logger.error(f"An unexpected error occurred: {e}", exc_info=True)