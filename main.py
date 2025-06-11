import os
import re
import threading
import time
from datetime import datetime, timedelta
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from dotenv import load_dotenv

# --- Import modules from services package ---
import services.reminder
import services.log_alerts
import services.metrics_alerts_sm # <--- NEW Import

# --- Constants ---
# Moved to service-specific files

# --- Load Environment Variables ---
load_dotenv()
SLACK_BOT_TOKEN = os.environ.get("SLACK_BOT_TOKEN")
SLACK_APP_TOKEN = os.environ.get("SLACK_APP_TOKEN")
NETTOOLS_BOT_CHANNEL_ID = os.environ.get("NETTOOLS_BOT_CHANNEL_ID")

# --- DEBUG: Print the loaded channel ID at startup ---
print(f"DEBUG: Loaded NETTOOLS_BOT_CHANNEL_ID from .env: '{NETTOOLS_BOT_CHANNEL_ID}'")


# --- Bot Initialization ---
app = App(token=SLACK_BOT_TOKEN)

# Initialize the reminder system with the Slack app client
services.reminder.initialize_reminder_system(app)

# --- Initialize Log Alerts Knowledge Base ---
LOG_ALERTS_README_PATH = os.path.join("docs", "log-alerts-README.md")
log_alerts_kb_instance = services.log_alerts.LogAlertsKnowledgeBase(LOG_ALERTS_README_PATH)

# --- Initialize Metrics Alerts Self Monitoring Knowledge Base --- <--- NEW
METRICS_ALERTS_SM_README_PATH = os.path.join("docs", "metrics-alerts-sm-readme.md")
metrics_alerts_sm_kb_instance = services.metrics_alerts_sm.MetricsAlertsSmKnowledgeBase(METRICS_ALERTS_SM_README_PATH)


# --- Slack Event Handler for app_mention (to silence unhandled warnings) ---
@app.event("app_mention")
def handle_app_mention_events_redirect(event, say, logger):
    logger.info(f"Received app_mention event for redirect: {event}")
    if event is None:
        logger.error("handle_app_mention_events_redirect received a None 'event' payload.")
        return
    handle_all_messages(message=event, say=say)


# --- Slack Event Handler: "message" event for all messages ---
@app.event("message")
def handle_all_messages(message, say):
    if not isinstance(message, dict):
        print(f"ERROR: handle_all_messages received unexpected 'message' type: {type(message)}. Content: {message}")
        print("This often means the event payload was not a dictionary, or was None.")
        return

    channel_id = message["channel"]
    user_id = message["user"]
    text_raw = message["text"]

    print(f"\n--- DEBUG: Received message ---")
    print(f"Channel ID: {channel_id}")
    print(f"User ID: {user_id}")
    print(f"Raw Text: '{text_raw}'")
    print(f"Message Body (type {type(message)}): {message}")

    # --- DEBUG: Channel ID Comparison ---
    print(f"DEBUG: Incoming Message Channel ID from event: '{channel_id}'")
    print(f"DEBUG: Configured NETTOOLS_BOT_CHANNEL_ID from .env: '{NETTOOLS_BOT_CHANNEL_ID}'")
    print(f"DEBUG: Do the IDs match? {channel_id == NETTOOLS_BOT_CHANNEL_ID}")
    # --- END DEBUG ---

    # Skip messages from bots to prevent loops
    if "bot_id" in message and message["bot_id"] is not None:
        print(f"DEBUG: Skipping message from bot_id: {message['bot_id']}")
        return

    # Get the bot's user ID dynamically to check for mentions
    try:
        bot_user_id = app.client.auth_test()["user_id"]
        bot_mention = f"<@{bot_user_id}>"
        print(f"DEBUG: Bot User ID: {bot_user_id}, Bot Mention String: '{bot_mention}'")
    except Exception as e:
        print(f"Error getting bot user ID: {e}. Cannot determine mentions.")
        return

    # Determine if the message is a direct mention or from the dedicated channel
    is_direct_mention = bot_mention in text_raw
    is_dedicated_channel = (channel_id == NETTOOLS_BOT_CHANNEL_ID)

    print(f"DEBUG: Is Direct Mention: {is_direct_mention}")
    print(f"DEBUG: Is Dedicated Channel ({NETTOOLS_BOT_CHANNEL_ID}): {is_dedicated_channel}")

    # If it's NOT the dedicated channel AND the bot was NOT directly mentioned, ignore the message.
    if not is_dedicated_channel and not is_direct_mention:
        print("DEBUG: Message not for bot (neither dedicated channel nor direct mention). Returning.")
        return

    # If it is the dedicated channel AND the message is just a bot mention without further text, ignore.
    if is_dedicated_channel and text_raw.strip() == bot_mention:
        print("DEBUG: Message is just a bot mention in dedicated channel. Ignoring.")
        return

    print(f"DEBUG: Message passed initial filters. Processing...")

    # Clean the text: remove the bot's mention if it was present
    cleaned_text = re.sub(re.escape(bot_mention), "", text_raw).strip()
    cleaned_text_lower = cleaned_text.lower()
    print(f"DEBUG: Cleaned Text (lower): '{cleaned_text_lower}'")

    # --- Dispatch to specific modules based on command ---
    if cleaned_text_lower.startswith("remind"):
        print("DEBUG: Detected 'remind' command.")
        services.reminder.handle_reminder_command(
            text_after_mention=cleaned_text,
            user_id=user_id,
            channel_id=channel_id,
            say_function=say
        )
    elif cleaned_text_lower.startswith("log-alerts"):
        print("DEBUG: Detected 'log-alerts' command.")
        query = re.sub(r"^log-alerts\s*", "", cleaned_text, flags=re.IGNORECASE).strip()

        if not query or query.lower() == "help":
            print("DEBUG: Log-alerts help requested. Delegating to services.log_alerts.")
            blocks, fallback_text, color = services.log_alerts.get_log_alerts_help_blocks(
                user_id=user_id,
                section_titles=log_alerts_kb_instance.section_titles
            )
            response_blocks = [{"type": "divider"}] + blocks
            say(text=fallback_text, blocks=response_blocks, attachments=[{"color": color}]) 
            return
        
        print(f"DEBUG: Log-alerts query: '{query}'. Delegating to services.log_alerts.")
        blocks, fallback_text, color = services.log_alerts.get_log_alerts_answer_blocks(
            query=query,
            user_id=user_id,
            knowledge_base_instance=log_alerts_kb_instance
        )
        response_blocks = [{"type": "divider"}] + blocks
        say(text=fallback_text, blocks=response_blocks, attachments=[{"color": color}]) 
    # --- NEW: Metrics Alerts Self Monitoring Command ---
    elif cleaned_text_lower.startswith("metrics-alerts-sm"): # New command prefix
        print("DEBUG: Detected 'metrics-alerts-sm' command.")
        query = re.sub(r"^metrics-alerts-sm\s*", "", cleaned_text, flags=re.IGNORECASE).strip()

        if not query or query.lower() == "help":
            print("DEBUG: Metrics Alerts SM help requested. Delegating to services.metrics_alerts_sm.")
            blocks, fallback_text, color = services.metrics_alerts_sm.get_metrics_alerts_sm_help_blocks( # Call new service
                user_id=user_id,
                section_titles=metrics_alerts_sm_kb_instance.section_titles # Use new KB instance
            )
            response_blocks = [{"type": "divider"}] + blocks
            say(text=fallback_text, blocks=response_blocks, attachments=[{"color": color}]) 
            return
        
        print(f"DEBUG: Metrics Alerts SM query: '{query}'. Delegating to services.metrics_alerts_sm.")
        blocks, fallback_text, color = services.metrics_alerts_sm.get_metrics_alerts_sm_answer_blocks( # Call new service
            query=query,
            user_id=user_id,
            knowledge_base_instance=metrics_alerts_sm_kb_instance # Use new KB instance
        )
        response_blocks = [{"type": "divider"}] + blocks
        say(text=fallback_text, blocks=response_blocks, attachments=[{"color": color}]) 
    # --- END NEW ---
    else:
        print("DEBUG: Unrecognized command.")
        general_help_text = (
            f"👋 Hey <@{user_id}>! I'm your *Nettools Bot*, here to help. 🤖\n\n"
            f"I can:\n"
            f"• Set reminders: Type `remind help` to see commands. ⏰\n"
            f"• Give `log-alerts` info: Type `log-alerts help` for clickable topics. 📚\n" # Updated help
            f"• Give `metrics-alerts-sm` info: Type `metrics-alerts-sm help` for clickable topics. 📊\n\n" # New help
            f"What can I do for you? ✨"
        )
        general_help_blocks = [
            {"type": "divider"},
            {"type": "section", "text": {"type": "mrkdwn", "text": general_help_text}}
        ]
        say(text="Nettools Bot Help", blocks=general_help_blocks, attachments=[{"color": "#3AA3E3"}]) 

    print(f"--- DEBUG: Finished processing message ---")


# --- New Action Listener for Log Alerts Buttons ---
@app.action(re.compile(f"^{re.escape(services.log_alerts.LOG_ALERTS_BUTTON_ACTION_ID_BASE)}.*"))
def handle_log_alerts_button_click(ack, body, say, logger):
    ack() 

    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    
    selected_query = body["actions"][0]["value"] 

    logger.info(f"User <@{user_id}> clicked button for query: '{selected_query}' in channel {channel_id}")

    blocks, fallback_text, color = services.log_alerts.process_log_alerts_button_query_blocks(
        selected_query=selected_query,
        user_id=user_id,
        knowledge_base_instance=log_alerts_kb_instance
    )
    
    response_blocks = [{"type": "divider"}] + blocks
    say(channel=channel_id, text=fallback_text, blocks=response_blocks, attachments=[{"color": color}])


# --- NEW: Action Listener for Metrics Alerts Self Monitoring Buttons ---
@app.action(re.compile(f"^{re.escape(services.metrics_alerts_sm.METRICS_ALERTS_SM_BUTTON_ACTION_ID_BASE)}.*")) # New action ID regex
def handle_metrics_alerts_sm_button_click(ack, body, say, logger):
    ack() 

    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    
    selected_query = body["actions"][0]["value"] 

    logger.info(f"User <@{user_id}> clicked Metrics Alerts SM button for query: '{selected_query}' in channel {channel_id}")

    blocks, fallback_text, color = services.metrics_alerts_sm.process_metrics_alerts_sm_button_query_blocks( # Call new service
        selected_query=selected_query,
        user_id=user_id,
        knowledge_base_instance=metrics_alerts_sm_kb_instance # Use new KB instance
    )
    
    response_blocks = [{"type": "divider"}] + blocks
    say(channel=channel_id, text=fallback_text, blocks=response_blocks, attachments=[{"color": color}])
# --- END NEW ---


# --- Main Entrypoint ---
if __name__ == "__main__":
    if not SLACK_BOT_TOKEN or not SLACK_APP_TOKEN or not NETTOOLS_BOT_CHANNEL_ID:
        print("Error: SLACK_BOT_TOKEN, SLACK_APP_TOKEN, and NETTOOLS_BOT_CHANNEL_ID must be set in your .env file.")
        print("Please ensure your .env file is correctly configured.")
    else:
        print("Bot is running...")
        handler = SocketModeHandler(app, SLACK_APP_TOKEN)
        handler.start()
