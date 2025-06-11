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

# --- Load Environment Variables ---
load_dotenv()
SLACK_BOT_TOKEN = os.environ.get("SLACK_BOT_TOKEN")
SLACK_APP_TOKEN = os.environ.get("SLACK_APP_TOKEN")
NETTOOLS_BOT_CHANNEL_ID = os.environ.get("NETTOOLS_BOT_CHANNEL_ID")

# --- Bot Initialization ---
app = App(token=SLACK_BOT_TOKEN)

# Initialize the reminder system with the Slack app client
services.reminder.initialize_reminder_system(app)

# --- Initialize Log Alerts Knowledge Base ---
LOG_ALERTS_README_PATH = os.path.join("docs", "log-alerts-README.md")
log_alerts_kb_instance = services.log_alerts.LogAlertsKnowledgeBase(LOG_ALERTS_README_PATH)

# --- Slack Event Handler for app_mention (to silence unhandled warnings) ---
@app.event("app_mention")
def handle_app_mention_events_redirect(event, say, logger): # Use 'event' as the payload name
    # 'event' here is the dictionary representing the app_mention event payload
    # It contains 'channel', 'user', 'text', etc.
    logger.info(f"Received app_mention event for redirect: {event}")
    
    # Ensure the 'event' payload itself is not None, which would be very unusual
    if event is None:
        logger.error("handle_app_mention_events_redirect received a None 'event' payload.")
        return

    # Pass the 'event' dictionary (which is the actual message payload for app_mention)
    # as the 'message' argument to handle_all_messages.
    handle_all_messages(message=event, say=say)


# --- Slack Event Handler: "message" event for all messages ---
@app.event("message")
def handle_all_messages(message, say):
    # CRITICAL: Add a check to ensure 'message' is a dictionary and not None
    if not isinstance(message, dict):
        print(f"ERROR: handle_all_messages received unexpected 'message' type: {type(message)}. Content: {message}")
        print("This often means the event payload was not a dictionary, or was None.")
        return

    channel_id = message["channel"]
    user_id = message["user"]
    text_raw = message["text"] # The raw text of the message

    print(f"\n--- DEBUG: Received message ---")
    print(f"Channel ID: {channel_id}")
    print(f"User ID: {user_id}")
    print(f"Raw Text: '{text_raw}'")
    print(f"Message Body (type {type(message)}): {message}") # Print type as well

    # Skip messages from bots to prevent loops
    if "bot_id" in message and message["bot_id"] is not None:
        print(f"DEBUG: Skipping message from bot_id: {message['bot_id']}")
        return

    # Get the bot's user ID dynamically to check for mentions
    try:
        bot_user_id = app.client.auth_test()["user_id"]
        bot_mention = f"<@{bot_user_id}>" # Fixed potential typo if it was user_user_id
        print(f"DEBUG: Bot User ID: {bot_user_id}, Bot Mention String: '{bot_mention}'")
    except Exception as e:
        print(f"Error getting bot user ID: {e}. Cannot determine mentions.")
        return # Cannot proceed if we can't get bot ID

    # Determine if the message is a direct mention or from the dedicated channel
    is_direct_mention = bot_mention in text_raw
    is_dedicated_channel = (channel_id == NETTOOLS_BOT_CHANNEL_ID)

    print(f"DEBUG: Is Direct Mention: {is_direct_mention}")
    print(f"DEBUG: Is Dedicated Channel ({NETTOOLS_BOT_CHANNEL_ID}): {is_dedicated_channel}")

    # If it's NOT the dedicated channel AND the bot was NOT directly mentioned, ignore the message.
    if not is_dedicated_channel and not is_direct_mention:
        print("DEBUG: Message not for bot (neither dedicated channel nor direct mention). Returning.")
        return

    # If it is the dedicated channel AND the message is just a mention without further text, ignore.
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
            print("DEBUG: Log-alerts help requested.")
            available_topics = ", ".join([f"`{title}`" for title in log_alerts_kb_instance.section_titles])
            say(f"Hey <@{user_id}>! 👋 I can tell you about the `log-alerts` service. "
                "You can ask me specific questions based on the following topics: 📚\n\n"
                f"{available_topics}\n\n"
                f"For example: `log-alerts What is its purpose?` or `log-alerts troubleshooting` ✨")
            return
        
        print(f"DEBUG: Log-alerts query: '{query}'")
        answer = log_alerts_kb_instance.get_answer_for_query(query)

        if answer:
            print("DEBUG: Answer found for log-alerts query.")
            if len(answer) > 3500:
                answer = answer[:3500] + "...\n\n_Answer truncated. Please check the full README for more._"
            say(f"Here's what I found about '{query}' in the `log-alerts` documentation, <@{user_id}>: \n\n"
                f"```\n{answer}\n```\n\n"
                f"Hope this helps! 🚀")
        else:
            print("DEBUG: No answer found for log-alerts query.")
            say(f"Hmm, <@{user_id}>, I couldn't find a relevant section for '{query}' in the `log-alerts` documentation. 😔\n"
                "Try rephrasing your question or ask about specific sections like: "
                f"{', '.join([f'`{title}`' for title in log_alerts_kb_instance.section_titles])}. \n\n"
                f"You can also just type `log-alerts` for a list of topics. 🤔")
    else:
        print("DEBUG: Unrecognized command.")
        if is_direct_mention or is_dedicated_channel:
            say(
                f"Sorry <@{user_id}>, I didn’t quite get that. "
                "I can help with reminders or tell you about `log-alerts`. "
                f"Type `remind help` or `log-alerts help` for more info. 🤖"
            )
        else:
            print("DEBUG: Unrecognized command, but not in dedicated channel or direct mention, so no response sent.")

    print(f"--- DEBUG: Finished processing message ---")

# --- Main Entrypoint ---
if __name__ == "__main__":
    if not SLACK_BOT_TOKEN or not SLACK_APP_TOKEN or not NETTOOLS_BOT_CHANNEL_ID:
        print("Error: SLACK_BOT_TOKEN, SLACK_APP_TOKEN, and NETTOOLS_BOT_CHANNEL_ID must be set in your .env file.")
        print("Please ensure your .env file is correctly configured.")
    else:
        print("Bot is running...")
        handler = SocketModeHandler(app, SLACK_APP_TOKEN)
        handler.start()
