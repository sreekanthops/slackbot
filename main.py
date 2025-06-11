import os
import re
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from dotenv import load_dotenv
import logging
from fuzzywuzzy import fuzz, process # Import fuzzywuzzy

# Configure logging for the application
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Load environment variables from .env file
load_dotenv()

# Import the generic knowledge base core
from services.knowledge_base_core import KnowledgeBaseCore

# Environment Variables
SLACK_BOT_TOKEN = os.environ.get("SLACK_BOT_TOKEN")
SLACK_APP_TOKEN = os.environ.get("SLACK_APP_TOKEN")
NETTOOLS_BOT_CHANNEL_ID = os.environ.get("NETTOOLS_BOT_CHANNEL_ID")
GITHUB_REPO_BASE_URL = "https://github.ibm.com/nettools" # This is the base for the overall repo, not specific service

logger.info(f"Loaded NETTOOLS_BOT_CHANNEL_ID from .env: '{NETTOOLS_BOT_CHANNEL_ID}'")

# Initializes your app with your bot token and socket mode handler
app = App(token=SLACK_BOT_TOKEN)

# Dynamic Knowledge Base Loading from docs folder
loaded_knowledge_bases = {}
DOCS_DIR = "docs"

if not os.path.exists(DOCS_DIR):
    logger.warning(f"Docs directory not found at {DOCS_DIR}. No knowledge bases loaded.")
    os.makedirs(DOCS_DIR) # Create it if it doesn't exist
    logger.info(f"Created '{DOCS_DIR}' directory for knowledge bases.")

# Define a mapping for service names to their README files and corresponding GitHub base URLs.
# This makes it explicit and handles potential inconsistencies in naming or URL structures.
SERVICE_CONFIG = {
    "log-alerts": {
        "readme_file": "log-alerts.md",
        "github_url": "https://github.ibm.com/nettools/log-alerts/blob/develop"
    },
    "metrics-alerts-sm": { # Key is the internal, hyphenated name
        "readme_file": "metrics-alerts-sm.md",
        "github_url": "https://github.ibm.com/nettools/metrics-alerts-self-monitoring/blob/develop" # Full repo name
    },
    "vun-ticket": {
        "readme_file": "vun-ticket.md",
        "github_url": "https://github.ibm.com/nettools/vun-ticket/blob/develop"
    },
    # Add more services here as needed. Ensure they have corresponding .md files in 'docs/'.
}

# Maintain a list of normalized service names for fuzzy matching
normalized_service_names = {} # Map user-friendly name -> actual service-name key
for service_name_key, config in SERVICE_CONFIG.items():
    # Add the hyphenated version
    normalized_service_names[service_name_key] = service_name_key
    # Add the space-separated version
    normalized_service_names[service_name_key.replace('-', ' ')] = service_name_key
    # Handle "sm" -> "self-monitoring" for metrics-alerts-sm
    if service_name_key == "metrics-alerts-sm":
        normalized_service_names["metrics alerts self monitoring"] = service_name_key
        normalized_service_names["metrics alerts sm"] = service_name_key
        normalized_service_names["metrics self monitoring"] = service_name_key # common variant
    # Add other common variations if needed (e.g., singular/plural)

    readme_path = os.path.join(DOCS_DIR, config["readme_file"])
    base_github_url_for_kb = config["github_url"]
    
    # Create dummy README file if it doesn't exist for initial setup.
    if not os.path.exists(readme_path):
        dummy_content = f"# {service_name_key.replace('-', ' ').title()} Overview\n\nThis is a dummy README for {service_name_key}.\n\n## Alerts\nDetails about alerts for {service_name_key}.\n\n## Metrics\nDetails about metrics for {service_name_key}.\n\n## Troubleshooting\nCommon troubleshooting steps for {service_name_key}.\n\n## FAQs\nFrequently asked questions about {service_name_key}."
        with open(readme_path, "w") as f:
            f.write(dummy_content)
        logger.info(f"Created dummy README for: {service_name_key}")

    kb_instance = KnowledgeBaseCore(
        service_name=service_name_key,
        readme_path=readme_path,
        base_github_url=base_github_url_for_kb
    )
    loaded_knowledge_bases[service_name_key] = kb_instance
    logger.info(f"Loaded knowledge base for service: '{service_name_key}' from '{readme_path}'")

if not loaded_knowledge_bases:
    logger.warning("No knowledge bases were loaded. Check 'docs/' directory and .md files.")

@app.middleware
def log_middleware_events(body, logger, next):
    """
    Logs the incoming event body from Slack.
    The 'logger' object is provided by Slack Bolt.
    """
    logger.debug("--- Incoming Event Body (from middleware) ---")
    logger.debug(body)
    logger.debug("---------------------------------------------")
    next() # Pass control to the next middleware or event listener

@app.event("message")
def general_message_handler(message, say, logger):
    """
    Handles all incoming Slack messages, filtering for bot mentions
    or messages in the dedicated bot channel, and dispatches commands.
    """
    user_id = message["user"]
    channel_id = message["channel"]
    text_raw = message["text"]

    # Ignore messages from other bots to prevent infinite loops.
    if message.get("subtype") == "bot_message" or "bot_id" in message:
        logger.debug(f"Ignoring message from bot: {message.get('subtype') or message.get('bot_id')}")
        return

    # Ignore specific message subtypes like channel_join, channel_leave, etc.
    # Only process actual message content changes or new messages.
    if message.get("subtype") and message["subtype"] != "message_changed":
        logger.debug(f"Ignoring message with subtype: {message.get('subtype')} - {text_raw}")
        return

    # Dynamically get the bot's user ID to check for direct mentions.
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

    # Clean the text: remove the bot's mention if it was present.
    cleaned_text = re.sub(re.escape(f"<@{bot_user_id}>"), "", text_raw).strip() if bot_user_id else text_raw.strip()
    cleaned_text_lower = cleaned_text.lower()
    
    logger.info(f"Processing message: '{text_raw}' from <@{user_id}> in {channel_id}")
    logger.debug(f"Cleaned Text: '{cleaned_text}'")

    # --- Help Command Handling ---
    if cleaned_text_lower.startswith("help"):
        # `help` alone for general bot capabilities
        match_general_help = re.match(r"^(help)$", cleaned_text_lower)
        # `help <service-name>` for service-specific topics
        match_service_help = re.match(r"^(help)\s+(.+)$", cleaned_text_lower) # use .+ to capture full service query

        if match_general_help:
            logger.info("Received general help command.")
            kb_commands_list = "\n".join([
                f"• Ask about `{s.replace('-', ' ')}`: Type `{s.replace('-', ' ')} help` or just `{s.replace('-', ' ')}` for clickable topics. 📚"
                for s in loaded_knowledge_bases.keys()
            ])
            general_help_text = (
                f"👋 Hey <@{user_id}>! I'm your *Nettools Bot*, here to help. 🤖\n\n"
                f"I can:\n"
                f"{kb_commands_list}\n\n"
                f"What can I do for you? ✨"
            )
            blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": general_help_text}}]
            say(text="Nettools Bot Help", blocks=blocks)
        elif match_service_help:
            service_query = match_service_help.group(2).lower()
            
            # Fuzzy match the service query to actual service names
            matched_service_key = find_matching_service(service_query, loaded_knowledge_bases.keys(), normalized_service_names)

            if matched_service_key:
                logger.info(f"Received help for service: '{matched_service_key}' (original query: '{service_query}').")
                kb_instance = loaded_knowledge_bases[matched_service_key]
                blocks, fallback_text, color = kb_instance.get_help_blocks(user_id=user_id)
                say(text=fallback_text, blocks=blocks)
            else:
                available_services = ", ".join([f"`{s.replace('-', ' ')}`" for s in loaded_knowledge_bases.keys()])
                say(f"Sorry <@{user_id}>, I don't have information for service related to `{service_query}`. "
                    f"Available services are: {available_services}.")
        else:
            say(f"Sorry <@{user_id}>, I didn't understand that 'help' command. Try `help` or `help <service name>`.")

    # --- Dynamic Knowledge Base Commands (e.g., "log alerts alerts" or just "log alerts") ---
    else:
        # Attempt to find a service name match first
        detected_service_key = None
        remaining_query = cleaned_text_lower

        # Find the best matching service name from the input
        # Iterate through normalized service names to find a match that's at the beginning of the text
        best_match_score = 0
        best_match_length = 0
        potential_service_key = None

        for user_friendly_name, actual_service_key in normalized_service_names.items():
            if cleaned_text_lower.startswith(user_friendly_name):
                # Ensure it's a full word match or followed by space
                if len(cleaned_text_lower) == len(user_friendly_name) or (len(cleaned_text_lower) > len(user_friendly_name) and cleaned_text_lower[len(user_friendly_name)] == ' '):
                    # Use token_set_ratio for partial match, but also prioritize longer, more direct matches
                    score = fuzz.token_set_ratio(user_friendly_name, cleaned_text_lower[:len(user_friendly_name) + (1 if len(cleaned_text_lower) > len(user_friendly_name) else 0)])
                    if score > best_match_score and score >= 80: # A reasonable threshold for a match
                        best_match_score = score
                        best_match_length = len(user_friendly_name)
                        potential_service_key = actual_service_key
        
        if potential_service_key:
            detected_service_key = potential_service_key
            remaining_query = cleaned_text[best_match_length:].strip()
            if remaining_query.lower() == "help": # If they typed "service help", treat it as a general service query
                 remaining_query = "" # Clear the query to trigger help blocks
            logger.info(f"Detected service '{detected_service_key}' with remaining query: '{remaining_query}'")

        if detected_service_key:
            kb_instance = loaded_knowledge_bases[detected_service_key]
            
            # If no specific query after service name, show help with buttons
            if not remaining_query: 
                logger.info(f"Only service name '{detected_service_key}' provided or 'help'. Showing help with buttons.")
                blocks, fallback_text, color = kb_instance.get_help_blocks(user_id=user_id)
                say(text=fallback_text, blocks=blocks)
            else:
                logger.info(f"Processing query '{remaining_query}' for service: '{detected_service_key}'.")
                blocks, fallback_text, color = kb_instance.get_answer_blocks(
                    query=remaining_query,
                    user_id=user_id
                )
                say(text=fallback_text, blocks=blocks)
        else:
            logger.info(f"Unhandled message from <@{user_id}> in {channel_id}: '{text_raw}'")
            if is_direct_mention or channel_id == NETTOOLS_BOT_CHANNEL_ID:
                say(f"Sorry <@{user_id}>, I didn't understand that. You can try `help` to see what I can do or ask for a specific service like `log alerts alerts`.")

# Helper function for fuzzy matching service names
def find_matching_service(query, available_service_keys, normalized_service_names_map):
    """
    Fuzzy matches a user's query against known service names.
    Returns the actual service key (e.g., 'log-alerts') or None if no good match.
    """
    # Create a list of user-facing names to match against, linked to their actual keys
    choices = list(normalized_service_names_map.keys())
    
    # Use process.extractOne to get the best match and its score
    # scorer=fuzz.token_set_ratio is good for unordered words and partial matches
    # cutoff=75 means we only consider matches with a similarity score of 75 or higher
    best_match_tuple = process.extractOne(query, choices, scorer=fuzz.token_set_ratio, score_cutoff=75)
    
    if best_match_tuple:
        matched_user_friendly_name = best_match_tuple[0]
        return normalized_service_names_map[matched_user_friendly_name]
    return None

@app.action(re.compile(r"^([a-zA-Z0-9_-]+)_topic_query_button_.*"))
def handle_kb_button_click(ack, body, say, logger):
    """
    Handles clicks on dynamic knowledge base topic buttons.
    The regex matches action IDs like "log-alerts_topic_query_button_purpose".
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

    if service_name not in loaded_knowledge_bases:
        logger.error(f"Clicked service '{service_name}' not found in loaded knowledge bases.")
        say(channel=channel_id, text=f"Error: Information for '{service_name.replace('-', ' ')}' is not available.")
        return

    kb_instance = loaded_knowledge_bases[service_name]

    logger.info(f"User <@{user_id}> clicked {service_name} button for query: '{selected_query}' in channel {channel_id}")

    # Get the response blocks and fallback text from the KnowledgeBaseCore instance.
    blocks, fallback_text, color = kb_instance.process_button_query_blocks(
        selected_query=selected_query,
        user_id=user_id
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
