import os
import re
import logging

from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from dotenv import load_dotenv

# Import our modular services
from services.tasks import reminders
from services import knowledge_base as knowledge_base_service 

# Configure logging for the application
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Load environment variables from .env file
load_dotenv()

# --- Environment Variables ---
SLACK_BOT_TOKEN = os.environ.get("SLACK_BOT_TOKEN")
SLACK_APP_TOKEN = os.environ.get("SLACK_APP_TOKEN")
NETTOOLS_BOT_CHANNEL_ID = os.environ.get("NETTOOLS_BOT_CHANNEL_ID")

logger.info(f"Loaded NETTOOLS_BOT_CHANNEL_ID from .env: '{NETTOOLS_BOT_CHANNEL_ID}'")

# Initializes your app with your bot token and socket mode handler
app = App(token=SLACK_BOT_TOKEN)

# --- Initialize Modular Services ---
# Pass the Slack app instance to the services so they can access the WebClient
reminders.initialize_reminder_system(app)
knowledge_base_service.initialize_knowledge_base_system()

logger.info("All modular services initialized.")

# --- Middleware for Logging ---
@app.middleware
def log_middleware_events(body, logger, next):
    """
    Logs the incoming event body from Slack.
    """
    logger.debug("--- Incoming Event Body (from middleware) ---")
    logger.debug(body)
    logger.debug("---------------------------------------------")
    next()

# --- Slack Event Handlers ---

@app.event("message")
def general_message_handler(message, say, logger):
    """
    Handles all incoming Slack messages, filtering for bot mentions
    or messages in the dedicated bot channel, and dispatches commands
    to appropriate service modules.
    """
    user_id = message["user"]
    channel_id = message["channel"]
    text_raw = message["text"]

    if message.get("subtype") == "bot_message" or "bot_id" in message:
        logger.debug(f"Ignoring message from bot: {message.get('subtype') or message.get('bot_id')}")
        return

    if message.get("subtype") and message["subtype"] != "message_changed":
        logger.debug(f"Ignoring message with subtype: {message.get('subtype')} - {text_raw}")
        return

    bot_user_id = None
    try:
        auth_test_response = app.client.auth_test()
        if auth_test_response and auth_test_response.get('ok'):
            bot_user_id = auth_test_response['user_id']
    except Exception as e:
        logger.error(f"Error getting bot user ID: {e}")

    is_direct_mention = bot_user_id and f"<@{bot_user_id}>" in text_raw
    is_dedicated_channel = (channel_id == NETTOOLS_BOT_CHANNEL_ID)

    if not is_dedicated_channel and not is_direct_mention:
        logger.debug(f"Message not for bot (neither dedicated channel nor direct mention). Ignoring.")
        return

    cleaned_text = re.sub(re.escape(f"<@{bot_user_id}>"), "", text_raw).strip() if bot_user_id else text_raw.strip()
    cleaned_text_lower = cleaned_text.lower()
    
    logger.info(f"Processing message: '{text_raw}' from <@{user_id}> in {channel_id}")
    logger.debug(f"Cleaned Text: '{cleaned_text}')")

    # --- Dispatch to Reminder Service ---
    if cleaned_text_lower.startswith("remind"):
        logger.info("Detected 'remind' command. Dispatching to reminder handler.")
        reminders.handle_reminder_command(
            text_after_mention=cleaned_text, # Pass original case for better parsing
            user_id=user_id,
            channel_id=channel_id,
            say_function=say
        )
        return

    # --- Dispatch to Knowledge Base Service (or internal help) ---
    if cleaned_text_lower.startswith("help"):
        # `help` alone for general bot capabilities
        match_general_help = re.match(r"^(help)$", cleaned_text_lower)
        # `help <service-name>` for service-specific topics
        match_service_help = re.match(r"^(help)\s+(.+)$", cleaned_text_lower)

        if match_general_help:
            logger.info("Received general help command.")
            # Get available KB service names from the knowledge base service
            available_kb_names = knowledge_base_service.get_available_service_names()
            kb_commands_list = "\n".join([
                f"• Ask about `{s.replace('-', ' ')}`: Type `{s.replace('-', ' ')} help` or just `{s.replace('-', ' ')}` for clickable topics. 📚"
                for s in available_kb_names
            ])
            general_help_text = (
                f"👋 Hey <@{user_id}>! I'm your *Nettools Bot*, here to help. 🤖\n\n"
                f"I can:\n"
                f"• Set reminders: Type `remind help` to see commands. ⏰\n"
                f"{kb_commands_list}\n\n"
                f"What can I do for you? ✨"
            )
            blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": general_help_text}}]
            say(text="Nettools Bot Help", blocks=blocks)
        elif match_service_help:
            service_query = match_service_help.group(2).lower()
            
            # Use the knowledge base service to find a matching service
            matched_service_key = knowledge_base_service.find_matching_service(service_query)

            if matched_service_key:
                logger.info(f"Received help for service: '{matched_service_key}' (original query: '{service_query}').")
                blocks, fallback_text = knowledge_base_service.get_service_help_blocks(matched_service_key, user_id=user_id) # Removed color
                say(text=fallback_text, blocks=blocks)
            else:
                available_services = ", ".join([f"`{s.replace('-', ' ')}`" for s in knowledge_base_service.get_available_service_names()])
                say(f"Sorry <@{user_id}>, I don't have information for service related to `{service_query}`. "
                    f"Available services are: {available_services}.")
        return

    # --- Dispatch to Knowledge Base Service for queries (e.g., "log alerts alerts") ---
    else:
        # Let the knowledge base service determine if a service command was invoked
        processed, blocks, fallback_text = knowledge_base_service.process_query_command(
            cleaned_text, user_id
        )
        if processed:
            # Here, we directly send the blocks without separate messages.
            say(text=fallback_text, blocks=blocks)
        else:
            # If no service command or reminder command was detected
            logger.info(f"Unhandled message from <@{user_id}> in {channel_id}: '{text_raw}'")
            if is_direct_mention or channel_id == NETTOOLS_BOT_CHANNEL_ID:
                say(f"Sorry <@{user_id}>, I didn't understand that. You can try `help` to see what I can do or ask for a specific service like `log alerts alerts`.")

@app.action(re.compile(r"^([a-zA-Z0-9_-]+)_topic_query_button_.*"))
def handle_kb_button_click(ack, body, say, logger):
    """
    Handles clicks on dynamic knowledge base topic buttons by delegating to the KB service.
    """
    ack() # Acknowledge the button click immediately.

    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    
    action_id = body["actions"][0]["action_id"]
    selected_query = body["actions"][0]["value"] # The value of the button is the query string.

    # Extract the service name from the action_id using regex group 1.
    match = re.match(r"^([a-zA-Z0-9_-]+)_topic_query_button_.*", action_id)
    if not match:
        logger.error(f"Could not parse service name from action_id: {action_id}")
        say(channel=channel_id, text="Error: Could not determine service for this action.")
        return
    
    service_name = match.group(1)

    logger.info(f"User <@{user_id}> clicked {service_name} button for query: '{selected_query}' in channel {channel_id}")

    # Delegate button query processing to the knowledge base service
    blocks, fallback_text = knowledge_base_service.process_button_query( # Removed color
        service_name, selected_query, user_id
    )
    
    # Send the response to the channel where the button was clicked.
    say(channel=channel_id, text=fallback_text, blocks=blocks)

if __name__ == "__main__":
    if not SLACK_BOT_TOKEN or not SLACK_APP_TOKEN or not NETTOOLS_BOT_CHANNEL_ID:
        logger.error("Error: SLACK_BOT_TOKEN, SLACK_APP_TOKEN, and NETTOOLS_BOT_CHANNEL_ID must be set in your .env file.")
        logger.error("Please ensure your .env file is correctly configured.")
    else:
        logger.info("Bot is starting in Socket Mode...")
        handler = SocketModeHandler(app, SLACK_APP_TOKEN)
        handler.start()
