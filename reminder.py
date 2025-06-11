import os
import re
import threading
import time
from datetime import datetime, timedelta
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from dotenv import load_dotenv
import dateparser
from dateutil.rrule import rrule, WEEKLY, DAILY, MONTHLY, HOURLY, MO, TU, WE, TH, FR, SA, SU

# --- Load Environment Variables ---
load_dotenv()
SLACK_BOT_TOKEN = os.environ.get("SLACK_BOT_TOKEN")
SLACK_APP_TOKEN = os.environ.get("SLACK_APP_TOKEN")

# --- Reminder Storage ---
# Stores tuples: (next_occurrence_datetime, target_id, message_text, recurrence_info, original_command_user_id)
# target_id can be a user_id or a channel_id
# recurrence_info: None for one-time, or a dict { "freq": rrule_freq, "interval": int, "byweekday": [], "byhour": int, "byminute": int }
reminders_queue = []
reminders_lock = threading.Lock()
user_last_reminder_details = {} 

# --- Bot Initialization ---
app = App(token=SLACK_BOT_TOKEN)

# --- Reminder Scheduling ---
def schedule_reminder(next_occurrence_time, target_id, message_text, recurrence_info=None, original_command_user_id=None):
    with reminders_lock:
        reminders_queue.append((next_occurrence_time, target_id, message_text, recurrence_info, original_command_user_id))
        reminders_queue.sort(key=lambda r: r[0])
        
        user_last_reminder_details[original_command_user_id] = (next_occurrence_time, target_id, message_text, recurrence_info)
    
    print(f"Scheduled: {next_occurrence_time} - Target: {target_id} - Msg: '{message_text}' - Recurrence: {recurrence_info} - By: {original_command_user_id}")

# --- Helper to calculate next recurring time ---
def calculate_next_recurrence(start_time, recurrence_info):
    if not recurrence_info or "freq" not in recurrence_info:
        return None

    freq = recurrence_info["freq"]
    interval = recurrence_info.get("interval", 1)
    byweekday = recurrence_info.get("byweekday")
    byhour = recurrence_info.get("byhour")
    byminute = recurrence_info.get("byminute")

    try:
        rule = rrule(
            freq=freq,
            interval=interval,
            dtstart=start_time,
            byweekday=byweekday,
            byhour=byhour,
            byminute=byminute
        )
        next_occurrence = rule.after(start_time)
        return next_occurrence
    except Exception as e:
        print(f"Error calculating next recurrence with rrule: {e}")
        return None

# --- Reminder Thread Worker ---
def reminder_worker():
    while True:
        now = datetime.now()
        with reminders_lock:
            reminders_due = [r for r in reminders_queue if r[0] <= now]
            for r in reminders_due:
                reminders_queue.remove(r)
                
                r_time, r_target_id, r_message_text, r_recurrence_info, r_original_user_id = r
                
                try:
                    if r_target_id.startswith('#'):
                        app.client.chat_postMessage(
                            channel=r_target_id,
                            text=f"🔔 Reminder: {r_message_text}"
                        )
                    else:
                         app.client.chat_postMessage(
                            channel=r_target_id,
                            text=f"🔔 <@{r_target_id}>, Reminder: {r_message_text}"
                        )
                    
                    print(f"Sent reminder to {r_target_id}: '{r_message_text}'")

                    if r_recurrence_info:
                        next_time = calculate_next_recurrence(r_time, r_recurrence_info)
                        if next_time:
                            schedule_reminder(next_time, r_target_id, r_message_text, r_recurrence_info, r_original_user_id)
                        else:
                            print(f"Warning: Could not calculate next recurrence for '{r_message_text}'")

                except Exception as e:
                    print(f"Error sending reminder to {r_target_id}: {e}")
        
        time.sleep(1)

threading.Thread(target=reminder_worker, daemon=True).start()
print("Reminder worker thread started.")

# --- Helper to parse date/time and extract remainder ---
def parse_datetime_and_extract_message(full_text_after_command):
    """
    Attempts to parse a datetime from the beginning of the string
    and returns the datetime object and the remaining text as the message.
    """
    time_phrase_patterns = [
        r"^(?:in\s+\d+\s+(?:sec|second|seconds|min|minute|minutes|hr|hour|hours|day|days|week|weeks|month|months)s?|tomorrow|today|next\s+(?:day|week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|on\s+\w+\s+\d{1,2}(?:st|nd|rd|th)?(?:\s+at\s+\d{1,2}(?::\d{2})?(?:am|pm)?)?|\d{1,2}(?::\d{2})?(?:am|pm)?(?:\s+tomorrow|\s+today|\s+on\s+\w+\s+\d{1,2}(?:st|nd|rd|th)?)?)",
        r"^(?:at\s+\d{1,2}(?::\d{2})?(?:am|pm)?)"
    ]

    for pattern in time_phrase_patterns:
        match = re.match(pattern, full_text_after_command, re.IGNORECASE)
        if match:
            time_phrase = match.group(0).strip()
            parsed_dt = dateparser.parse(
                time_phrase,
                settings={'PREFER_DATES_FROM': 'future', 'RELATIVE_BASE': datetime.now()}
            )
            if parsed_dt:
                message_content = full_text_after_command[len(time_phrase):].strip()
                message_content = re.sub(r"^(?:to|about|that)\s*", "", message_content).strip()
                return parsed_dt, message_content
    
    parsed_dt = dateparser.parse(
        full_text_after_command,
        settings={'PREFER_DATES_FROM': 'future', 'RELATIVE_BASE': datetime.now()}
    )
    if parsed_dt:
        message_content = re.sub(r"^(?:to|about|that)\s*", "", full_text_after_command).strip()
        return parsed_dt, message_content
    
    return None, None

# --- Help Message for @nettools_bot ---
def get_at_bot_reminder_help_message(user_id):
    return f"""
Hi <@{user_id}>, here's how you can set reminders with me (`@nettools_bot`):

**One-time reminders:**
• `@nettools_bot remind me in 5 min to check Jenkins`
• `@nettools_bot remind me tomorrow at 10am to deploy update`
• `@nettools_bot remind #dev-ops on June 1st to review pipeline`
• `@nettools_bot remind me tomorrow 9pm vuln issues`

**Recurring reminders:**
• `@nettools_bot remind me every day at 8am to check dashboard`
• `@nettools_bot remind #team-alpha every Monday at 9am to "Update project status"`
• `@nettools_bot remind me every Thursday to file expense reports`

**Manage reminders:**
• `@nettools_bot remind me snooze for 2 hours` (snoozes your last reminder)
• `@nettools_bot remind me snooze until tomorrow morning`
• `@nettools_bot remind list` (shows your active reminders)
• `@nettools_bot remind cancel all` (cancels all your reminders)
• `@nettools_bot remind cancel "check Jenkins"` (cancels specific reminder by message)
"""

# --- Slack Event Handler: @app_mention ---
@app.event("app_mention")
def handle_mention_events(event, say):
    user_text_raw = event["text"]
    channel_id = event["channel"]
    user_id = event["user"]

    print(f"Received mention from {user_id} in channel {channel_id}: {user_text_raw}")

    cleaned_text = re.sub(r"<@[^>]+>", "", user_text_raw).strip().lower()

    if cleaned_text.startswith("remind"):
        text_after_remind_prefix = re.sub(r"^(remind me|remind)\s*", "", cleaned_text).strip()

        # --- Cancel Command ---
        cancel_match = re.match(r"cancel\s+(.+)", text_after_remind_prefix)
        if cancel_match:
            cancel_argument = cancel_match.group(1).strip()
            
            with reminders_lock:
                reminders_to_remove = []
                if cancel_argument == "all":
                    # Find all reminders created by this user
                    for i, r in enumerate(reminders_queue):
                        if r[4] == user_id: # r[4] is original_command_user_id
                            reminders_to_remove.append(r)
                    if reminders_to_remove:
                        for r_item in reminders_to_remove:
                            reminders_queue.remove(r_item)
                        say(f"Okay <@{user_id}>, I've cancelled all your reminders.")
                    else:
                        say(f"<@{user_id}>, you don't have any active reminders to cancel.")
                else:
                    # Cancel specific reminder by message content
                    # We'll try to find the *first* reminder that matches the message
                    # This is simple, but a more robust system might list by number, etc.
                    target_message_to_cancel = cancel_argument.strip('"').strip("'").lower() # Remove quotes
                    found_and_removed = False
                    for i, r in enumerate(reminders_queue):
                        # Match by user and message content
                        if r[4] == user_id and r[2].lower() == target_message_to_cancel: # r[2] is message_text
                            reminders_queue.pop(i) # Remove it by index
                            found_and_removed = True
                            break # Remove only the first match for simplicity
                    
                    if found_and_removed:
                        say(f"Okay <@{user_id}>, I've cancelled your reminder for '{target_message_to_cancel}'.")
                    else:
                        say(f"Sorry <@{user_id}>, I couldn't find a reminder matching '{target_message_to_cancel}' for you.")
            return

        # --- Snooze Command ---
        snooze_match = re.match(r"snooze (?:for|until) (.+)", text_after_remind_prefix)
        if snooze_match:
            snooze_duration_text = snooze_match.group(1).strip()
            snooze_time = dateparser.parse(snooze_duration_text, settings={'PREFER_DATES_FROM': 'future', 'RELATIVE_BASE': datetime.now()})
            
            if user_id in user_last_reminder_details:
                if snooze_time:
                    last_rem_time, last_rem_target_id, last_rem_message, last_rem_recurrence_info = user_last_reminder_details[user_id]
                    schedule_reminder(snooze_time, last_rem_target_id, last_rem_message, last_rem_recurrence_info, user_id)
                    say(f"Snoozed your reminder to {snooze_time.strftime('%Y-%m-%d %H:%M:%S')}, <@{user_id}>.")
                else:
                    say(f"Sorry <@{user_id}>, I couldn't understand the snooze time: '{snooze_duration_text}'.\n"
                        f"Please try: `@nettools_bot remind me snooze for 2 hours` or `@nettools_bot remind me snooze until tomorrow morning`.")
            else:
                say(f"Sorry <@{user_id}>, I don't have a recent reminder for you to snooze.")
            return

        # --- List Reminders ---
        if text_after_remind_prefix == "list":
            with reminders_lock:
                user_specific_reminders = [
                    r for r in reminders_queue
                    if r[1] == user_id or (len(r) > 4 and r[4] == user_id)
                ]
            
            if user_specific_reminders:
                message = "Your upcoming reminders:\n" + "\n".join([
                    f"• {r[0].strftime('%Y-%m-%d %H:%M:%S')} - {'to ' + r[1] if r[1].startswith('#') else 'me'} - '{r[2]}' "
                    f"{'(recurring)' if r[3] else ''}" for r in user_specific_reminders
                ])
                say(message)
            else:
                say(f"You don't have any upcoming reminders, <@{user_id}>.")
            return
        
        # --- Recurring Reminder ---
        every_pattern_match = re.search(r"(every\s+(?:day|week|month|hour|mon|tue|wed|thu|fri|sat|sun)(?:\s+at\s+\d{1,2}(?::\d{2})?(?:am|pm)?)?)", text_after_remind_prefix)

        if every_pattern_match:
            recurrence_phrase = every_pattern_match.group(1).strip()
            temp_text_without_recurrence = text_after_remind_prefix.replace(recurrence_phrase, "").strip()

            target_match = re.match(r"^(me|#[\w-]+)\s*", temp_text_without_recurrence)
            target_id_for_recurrence = user_id
            message_for_recurrence = temp_text_without_recurrence
            
            if target_match:
                target_str = target_match.group(1)
                if target_str.startswith('#'):
                    target_id_for_recurrence = target_str
                message_for_recurrence = temp_text_without_recurrence[target_match.end():].strip()
            
            message_for_recurrence = re.sub(r"^(?:to|about|that)\s*", "", message_for_recurrence).strip()
            if not message_for_recurrence:
                say(f"Sorry <@{user_id}>, I need a message for your recurring reminder. " + get_at_bot_reminder_help_message(user_id))
                return

            recurrence_info = {}
            parsed_recurrence_time = dateparser.parse(
                recurrence_phrase,
                settings={'PREFER_DATES_FROM': 'future', 'RELATIVE_BASE': datetime.now()}
            )
            
            base_time_for_rrule = datetime.now().replace(second=0, microsecond=0)
            
            if parsed_recurrence_time:
                base_time_for_rrule = base_time_for_rrule.replace(
                    hour=parsed_recurrence_time.hour,
                    minute=parsed_recurrence_time.minute
                )
            
            if "day" in recurrence_phrase:
                recurrence_info["freq"] = DAILY
            elif "week" in recurrence_phrase:
                recurrence_info["freq"] = WEEKLY
            elif "month" in recurrence_phrase:
                recurrence_info["freq"] = MONTHLY
            elif "hour" in recurrence_phrase:
                recurrence_info["freq"] = HOURLY
            
            byweekday_map = {
                "mon": MO, "monday": MO, "tue": TU, "tuesday": TU, "wed": WE, "wednesday": WE,
                "thu": TH, "thursday": TH, "fri": FR, "friday": FR, "sat": SA, "saturday": SA,
                "sun": SU, "sunday": SU
            }
            found_byweekday = []
            for day_str, rrule_day in byweekday_map.items():
                if day_str in recurrence_phrase:
                    found_byweekday.append(rrule_day)
            
            if found_byweekday:
                recurrence_info["byweekday"] = found_byweekday
                recurrence_info["freq"] = WEEKLY
            
            if "freq" not in recurrence_info:
                 recurrence_info["freq"] = DAILY 
            
            if parsed_recurrence_time:
                recurrence_info["byhour"] = parsed_recurrence_time.hour
                recurrence_info["byminute"] = parsed_recurrence_time.minute
            
            try:
                first_occurrence_rule = rrule(
                    freq=recurrence_info["freq"],
                    interval=recurrence_info.get("interval", 1),
                    dtstart=base_time_for_rrule,
                    byweekday=recurrence_info.get("byweekday"),
                    byhour=recurrence_info.get("byhour"),
                    byminute=recurrence_info.get("byminute")
                )
                first_occurrence = first_occurrence_rule.after(datetime.now()) 

                if first_occurrence:
                    schedule_reminder(first_occurrence, target_id_for_recurrence, message_for_recurrence, recurrence_info, user_id)
                    say(f"✅ Recurring reminder set for {first_occurrence.strftime('%Y-%m-%d %H:%M:%S')} {'to ' + target_id_for_recurrence if target_id_for_recurrence.startswith('#') else 'for you'}: '{message_for_recurrence}' (repeats {recurrence_phrase}).")
                else:
                    say(f"Sorry <@{user_id}>, I couldn't figure out the first occurrence for that recurring reminder. " + get_at_bot_reminder_help_message(user_id))
            except Exception as e:
                print(f"Error setting recurring reminder: {e}")
                say(f"Sorry <@{user_id}>, I had trouble setting that recurring reminder. Error: {e}. " + get_at_bot_reminder_help_message(user_id))
            return
        
        # --- One-Time Reminder (fallback if not snooze, list, or recurring) ---
        target_match = re.match(r"^(me|#[\w-]+)\s*", text_after_remind_prefix)
        
        target_id_for_one_time = user_id
        text_for_datetime_and_message = text_after_remind_prefix
        
        if target_match:
            target_str = target_match.group(1)
            if target_str.startswith('#'):
                target_id_for_one_time = target_str
            text_for_datetime_and_message = text_after_remind_prefix[target_match.end():].strip()
        
        when_dt, message_content = parse_datetime_and_extract_message(text_for_datetime_and_message)
        
        if when_dt:
            if not message_content:
                message_content = "your requested reminder"

            schedule_reminder(when_dt, target_id_for_one_time, message_content, None, user_id)
            say(f"✅ Got it <@{user_id}>. I’ll remind {'you' if target_id_for_one_time == user_id else target_id_for_one_time} to '{message_content}' at {when_dt.strftime('%Y-%m-%d %H:%M:%S')}.")
            return
        else:
            say(get_at_bot_reminder_help_message(user_id))
            return

    # --- Your existing wiki search logic or other general commands ---
    if "jenkins" in cleaned_text:
        say("This is where the Jenkins wiki info would be.")
    elif "nomad" in cleaned_text:
        say("This is where the Nomad wiki info would be.")
    else:
        say(
            f"Sorry <@{user_id}>, I didn’t quite get that. "
            "I can help with Jenkins or Nomad info, or set a reminder for you. "
            f"Type `@nettools_bot remind help` to see reminder commands."
        )


# --- Main Entrypoint ---
if __name__ == "__main__":
    if not SLACK_BOT_TOKEN or not SLACK_APP_TOKEN:
        print("Error: SLACK_BOT_TOKEN and SLACK_APP_TOKEN must be set in your .env file.")
        print("Please ensure your .env file is correctly configured.")
    else:
        print("Bot is running...")
        handler = SocketModeHandler(app, SLACK_APP_TOKEN)
        handler.start()
