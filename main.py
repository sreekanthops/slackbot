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

# --- Constants ---
LOG_ALERTS_WIKI_BASE_URL = "https://github.ibm.com/nettools/log-alerts/blob/develop/README.md"
# Define a BASE action_id for your log-alerts topic buttons
# Each button will have a unique action_id like "log_alerts_topic_query_button_purpose"
LOG_ALERTS_BUTTON_ACTION_ID_BASE = "log_alerts_topic_query_button"

# --- Helper function to slugify text for GitHub anchors (still useful for general wiki link) ---
def slugify(text):
    """
    Converts text into a URL-friendly slug.
    Example: "What is its Purpose?" -> "what-is-its-purpose"
    """
    text = text.lower()
    text = re.sub(r'[^a-z0-9\s-]', '', text)
    text = re.sub(r'[\s-]+', '-', text).strip('-')
    return text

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
            print("DEBUG: Log-alerts help requested. Displaying interactive buttons.")
            
            # Build buttons for each topic, ensuring unique action_ids
            topic_buttons = []
            for title in log_alerts_kb_instance.section_titles:
                # Append a unique identifier to the action_id for each button
                unique_action_id = f"{LOG_ALERTS_BUTTON_ACTION_ID_BASE}_{slugify(title)}"
                topic_buttons.append(
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": title, "emoji": True},
                        "style": "primary",
                        "value": title, # The value sent when the button is clicked
                        "action_id": unique_action_id # Each button in the same message needs a unique action_id
                    }
                )

            # Construct the Block Kit message
            # Provide a fallback 'text' argument for accessibility and notifications
            blocks = [
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"🌟 Hey <@{user_id}>! I'm your dedicated Log Alerts knowledge base. 📚 I can help you understand the `log-alerts` service.\n\n"
                                f"Click on a topic below to get instant information:"
                    }
                },
                {
                    "type": "actions",
                    "block_id": "log_alerts_topic_buttons_block",
                    "elements": topic_buttons
                },
                {
                    "type": "context",
                    "elements": [
                        {
                            "type": "mrkdwn",
                            "text": f"💡 Or, explore the full documentation: 🔗 *Log Alerts Wiki:* <{LOG_ALERTS_WIKI_BASE_URL}|README on GitHub>"
                        }
                    ]
                }
            ]
            say(
                text="Log Alerts Help - Click a topic below or visit the wiki.", # Fallback text
                blocks=blocks
            )
            return
        
        print(f"DEBUG: Log-alerts query: '{query}'")
        answer = log_alerts_kb_instance.get_answer_for_query(query)

        if answer:
            print("DEBUG: Answer found for log-alerts query.")
            if len(answer) > 3500:
                answer = answer[:3500] + "...\n\n_Answer truncated. Please check the full README for more._"
            say(
                f"🔎 Here's what I found about '{query}' in the `log-alerts` documentation, <@{user_id}>: \n\n"
                f"```\n{answer}\n```\n\n"
                f"Hope this insightful information helps you out! 😊"
            )
        else:
            print("DEBUG: No answer found for log-alerts query.")
            say(
                f"🤔 Hmm, <@{user_id}>, I couldn't find a relevant section for '{query}'. "
                "My apologies for not finding a perfect match! 😔\n\n"
                f"Perhaps try rephrasing your question or ask about specific sections like: "
                f"{', '.join([f'`{title}`' for title in log_alerts_kb_instance.section_titles])}. \n\n"
                f"You can also just type `log-alerts` for a list of all available topics. \n"
                f"🔗 *Full Documentation:* <{LOG_ALERTS_WIKI_BASE_URL}|Log Alerts README>\n\n"
                f"Please try another topic or query! 💡"
            )
    else:
        print("DEBUG: Unrecognized command.")
        if is_direct_mention or is_dedicated_channel:
            say(
                f"👋 Hello <@{user_id}>! I'm your helpful Nettools Bot. "
                "I specialize in two main areas: reminders and `log-alerts` knowledge. 🤖\n\n"
                "To get started, try:\n"
                "• `remind help` for reminder commands ⏰\n"
                "• `log-alerts help` to get interactive options for documentation queries 📚\n\n"
                "I'm here to assist you efficiently! ✨"
            )
        else:
            print("DEBUG: Unrecognized command, but not in dedicated channel or direct mention, so no response sent.")

    print(f"--- DEBUG: Finished processing message ---")


# --- New Action Listener for Log Alerts Buttons ---
# The @app.action decorator listens for any action_id starting with LOG_ALERTS_BUTTON_ACTION_ID_BASE
# This allows us to have unique action_ids for each button, but still catch them all with one listener.
@app.action(re.compile(f"^{re.escape(LOG_ALERTS_BUTTON_ACTION_ID_BASE)}.*"))
def handle_log_alerts_button_click(ack, body, say, logger):
    # Acknowledge the action immediately to prevent Slack from showing "App is thinking..."
    ack() 

    user_id = body["user"]["id"]
    channel_id = body["channel"]["id"]
    
    # Extract the value from the clicked button
    selected_query = body["actions"][0]["value"] 

    logger.info(f"User <@{user_id}> clicked button for query: '{selected_query}' in channel {channel_id}")

    # Now, process this as if the user typed 'log-alerts selected_query'
    answer = log_alerts_kb_instance.get_answer_for_query(selected_query)

    if answer:
        if len(answer) > 3500:
            answer = answer[:3500] + "...\n\n_Answer truncated. Please check the full README for more._"
        
        # Respond in the same channel where the button was clicked
        say(
            channel=channel_id,
            text=f"🔎 Here's what I found about '{selected_query}' in the `log-alerts` documentation, <@{user_id}>: \n\n"
                 f"```\n{answer}\n```\n\n"
                 f"Hope this insightful information helps you out! 😊"
        )
    else:
        say(
            channel=channel_id,
            text=f"🤔 Hmm, <@{user_id}>, I couldn't find a relevant section for '{selected_query}'. "
                 "My apologies for not finding a perfect match! 😔\n"
                 f"🔗 *Full Documentation:* <{LOG_ALERTS_WIKI_BASE_URL}|Log Alerts README>\n\n"
                 f"Please try another topic or query! 💡"
        )


# --- Main Entrypoint ---
if __name__ == "__main__":
    if not SLACK_BOT_TOKEN or not SLACK_APP_TOKEN or not NETTOOLS_BOT_CHANNEL_ID:
        print("Error: SLACK_BOT_TOKEN, SLACK_APP_TOKEN, and NETTOOLS_BOT_CHANNEL_ID must be set in your .env file.")
        print("Please ensure your .env file is correctly configured.")
    else:
        print("Bot is running...")
        handler = SocketModeHandler(app, SLACK_APP_TOKEN)
        handler.start()
