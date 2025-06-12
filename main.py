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
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s') # Set to DEBUG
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

@app.event("app_mention")
def handle_app_mention(body, say, logger):
    """
    Handles mentions of the bot in a channel.
    This event is triggered specifically when the bot is @mentioned.
    It can delegate to the general_message_handler for consistency.
    """
    text = body["event"]["text"]
    user_id = body["event"]["user"]
    channel_id = body["event"]["channel"]
    logger.info(f"App mention event received from {user_id} in {channel_id}: {text}")

    # For consistency, delegate to general_message_handler
    # This avoids duplicating parsing logic.
    # The general_message_handler already handles stripping the mention.
    message_event_mock = {
        "user": user_id,
        "channel": channel_id,
        "text": text,
        # Add other fields as needed if general_message_handler relies on them
        "ts": body["event"]["ts"], # timestamp
        "client_msg_id": body["event"]["client_msg_id"],
        "team": body["event"]["team"],
        "blocks": body["event"]["blocks"],
        "event_ts": body["event"]["event_ts"],
        "channel_type": body["event"]["channel_type"],
        # Subtype is usually 'message' or 'app_mention' for this.
        # general_message_handler will filter.
    }
    general_message_handler(message_event_mock, say, logger)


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

    # Filter out bot's own messages or messages with specific subtypes (like message_changed)
    if message.get("subtype") == "bot_message" or "bot_id" in message:
        logger.debug(f"Ignoring message from bot: {message.get('subtype') or message.get('bot_id')}")
        return

    # Ignoring specific subtypes that are not direct user messages (e.g., edits, joins)
    # The 'message_changed' subtype would be a message where text is null, or it's an edit
    if message.get("subtype") and message["subtype"] != "message_changed":
        logger.debug(f"Ignoring message with subtype: {message.get('subtype')} - {text_raw}")
        return

    bot_user_id = None
    try:
        auth_test_response = app.client.auth_test()
        if auth_test_response and auth_test_response.get('ok'):
            bot_user_id = auth_test_response['user_id']
            logger.debug(f"Bot User ID: {bot_user_id}")
    except Exception as e:
        logger.error(f"Error getting bot user ID: {e}")
        # Cannot proceed without bot_user_id to check direct mentions
        return

    is_direct_mention = bot_user_id and f"<@{bot_user_id}>" in text_raw
    is_dedicated_channel = (channel_id == NETTOOLS_BOT_CHANNEL_ID)

    logger.debug(f"Message received: '{text_raw}'")
    logger.debug(f"is_direct_mention: {is_direct_mention}")
    logger.debug(f"is_dedicated_channel: {is_dedicated_channel}")
    logger.debug(f"Channel ID from message: {channel_id}")
    logger.debug(f"NETTOOLS_BOT_CHANNEL_ID (from env): {NETTOOLS_BOT_CHANNEL_ID}")

    if not is_dedicated_channel and not is_direct_mention:
        logger.debug(f"Message not for bot (neither dedicated channel nor direct mention). Ignoring.")
        return

    # Clean the text: remove bot mention if present
    cleaned_text = re.sub(re.escape(f"<@{bot_user_id}>"), "", text_raw).strip() if bot_user_id else text_raw.strip()
    cleaned_text_lower = cleaned_text.lower()
    
    logger.info(f"Processing message: '{text_raw}' from <@{user_id}> in {channel_id}")
    logger.debug(f"Cleaned Text: '{cleaned_text}')")

    # --- Dispatch to Reminder Service ---
    if cleaned_text_lower.startswith("remind"):
        logger.info("Detected 'remind' command. Dispatching to reminder handler.")
        try:
            reminders.handle_reminder_command(
                text_after_mention=cleaned_text, # Pass original case for better parsing
                user_id=user_id,
                channel_id=channel_id,
                say_function=say
            )
        except Exception as e:
            logger.error(f"Error in reminder handler: {e}")
            # Ensure error messages also get a divider if they are the final output
            say(blocks=[
                {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong with the reminder command. Error: {e}"}},
                {"type": "divider"}
            ])
        return

    # --- Dispatch to Knowledge Base Service (or internal help) ---
    if cleaned_text_lower.startswith("help"):
        # `help` alone for general bot capabilities
        match_general_help = re.match(r"^(help)$", cleaned_text_lower)
        # `help <service-name>` for service-specific topics
        match_service_help = re.match(r"^(help)\s+(.+)$", cleaned_text_lower)

        if match_general_help:
            logger.info("Received general help command.")
            
            # Initial greeting and capability overview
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

            # Tasks Section Header
            tasks_section_header = {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*Tasks:*"
                }
            }
            blocks.append(tasks_section_header)

            # Reminders Button within an actions block
            reminders_button_block = {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Reminders ⏰", "emoji": True},
                        "value": "remind_help_command", # A unique value for this button
                        "action_id": "general_remind_help_button", # A unique action_id
                        "style": "primary" # Added to make the button green
                    }
                ]
            }
            blocks.append(reminders_button_block)
            
            # Add a divider between Tasks and Knowledge Base Services
            blocks.append({"type": "divider"})

            # Knowledge Base Services Section Header
            kb_section_header = {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "\n📚 *Knowledge Base Services:*\nClick a button below to explore our documentation for various services."
                }
            }
            blocks.append(kb_section_header)

            # Get the list of actions blocks for all available knowledge base services
            kb_service_button_blocks = knowledge_base_service.get_all_services_buttons()
            
            if kb_service_button_blocks:
                blocks.extend(kb_service_button_blocks) # Extend the main blocks list with these
            else:
                # Fallback if no KB services are loaded (e.g., no .md files in docs/)
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": "_(No knowledge base services currently available. Please ensure .md files exist in your `docs/` directory.)_"
                    }
                })
            
            # Add admin message here for general help
            blocks.append(admin_reload_message_block)

            # Add a final "What can I do for you?" type message
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "\nWhat can I do for you? ✨"
                }
            })

            # Add the horizontal divider at the end of the response
            blocks.append({"type": "divider"})

            try:
                say(text="Nettools Bot Help", blocks=blocks)
            except Exception as e:
                logger.error(f"Error sending general help message: {e}")
        elif match_service_help:
            service_query = match_service_help.group(2).lower()
            
            # Use the knowledge base service to find a matching service
            matched_service_key = knowledge_base_service.find_matching_service(service_query)

            if matched_service_key:
                logger.info(f"Received help for service: '{matched_service_key}' (original query: '{service_query}').")
                blocks, fallback_text = knowledge_base_service.get_service_help_blocks(matched_service_key, user_id=user_id)
                
                # Add admin message here for specific service help
                blocks.append(admin_reload_message_block)

                # Add the horizontal divider at the end of the response
                blocks.append({"type": "divider"})

                try:
                    # get_service_help_blocks now returns a list of blocks, so pass as blocks
                    say(text=fallback_text, blocks=blocks)
                except Exception as e:
                    logger.error(f"Error sending service help message: {e}")
            else:
                available_services = ", ".join([f"`{s.replace('-', ' ')}`" for s in knowledge_base_service.get_available_service_names()])
                # Convert this text response to blocks to add the divider
                response_blocks = [
                    {"type": "section", "text": {"type": "mrkdwn", "text": f"Sorry <@{user_id}>, I don't have information for service related to `{service_query}`. Available services are: {available_services}."}},
                    admin_reload_message_block, # Add admin message here for unknown service help
                    {"type": "divider"}
                ]
                try:
                    say(blocks=response_blocks) # Use blocks argument
                except Exception as e:
                    logger.error(f"Error sending unknown service help message: {e}")
        return

    # --- Handle "services" or "service" command to list KB services ---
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
        
        # Get the buttons for all services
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
        
        # Add admin message here for 'services' command
        all_blocks.append(admin_reload_message_block)

        # Add the horizontal divider at the end
        all_blocks.append({"type": "divider"})

        try:
            say(text="Available Services", blocks=all_blocks)
        except Exception as e:
            logger.error(f"Error sending 'services' command response: {e}")
        return

    # --- NEW: Handle "reload docs" command for admin
    if cleaned_text_lower == "reload docs":
        logger.info(f"Admin command 'reload docs' received from <@{user_id}>. Reloading knowledge base.")
        try:
            knowledge_base_service.initialize_knowledge_base_system()
            response_blocks = [
                {"type": "section", "text": {"type": "mrkdwn", "text": "✅ Knowledge base reloaded successfully!"}},
                {"type": "divider"}
            ]
            say(blocks=response_blocks)
        except Exception as e:
            logger.error(f"Error reloading knowledge base: {e}")
            response_blocks = [
                {"type": "section", "text": {"type": "mrkdwn", "text": f"❌ Failed to reload knowledge base. Error: {e}"}},
                {"type": "divider"}
            ]
            say(blocks=response_blocks)
        return


    # --- Dispatch to Knowledge Base Service for queries (e.g., "log alerts alerts") ---
    else:
        # Let the knowledge base service determine if a service command was invoked
        processed, blocks, fallback_text = knowledge_base_service.process_query_command(
            cleaned_text, user_id
        )
        if processed:
            # Add admin message here for KB query responses
            blocks.append(admin_reload_message_block)
            # Add the horizontal divider at the end of the response
            blocks.append({"type": "divider"})
            try:
                say(text=fallback_text, blocks=blocks)
            except Exception as e:
                logger.error(f"Error sending KB query response: {e}")
                # Ensure error messages also get a divider
                say(blocks=[
                    {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong when trying to send the knowledge base response. Error: {e}"}},
                    {"type": "divider"}
                ])
        else:
            # If no service command or reminder command was detected
            logger.info(f"Unhandled message from <@{user_id}> in {channel_id}: '{text_raw}'")
            if is_direct_mention or channel_id == NETTOOLS_BOT_CHANNEL_ID:
                # Convert this text response to blocks to add the divider
                response_blocks = [
                    {"type": "section", "text": {"type": "mrkdwn", "text": f"Sorry <@{user_id}>, I didn't understand that. You can try `help` to see what I can do or ask for a specific service like `log alerts alerts`."}},
                    {"type": "divider"}
                ]
                try:
                    say(blocks=response_blocks) # Use blocks argument
                except Exception as e:
                    logger.error(f"Error sending 'did not understand' message: {e}")

@app.action(re.compile(r"^([a-zA-Z0-9_-]+)_topic_query_button_.*"))
def handle_kb_button_click(ack, body, say, logger):
    """
    Handles clicks on dynamic knowledge base topic buttons by delegating to the KB service.
    (These are buttons within a *specific* service's help or query response)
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
        # Ensure error messages also get a divider
        say(channel=channel_id, blocks=[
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
        say(channel=channel_id, text=fallback_text, blocks=blocks)
    except Exception as e:
        logger.error(f"Error sending button action response: {e}")
        # Ensure error messages also get a divider
        say(channel=channel_id, blocks=[
            {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong when trying to send the button response. Error: {e}"}},
            {"type": "divider"}
        ])

@app.action(re.compile(r"^service_help_button_.*"))
def handle_service_help_button_click(ack, body, say, logger):
    """
    Handles clicks on the new top-level service help buttons.
    (These are buttons from the general `help` command that lead to a specific service's help)
    """
    ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    
    action_id = body["actions"][0]["action_id"]
    service_key = body["actions"][0]["value"] # The value of this button is the service_key itself

    logger.info(f"User <@{user_id}> clicked service help button for service: '{service_key}' in channel {channel_id}")

    # Use the existing get_service_help_blocks to display help and topic buttons for this service
    blocks, fallback_text = knowledge_base_service.get_service_help_blocks(service_key, user_id)
    
    # Add admin message here for top-level service help button responses
    blocks.append(admin_reload_message_block)

    # Add the horizontal divider at the end of the response
    blocks.append({"type": "divider"})

    try:
        say(channel=channel_id, text=fallback_text, blocks=blocks)
    except Exception as e:
        logger.error(f"Error sending service help button response: {e}")
        # Ensure error messages also get a divider
        say(channel=channel_id, blocks=[
            {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong when trying to send the service help. Error: {e}"}},
            {"type": "divider"}
        ])

@app.action("general_remind_help_button")
def handle_general_remind_help_button_click(ack, body, say, logger):
    """
    Handles the click on the 'Reminders' button from the general help menu.
    """
    ack()
    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    logger.info(f"User <@{user_id}> clicked general reminders help button in channel {channel_id}")
    
    # Directly call the reminder handler's help function
    # The reminders service's handle_reminder_command expects 'help' as the text_after_mention for its help.
    try:
        reminders.handle_reminder_command(
            text_after_mention="help",
            user_id=user_id,
            channel_id=channel_id,
            say_function=say
        )
    except Exception as e:
        logger.error(f"Error handling general remind help button: {e}")
        # Ensure error messages also get a divider
        say(channel=channel_id, blocks=[
            {"type": "section", "text": {"type": "mrkdwn", "text": f"Oops, something went wrong when trying to get reminder help. Error: {e}"}},
            {"type": "divider"}
        ])


if __name__ == "__main__":
    if not SLACK_BOT_TOKEN or not SLACK_APP_TOKEN or not NETTOOLS_BOT_CHANNEL_ID:
        logger.error("Error: SLACK_BOT_TOKEN, SLACK_APP_TOKEN, and NETTOOLS_BOT_CHANNEL_ID must be set in your .env file.")
        logger.error("Please ensure your .env file is correctly configured.")
        # Exit if critical environment variables are missing
        import sys
        sys.exit(1)
    else:
        logger.info("Bot is starting in Socket Mode...")
        handler = SocketModeHandler(app, SLACK_APP_TOKEN)
        handler.start()
