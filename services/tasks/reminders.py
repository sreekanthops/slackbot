import re
import threading
import time
from datetime import datetime
import dateparser
from dateutil.rrule import rrule, WEEKLY, DAILY, MONTHLY, HOURLY, MO, TU, WE, TH, FR, SA, SU
import logging

logger = logging.getLogger(__name__)

# --- Global State for Reminders (only within this module) ---
reminders_queue = []  # (next_occurrence_datetime, target_id, message_text, recurrence_info, original_command_user_id)
reminders_lock = threading.Lock()
user_last_reminder_details = {} # Stores last reminder details for snooze functionality
slack_app_client = None # Will be initialized by main.py

# --- Initialization Function for this module ---
def initialize_reminder_system(app_instance):
    global slack_app_client # Declare global to modify the module-level variable
    slack_app_client = app_instance.client # Get the underlying WebClient
    logger.info("Slack app client assigned to reminder module.")

    # Start the reminder worker thread when the system is initialized
    threading.Thread(target=reminder_worker, daemon=True).start()
    logger.info("Reminder worker thread started from services/tasks/reminders.py.")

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
        logger.error(f"Error calculating next recurrence with rrule: {e}")
        return None

# --- Reminder Scheduling ---
def schedule_reminder(next_occurrence_time, target_id, message_text, recurrence_info=None, original_command_user_id=None):
    with reminders_lock:
        reminders_queue.append((next_occurrence_time, target_id, message_text, recurrence_info, original_command_user_id))
        reminders_queue.sort(key=lambda r: r[0])

        user_last_reminder_details[original_command_user_id] = (next_occurrence_time, target_id, message_text, recurrence_info)

    logger.info(f"Scheduled: {next_occurrence_time} - Target: {target_id} - Msg: '{message_text}' - Recurrence: {recurrence_info} - By: {original_command_user_id}")

# --- Reminder Thread Worker ---
def reminder_worker():
    while slack_app_client is None:
        logger.info("Reminder worker: Waiting for Slack app client to be initialized...")
        time.sleep(1)

    while True:
        now = datetime.now()
        reminders_due = []
        with reminders_lock:
            reminders_due = [r for r in reminders_queue if r[0] <= now]
            for r in reminders_due:
                reminders_queue.remove(r)

        for r in reminders_due:
            r_time, r_target_id, r_message_text, r_recurrence_info, r_original_user_id = r

            try:
                if r_target_id.startswith('#'):
                    slack_app_client.chat_postMessage(
                        channel=r_target_id,
                        text=f"🔔 Reminder: {r_message_text}"
                    )
                else:
                     slack_app_client.chat_postMessage(
                        channel=r_target_id,
                        text=f"🔔 <@{r_target_id}>, Reminder: {r_message_text}"
                    )

                logger.info(f"Sent reminder to {r_target_id}: '{r_message_text}'")

                if r_recurrence_info:
                    next_time = calculate_next_recurrence(r_time, r_recurrence_info)
                    if next_time:
                        schedule_reminder(next_time, r_target_id, r_message_text, r_recurrence_info, r_original_user_id)
                    else:
                        logger.warning(f"Warning: Could not calculate next recurrence for '{r_message_text}'")

            except Exception as e:
                logger.error(f"Error sending reminder to {r_target_id}: {e}")

        time.sleep(1)

# --- Help Message (defined here as it's module-specific) ---
def get_reminder_help_message(user_id):
    return f"""
Hi <@{user_id}>, here's how you can set reminders with me (`@nettools_bot`):

**One-time reminders (use 'to' or quotes for the message):**
• `remind me in 5 minutes to check Jenkins`
• `remind me tomorrow at 10am to deploy update`
• `remind #dev-ops on June 1st to review pipeline`
• `remind me tomorrow 9pm to follow up on vuln issues`
• `remind me next Tuesday at 2pm **"about the project sync"`** (using quotes for the message)

**Recurring reminders (use 'to' or quotes for the message):**
• `remind me every day at 8am to check dashboard`
• `remind #team-alpha every Monday at 9am to "Update project status"`
• `remind me every Thursday to file expense reports`
• `remind me every hour to check metrics`

**Manage reminders:**
• `remind me snooze for 2 hours` (snoozes your last reminder)
• `remind me snooze until tomorrow morning`
• `remind list` (shows your active reminders)
• `remind cancel all` (cances all your reminders)
• `remind cancel "check Jenkins"` (cancels specific reminder by message)
"""

# --- Main Reminder Command Handler ---
def handle_reminder_command(text_after_mention, user_id, channel_id, say_function):
    text_after_remind_prefix = re.sub(r"^remind\s*", "", text_after_mention, flags=re.IGNORECASE).strip()
    text_to_parse = text_after_remind_prefix.lower()

    # --- Cancel Command ---
    cancel_match = re.match(r"cancel\s+(.+)", text_to_parse)
    if cancel_match:
        cancel_argument = cancel_match.group(1).strip()

        with reminders_lock:
            reminders_to_remove = []
            if cancel_argument == "all":
                for r in reminders_queue:
                    if r[4] == user_id:
                        reminders_to_remove.append(r)
                if reminders_to_remove:
                    for r_item in reminders_to_remove:
                        reminders_queue.remove(r_item)
                    say_function(f"Okay <@{user_id}>, I've cancelled all your reminders. 👋")
                else:
                    say_function(f"<@{user_id}>, you don't have any active reminders to cancel. 🤔")
            else:
                target_message_to_cancel = cancel_argument.strip('"').strip("'").lower()
                found_and_removed = False
                for i in reversed(range(len(reminders_queue))):
                    r = reminders_queue[i]
                    if r[4] == user_id and r[2].lower() == target_message_to_cancel:
                        reminders_queue.pop(i)
                        found_and_removed = True
                        break

                if found_and_removed:
                    say_function(f"Okay <@{user_id}>, I've cancelled your reminder for '{target_message_to_cancel}'. ✅")
                else:
                    say_function(f"Sorry <@{user_id}>, I couldn't find a reminder matching '{target_message_to_cancel}' for you. 😔")
        return

    # --- Snooze Command ---
    snooze_match = re.match(r"snooze (?:for|until) (.+)", text_to_parse)
    if snooze_match:
        snooze_duration_text = snooze_match.group(1).strip()
        snooze_time = dateparser.parse(snooze_duration_text, settings={'PREFER_DATES_FROM': 'future', 'RELATIVE_BASE': datetime.now()})

        if user_id in user_last_reminder_details:
            if snooze_time:
                last_rem_time, last_rem_target_id, last_rem_message, last_rem_recurrence_info = user_last_reminder_details[user_id]
                schedule_reminder(snooze_time, last_rem_target_id, last_rem_message, last_rem_recurrence_info, user_id)
                say_function(f"Snoozed your reminder to {snooze_time.strftime('%Y-%m-%d %H:%M:%S')}, <@{user_id}>. 😴")
            else:
                say_function(f"Sorry <@{user_id}>, I couldn't understand the snooze time: '{snooze_duration_text}'.\n"
                             f"Please try: `remind me snooze for 2 hours` or `remind me snooze until tomorrow morning`. ⏰")
        else:
            say_function(f"Sorry <@{user_id}>, I don't have a recent reminder for you to snooze. First, set a reminder! 😉")
        return

    # --- List Reminders ---
    if text_to_parse == "list":
        with reminders_lock:
            user_specific_reminders = [
                r for r in reminders_queue
                if r[4] == user_id
            ]

        if user_specific_reminders:
            message = "Your upcoming reminders: 📝\n" + "\n".join([
                f"• {r[0].strftime('%Y-%m-%d %H:%M:%S')} - {'to ' + r[1] if r[1].startswith('#') else 'for you'} - '{r[2]}' "
                f"{'(recurring)' if r[3] else ''}" for r in user_specific_reminders
            ])
            say_function(message)
        else:
            say_function(f"You don't have any upcoming reminders, <@{user_id}>. 🎉")
        return

    # --- Recurring Reminder ---
    recurring_pattern = re.search(
        r"^(me|#[\w-]+)?\s*(every\s+(?:\d+\s+)?(?:day|week|month|hour|min|minute|sec|second|mon|tue|wed|thu|fri|sat|sun)(?:\s+at\s+\d{1,2}(?::\d{2})?(?:am|pm)?)?)\s+(?:to|about|that|\"|\')(.+)(?:[\"|\']$)?",
        text_after_remind_prefix,
        flags=re.IGNORECASE
    )

    if recurring_pattern:
        target_str = recurring_pattern.group(1) if recurring_pattern.group(1) else "me"
        recurrence_phrase = recurring_pattern.group(2).strip()
        message_content = recurring_pattern.group(3).strip()

        target_id_for_recurrence = user_id if target_str.lower() == "me" else target_str

        message_content = message_content.strip('"').strip("'").strip()

        if not message_content:
            say_function(f"Sorry <@{user_id}>, I need a message for your recurring reminder. " + get_reminder_help_message(user_id))
            return

        recurrence_info = {}
        parsed_recurrence_time = dateparser.parse(
            recurrence_phrase,
            settings={'PREFER_DATES_FROM': 'future', 'RELATIVE_BASE': datetime.now()}
        )

        base_time_for_rrule = datetime.now().replace(second=0, microsecond=0)

        if parsed_recurrence_time and parsed_recurrence_time.hour is not None and parsed_recurrence_time.minute is not None:
            recurrence_info["byhour"] = parsed_recurrence_time.hour
            recurrence_info["byminute"] = parsed_recurrence_time.minute
            base_time_for_rrule = base_time_for_rrule.replace(
                hour=parsed_recurrence_time.hour,
                minute=parsed_recurrence_time.minute
            )

        interval_match = re.search(r'every\s+(\d+)\s+', recurrence_phrase, re.IGNORECASE)
        interval = int(interval_match.group(1)) if interval_match else 1
        recurrence_info["interval"] = interval

        if "day" in recurrence_phrase:
            recurrence_info["freq"] = DAILY
        elif "week" in recurrence_phrase:
            recurrence_info["freq"] = WEEKLY
        elif "month" in recurrence_phrase:
            recurrence_info["freq"] = MONTHLY
        elif "hour" in recurrence_phrase:
            recurrence_info["freq"] = HOURLY
        elif "min" in recurrence_phrase or "minute" in recurrence_phrase or "sec" in recurrence_phrase or "second" in recurrence_phrase:
            say_function(f"Sorry <@{user_id}>, I currently support recurring reminders for `every day`, `week`, `month`, `hour`, or specific days (e.g., `every Monday`). \n"
                         f"I cannot set recurring reminders for arbitrary minute/second intervals like '{recurrence_phrase}' directly with `rrule` based patterns right now. " + get_reminder_help_message(user_id))
            return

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
                schedule_reminder(first_occurrence, target_id_for_recurrence, message_content, recurrence_info, user_id)
                say_function(f"✅ Recurring reminder set for {first_occurrence.strftime('%Y-%m-%d %H:%M:%S')} {'to ' + target_id_for_recurrence if target_id_for_recurrence.startswith('#') else 'for you'}: '{message_content}' (repeats {recurrence_phrase}).")
            else:
                say_function(f"Sorry <@{user_id}>, I couldn't figure out the first occurrence for that recurring reminder. " + get_reminder_help_message(user_id))
        except Exception as e:
            logger.error(f"Error setting recurring reminder: {e}")
            say_function(f"Sorry <@{user_id}>, I had trouble setting that recurring reminder. Error: {e}. " + get_reminder_help_message(user_id))
        return

    # --- One-Time Reminder ---
    one_time_pattern = re.search(
        r"^(me|#[\w-]+)?\s*(.*?)\s+(?:to|about|that|\"|\')(.+)(?:[\"|\']$)?",
        text_after_remind_prefix,
        flags=re.IGNORECASE
    )

    if one_time_pattern:
        target_str = one_time_pattern.group(1) if one_time_pattern.group(1) else "me"
        time_phrase_candidate = one_time_pattern.group(2).strip()
        message_content = one_time_pattern.group(3).strip()

        target_id_for_one_time = user_id if target_str.lower() == "me" else target_str
        message_content = message_content.strip('"').strip("'").strip()

        when_dt = dateparser.parse(
            time_phrase_candidate,
            settings={'PREFER_DATES_FROM': 'future', 'RELATIVE_BASE': datetime.now()}
        )

        if when_dt and message_content:
            schedule_reminder(when_dt, target_id_for_one_time, message_content, None, user_id)
            say_function(f"✅ Got it <@{user_id}>. I’ll remind {'you' if target_id_for_one_time == user_id else target_id_for_one_time} to '{message_content}' at {when_dt.strftime('%Y-%m-%d %H:%M:%S')}.")
            return
        else:
            say_function(f"Sorry <@{user_id}>, I couldn't understand that reminder format. 😕\n" + get_reminder_help_message(user_id))
            return
    else:
        say_function(get_reminder_help_message(user_id))
        return
