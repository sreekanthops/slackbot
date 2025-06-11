import os
import re
import threading
import time
from datetime import datetime

from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from dotenv import load_dotenv
import dateparser

load_dotenv()

app = App(token=os.getenv("SLACK_BOT_TOKEN"))
reminders = []

# --- Reminder Parser ---
def parse_reminder(text, user):
    text = text.lower().strip()

    # Who to remind (default: me)
    target = "me"

    # Recurrence
    recurring_match = re.search(r'every ([a-z]+(?:day)?(?: at \d{1,2}(?::\d{2})?(?:am|pm)?)?)', text)
    recurring = recurring_match.group(1) if recurring_match else None

    # Parse time
    parsed_time = dateparser.parse(text, settings={'PREFER_DATES_FROM': 'future'})

    # Extract message to remind about
    msg_match = re.search(r'remind(?: \w+)?(?: to| in| at)? (.+)', text)
    message = msg_match.group(1).strip() if msg_match else "Reminder"

    return {
        "user": user,
        "target": target,
        "recurring": recurring,
        "time": parsed_time,
        "message": message
    }

# --- Reminder Checker ---
def reminder_thread():
    while True:
        now = datetime.now()
        for r in reminders[:]:
            if r["time"] and now >= r["time"]:
                app.client.chat_postMessage(
                    channel=r["user"],
                    text=f"🔔 *Reminder*: {r['message']}"
                )
                if r["recurring"]:
                    next_time = dateparser.parse(f"next {r['recurring']}")
                    if next_time:
                        r["time"] = next_time
                    else:
                        reminders.remove(r)
                else:
                    reminders.remove(r)
        time.sleep(10)

threading.Thread(target=reminder_thread, daemon=True).start()

# --- Listen to all messages ---
@app.event("message")
def handle_message_events(body, logger, say):
    text = body.get("event", {}).get("text", "")
    user = body.get("event", {}).get("user", "")
    channel_type = body.get("event", {}).get("channel_type", "")

    if not text.lower().startswith("remind"):
        return  # ignore unrelated messages

    parsed = parse_reminder(text, user)

    if not parsed["time"]:
        say("⚠️ Sorry, I couldn’t understand that. Try:\n"
            "`remind me in 10 minutes check Jenkins`\n"
            "`remind me every Monday at 9am to restart service`")
        return

    reminders.append(parsed)
    say(f"✅ Okay! I’ll remind you to: *{parsed['message']}* at {parsed['time'].strftime('%Y-%m-%d %H:%M:%S')}" +
        (f" and then every {parsed['recurring']}" if parsed['recurring'] else ""))

# --- Start Bot ---
if __name__ == "__main__":
    SocketModeHandler(app, os.getenv("SLACK_APP_TOKEN")).start()

