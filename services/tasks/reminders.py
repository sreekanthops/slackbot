# services/tasks/reminders.py

import asyncio
import re
import logging
import pytz
import os
from datetime import datetime, timedelta, time, date 
import json # Import json for button values

logger = logging.getLogger(__name__)

reminders_store = {}
next_reminder_id = 1
slack_client = None 
_BOT_TIMEZONE = None # Internal variable to store the pytz timezone object

def initialize_reminder_system(client, bot_timezone_str: str):
    """
    Initializes the reminder system with the Slack client and the bot's timezone string.
    This should be called once from main.py.
    """
    global slack_client, _BOT_TIMEZONE
    slack_client = client
    
    try:
        _BOT_TIMEZONE = pytz.timezone(bot_timezone_str)
        logger.info(f"Reminder system timezone set to: {_BOT_TIMEZONE.tzname(datetime.now())} ({bot_timezone_str})")
    except pytz.UnknownTimeZoneError:
        logger.error(f"Unknown BOT_TIMEZONE specified for reminders: {bot_timezone_str}. Defaulting to UTC.")
        _BOT_TIMEZONE = pytz.timezone("UTC")

    logger.info("Reminder system initialized.")
    asyncio.create_task(check_reminders_loop())

async def set_new_reminder(message: str, scheduled_time: datetime, target_channel: str, user_id: str, say_function):
    global next_reminder_id

    # Ensure scheduled_time is timezone-aware based on the _BOT_TIMEZONE
    # It should ideally already be localized by parse_time_string_to_datetime
    if scheduled_time.tzinfo is None or scheduled_time.tzinfo.utcoffset(scheduled_time) is None:
        if _BOT_TIMEZONE:
            scheduled_time = _BOT_TIMEZONE.localize(scheduled_time)
            logger.debug(f"set_new_reminder: Naive scheduled_time localized to BOT_TIMEZONE: {scheduled_time}")
        else:
            # Fallback if _BOT_TIMEZONE somehow isn't set (shouldn't happen with proper init)
            scheduled_time = pytz.utc.localize(scheduled_time)
            logger.warning("set_new_reminder: _BOT_TIMEZONE not set, defaulting to UTC for localization.")

    # Convert to UTC for storage and consistent comparison
    scheduled_time_utc = scheduled_time.astimezone(pytz.utc)
    now_utc = datetime.now(pytz.utc)

    logger.debug(f"set_new_reminder: Comparing scheduled_time_utc ({scheduled_time_utc}) vs now_utc ({now_utc})")
    logger.debug(f"set_new_reminder: Is scheduled_time_utc <= now_utc? {scheduled_time_utc <= now_utc}")

    if scheduled_time_utc <= now_utc:
        logger.warning(f"set_new_reminder: Attempted to set reminder in the past. Scheduled UTC: {scheduled_time_utc}, Current UTC: {now_utc}")
        await say_function(channel=user_id, text=f"Sorry <@{user_id}>, I can't set a reminder for a time in the past. Please try again with a future time.", ephemeral=True)
        return False

    reminder_id = f"reminder_{next_reminder_id}"
    next_reminder_id += 1

    new_reminder = {
        "id": reminder_id,
        "message": message,
        "scheduled_time": scheduled_time_utc, # Stored in UTC
        "target_channel": target_channel,
        "user_id": user_id,
        "set_at": datetime.now(pytz.utc)
    }

    reminders_store[reminder_id] = new_reminder
    logger.info(f"Reminder set: {new_reminder}")

    user_local_time_for_display = await get_user_timezone_aware_datetime(user_id, scheduled_time_utc) 
    formatted_time = user_local_time_for_display.strftime("%A, %B %d, %Y at %I:%M %p %Z")

    confirmation_message = f"Got it! I'll remind <@{user_id}> about '{message}' on {formatted_time}."
    if target_channel != user_id:
        if target_channel.startswith('C') or target_channel.startswith('G'): 
             confirmation_message = f"Got it! I'll remind <@{user_id}> (and post in <#{target_channel}>) about '{message}' on {formatted_time}."

    await say_function(channel=user_id, text=confirmation_message, ephemeral=True) 
    logger.info(f"Confirmation sent for reminder ID {reminder_id}.")
    return True

async def check_reminders_loop():
    while True:
        await asyncio.sleep(1) # Check every second
        now_utc = datetime.now(pytz.utc)
        reminders_to_trigger_ids = []

        # Iterate over a copy of the keys to allow modification during iteration
        for reminder_id in list(reminders_store.keys()):
            reminder = reminders_store.get(reminder_id) # Get the reminder, as it might have been deleted
            if reminder and now_utc >= reminder["scheduled_time"]:
                reminders_to_trigger_ids.append(reminder_id)

        for reminder_id in reminders_to_trigger_ids:
            # Send reminder in a non-blocking way
            asyncio.create_task(send_reminder(reminder_id))

async def send_reminder(reminder_id):
    if reminder_id in reminders_store:
        reminder = reminders_store[reminder_id]
        message = reminder["message"]
        channel = reminder["target_channel"]
        user_id = reminder["user_id"]

        try:
            await slack_client.chat_postMessage(
                channel=channel,
                text=f"🔔 Reminder for <@{user_id}>: {message}"
            )
            logger.info(f"Reminder '{reminder_id}' sent for '{message}' to {channel}.")
            del reminders_store[reminder_id] # Remove after sending
        except Exception as e:
            logger.error(f"Error sending reminder '{reminder_id}' to {channel}: {e}", exc_info=True)
            # If sending fails, do not delete the reminder from store immediately
            # A more robust system might have retry logic or a dead-letter queue
    else:
        logger.warning(f"Attempted to send non-existent reminder {reminder_id}.")

async def get_user_timezone_aware_datetime(user_id: str, utc_datetime: datetime) -> datetime:
    logger.debug(f"get_user_timezone_aware_datetime: Input UTC datetime: {utc_datetime}")
    if not slack_client:
        logger.warning("Slack client not initialized for timezone lookup. Returning BOT_TIMEZONE datetime.")
        return utc_datetime.astimezone(_BOT_TIMEZONE) # Use _BOT_TIMEZONE directly
    try:
        response = await slack_client.users_info(user=user_id)
        if response["ok"]:
            user_profile = response["user"]
            tz_label = user_profile.get("tz_label")
            tz_offset_sec = user_profile.get("tz_offset")
            logger.debug(f"get_user_timezone_aware_datetime: User '{user_id}' profile: tz_label='{tz_label}', tz_offset_sec='{tz_offset_sec}'")

            if tz_label:
                try:
                    user_timezone = pytz.timezone(tz_label)
                    local_dt = utc_datetime.astimezone(user_timezone)
                    logger.debug(f"get_user_timezone_aware_datetime: Converted to user timezone '{tz_label}': {local_dt}")
                    return local_dt
                except pytz.UnknownTimeZoneError:
                    logger.warning(f"get_user_timezone_aware_datetime: Unknown timezone label '{tz_label}' for user {user_id}. Falling back to offset or BOT_TIMEZONE.")
            
            # Fallback to offset if tz_label is not reliable
            if tz_offset_sec is not None:
                offset_minutes = int(tz_offset_sec / 60)
                fixed_offset_tz = pytz.FixedOffset(offset_minutes) 
                local_dt = utc_datetime.astimezone(fixed_offset_tz)
                logger.debug(f"get_user_timezone_aware_datetime: Converted to fixed offset '{offset_minutes} min': {local_dt}")
                return local_dt

        else:
            logger.error(f"get_user_timezone_aware_datetime: Failed to fetch user info for {user_id}: {response['error']}")
    except Exception as e:
        logger.error(f"get_user_timezone_aware_datetime: Error fetching user timezone for {user_id}: {e}", exc_info=True)

    logger.warning(f"get_user_timezone_aware_datetime: Could not determine timezone for user {user_id}. Using BOT_TIMEZONE as fallback: {utc_datetime.astimezone(_BOT_TIMEZONE)}")
    return utc_datetime.astimezone(_BOT_TIMEZONE) # Use _BOT_TIMEZONE directly

# --- TIME PARSING HELPER FUNCTIONS ---

def _parse_time_of_day_component(time_str: str) -> time | None:
    time_str = time_str.lower().strip().replace(" ", "") # Remove all spaces for parsing
    logger.debug(f"_parse_time_of_day_component received: '{time_str}' (cleaned)")
    formats_to_try = [
        "%I:%M%p",  # 02:30pm
        "%I%p",     # 2pm (implies :00 minutes)
        "%H:%M",    # 14:30 (24-hour)
        "%H"        # 14 (24-hour, implies :00 minutes)
    ]
    for fmt in formats_to_try:
        try:
            if fmt == "%I%p":
                # Handle cases like "2pm" by adding ":00" for strptime
                if re.fullmatch(r"\d{1,2}(?:am|pm)", time_str):
                    parsed_time = datetime.strptime(f"{time_str[:-2]}:00{time_str[-2:]}", "%I:%M%p").time()
                    logger.debug(f"_parse_time_of_day_component matched '{time_str}' with '{fmt}' -> {parsed_time}")
                    return parsed_time
            elif fmt == "%H":
                # Handle cases like "14" by adding ":00" for strptime
                if re.fullmatch(r"\d{1,2}", time_str):
                    parsed_time = datetime.strptime(f"{time_str}:00", "%H:%M").time()
                    logger.debug(f"_parse_time_of_day_component matched '{time_str}' with '{fmt}' -> {parsed_time}")
                    return parsed_time
            else:
                parsed_time = datetime.strptime(time_str, fmt).time()
                logger.debug(f"_parse_time_of_day_component matched '{time_str}' with '{fmt}' -> {parsed_time}")
                return parsed_time
        except ValueError:
            logger.debug(f"_parse_time_of_day_component failed to match '{time_str}' with '{fmt}'")
            continue
    logger.debug(f"_parse_time_of_day_component: No time component parsed for '{time_str}'")
    return None

def _parse_date_component(date_str: str, base_datetime: datetime) -> date | None:
    date_str = date_str.lower().strip()
    logger.debug(f"_parse_date_component received: '{date_str}'")
    today_date = base_datetime.date()

    if date_str == "today":
        logger.debug(f"_parse_date_component: matched 'today' -> {today_date}")
        return today_date
    elif date_str == "tomorrow":
        parsed_date = today_date + timedelta(days=1)
        logger.debug(f"_parse_date_component: matched 'tomorrow' -> {parsed_date}")
        return parsed_date
    elif date_str == "yesterday": 
        parsed_date = today_date - timedelta(days=1)
        logger.debug(f"_parse_date_component: matched 'yesterday' -> {parsed_date}")
        return parsed_date

    weekday_map = {
        "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
        "friday": 4, "saturday": 5, "sunday": 6
    }
    # Relaxed regex to handle optional "next" and ensure full word match for weekday
    weekday_match = re.match(r"^(?:next\s+)?(mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)$", date_str)
    if weekday_match:
        # Normalize to full weekday name for lookup
        target_day_name_abbr = weekday_match.group(1)[:3]
        for full_day, num in weekday_map.items():
            if full_day.startswith(target_day_name_abbr):
                target_weekday = num
                break
        else: # Should not happen if regex and map are consistent
            logger.debug(f"_parse_date_component: Could not map weekday '{target_day_name_abbr}' to number.")
            return None

        days_ahead = target_weekday - today_date.weekday()
        if days_ahead <= 0: # If it's today or in the past, move to next week
            days_ahead += 7
        parsed_date = today_date + timedelta(days=days_ahead)
        logger.debug(f"_parse_date_component: matched '{date_str}' -> {parsed_date}")
        return parsed_date

    # MM/DD/YYYY, MM/DD
    mdy_match = re.match(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?$", date_str)
    if mdy_match:
        month = int(mdy_match.group(1))
        day = int(mdy_match.group(2))
        year = int(mdy_match.group(3)) if mdy_match.group(3) else base_datetime.year
        if len(str(year)) == 2: year += 2000 # Assume 2-digit years are 20xx

        try:
            parsed_date = datetime(year, month, day).date()
            # If no year given or 2-digit year was used and date is in the past, assume next year
            if (mdy_match.group(3) is None or len(mdy_match.group(3)) == 2) and parsed_date < today_date:
                parsed_date = parsed_date.replace(year=parsed_date.year + 1)
            logger.debug(f"_parse_date_component: matched '{date_str}' (MM/DD/YYYY) -> {parsed_date}")
            return parsed_date
        except ValueError:
            logger.debug(f"_parse_date_component: Invalid MM/DD/YYYY date: {date_str}")
            return None 

    # Month Day, Year (e.g., June 25th, 2024 or Jun 25)
    month_map = {
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12
    }
    # Adjusted regex to robustly handle "th/st/nd/rd" suffixes and optional year
    month_day_match = re.match(r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?(?:,\s*(\d{4}))?$", date_str)
    if month_day_match:
        month_abbr = month_day_match.group(1)[:3] # Take first 3 chars for map lookup
        month = month_map.get(month_abbr)
        day = int(month_day_match.group(2))
        year = int(month_day_match.group(3)) if month_day_match.group(3) else base_datetime.year
        if month is None:
            logger.debug(f"_parse_date_component: Invalid month name in date: {date_str}")
            return None
        try:
            parsed_date = datetime(year, month, day).date()
            # If no year given and date is in the past, assume next year
            if month_day_match.group(3) is None and parsed_date < today_date:
                parsed_date = parsed_date.replace(year=parsed_date.year + 1)
            logger.debug(f"_parse_date_component: matched '{date_str}' (Month Day Year) -> {parsed_date}")
            return parsed_date
        except ValueError:
            logger.debug(f"_parse_date_component: Invalid Month Day Year date: {date_str}")
            return None 

    logger.debug(f"_parse_date_component: No date component parsed for '{date_str}'")
    return None

def _parse_relative_time_delta(value: int, unit: str) -> timedelta | None:
    unit = unit.lower().strip()
    logger.debug(f"_parse_relative_time_delta: Value='{value}', Unit='{unit}'")
    if unit in ["second", "seconds", "sec", "s"]: 
        return timedelta(seconds=value)
    elif unit in ["minute", "minutes", "min", "mins"]: 
        return timedelta(minutes=value)
    elif unit in ["hour", "hours", "hr", "hrs"]: 
        return timedelta(hours=value)
    elif unit in ["day", "days"]:
        return timedelta(days=value)
    elif unit in ["week", "weeks", "wk", "wks"]: 
        return timedelta(weeks=value)
    logger.debug(f"_parse_relative_time_delta: Unrecognized relative time unit: {unit}")
    return None

# --- Main Time String Parser ---
def parse_time_string_to_datetime(time_string: str, current_datetime_input: datetime) -> datetime | None:
    # Do not strip all spaces here, as "in 5 minutes" relies on it.
    # Instead, each regex will handle its own leading/trailing spaces.
    time_string_lower = time_string.lower().strip() 

    # Ensure current_datetime_input is localized to _BOT_TIMEZONE for consistent parsing base
    if current_datetime_input.tzinfo is None or current_datetime_input.tzinfo.utcoffset(current_datetime_input) is None:
        current_datetime = _BOT_TIMEZONE.localize(current_datetime_input)
    else:
        current_datetime = current_datetime_input.astimezone(_BOT_TIMEZONE)

    logger.debug(f"*** parse_time_string_to_datetime: Input='{time_string_lower}', Relative to='{current_datetime}' ({current_datetime.tzinfo}) ***")

    # Define common patterns for date and time phrases locally within this function
    # Regex for a time component (e.g., "2pm", "14:30")
    time_phrase_pattern = r"\b(\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?)\b" 
    # Regex for a date component (e.g., "today", "tomorrow", "june 25th", "6/25")
    date_phrase_pattern = r"\b(?:today|tomorrow|yesterday|next\s+\w+|mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?|\d{1,2}[/\-]\d{1,2}(?:[/\-]\d{2,4})?|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?(?:,\s*\d{4})?)\b"

    # --- Attempt 1: Relative time (e.g., "in 5 minutes", "1 hour") ---
    # Relaxed regex to handle optional spaces around number and unit, and more unit variations
    relative_pattern_1 = re.match(r"in\s+(\d+)\s*(second|seconds|sec|s|minute|minutes|min|mins|hour|hours|hr|hrs|day|days|week|weeks|wk|wks)\b", time_string_lower)
    if relative_pattern_1:
        value = int(relative_pattern_1.group(1))
        unit = relative_pattern_1.group(2)
        logger.debug(f"parse_time_string_to_datetime: Matched relative_pattern_1. Value='{value}', Unit='{unit}'")
        delta = _parse_relative_time_delta(value, unit)
        if delta:
            parsed_dt = current_datetime + delta
            logger.debug(f"parse_time_string_to_datetime: Parsed as relative time (in X units): {parsed_dt}")
            return parsed_dt
        else:
            logger.debug(f"parse_time_string_to_datetime: _parse_relative_time_delta returned None for '{unit}'")

    relative_pattern_2 = re.match(r"(\d+)\s*(second|seconds|sec|s|minute|minutes|min|mins|hour|hours|hr|hrs|day|days|week|weeks|wk|wks)\b", time_string_lower)
    if relative_pattern_2:
        value = int(relative_pattern_2.group(1))
        unit = relative_pattern_2.group(2)
        logger.debug(f"parse_time_string_to_datetime: Matched relative_pattern_2. Value='{value}', Unit='{unit}'")
        delta = _parse_relative_time_delta(value, unit)
        if delta:
            parsed_dt = current_datetime + delta
            logger.debug(f"parse_time_string_to_datetime: Parsed as relative time (X units): {parsed_dt}")
            return parsed_dt
        else:
            logger.debug(f"parse_time_string_to_datetime: _parse_relative_time_delta returned None for '{unit}'")

    # --- Attempt 2: Explicit Date and Time (e.g., "today 2pm", "tomorrow at 10am", "6/25 3:30pm") ---
    # Try "Date AT/ON Time" (e.g., "tomorrow at 10am", "june 25th at 2pm")
    combined_pattern_1 = re.match(rf"({date_phrase_pattern})\s+(?:at|on)\s+({time_phrase_pattern})", time_string_lower, re.IGNORECASE)
    if combined_pattern_1:
        potential_date_str = combined_pattern_1.group(1)
        potential_time_str = combined_pattern_1.group(2)
        logger.debug(f"parse_time_string_to_datetime: Pattern 1 (Date AT/ON Time) match. Date='{potential_date_str}', Time='{potential_time_str}'")
        parsed_date_date = _parse_date_component(potential_date_str, current_datetime)
        parsed_time_time = _parse_time_of_day_component(potential_time_str)
        if parsed_date_date and parsed_time_time:
            final_dt = _BOT_TIMEZONE.localize(datetime.combine(parsed_date_date, parsed_time_time))
            logger.debug(f"parse_time_string_to_datetime: Parsed as explicit Date+Time (Pattern 1): {final_dt}")
            return final_dt
        else:
            logger.debug(f"parse_time_string_to_datetime: Pattern 1: Failed to parse sub-components. Date:{parsed_date_date}, Time:{parsed_time_time}")

    # Pattern 2: Date followed by Time (no explicit "at/on", e.g., "today 2pm", "june 25th 2pm")
    combined_pattern_2 = re.match(rf"({date_phrase_pattern})\s*({time_phrase_pattern})", time_string_lower, re.IGNORECASE)
    if combined_pattern_2:
        potential_date_str = combined_pattern_2.group(1)
        potential_time_str = combined_pattern_2.group(2)
        logger.debug(f"parse_time_string_to_datetime: Pattern 2 (Date Time) match. Date='{potential_date_str}', Time='{potential_time_str}'")
        parsed_date_date = _parse_date_component(potential_date_str, current_datetime)
        parsed_time_time = _parse_time_of_day_component(potential_time_str)
        if parsed_date_date and parsed_time_time:
            final_dt = _BOT_TIMEZONE.localize(datetime.combine(parsed_date_date, parsed_time_time))
            logger.debug(f"parse_time_string_to_datetime: Parsed as explicit Date+Time (Pattern 2): {final_dt}")
            return final_dt
        else:
            logger.debug(f"parse_time_string_to_datetime: Pattern 2: Failed to parse sub-components. Date:{parsed_date_date}, Time:{parsed_time_time}")

    # Pattern 3: Time followed by Date (e.g., "2pm today", "10am tomorrow")
    combined_pattern_3 = re.match(rf"({time_phrase_pattern})\s*(?:on)?\s*({date_phrase_pattern})", time_string_lower, re.IGNORECASE)
    if combined_pattern_3:
        potential_time_str = combined_pattern_3.group(1)
        potential_date_str = combined_pattern_3.group(2)
        logger.debug(f"parse_time_string_to_datetime: Pattern 3 (Time Date) match. Time='{potential_time_str}', Date='{potential_date_str}'")
        parsed_time_time = _parse_time_of_day_component(potential_time_str)
        parsed_date_date = _parse_date_component(potential_date_str, current_datetime)
        if parsed_date_date and parsed_time_time:
            final_dt = _BOT_TIMEZONE.localize(datetime.combine(parsed_date_date, parsed_time_time))
            logger.debug(f"parse_time_string_to_datetime: Parsed as explicit Date+Time (Pattern 3): {final_dt}")
            return final_dt
        else:
            logger.debug(f"parse_time_string_to_datetime: Pattern 3: Failed to parse sub-components. Time:{parsed_time_time}, Date:{parsed_date_date}")

    # --- Attempt 3: Time-only (e.g., "1 am", "12:54 pm", "14:30") ---
    logger.debug(f"parse_time_string_to_datetime: Attempting time-only parsing from '{time_string_lower}'.")
    parsed_time_time = _parse_time_of_day_component(time_string_lower)
    if parsed_time_time:
        # Combine with current date, then check if time has passed
        scheduled_datetime = current_datetime.replace(
            hour=parsed_time_time.hour, 
            minute=parsed_time_time.minute, 
            second=0, microsecond=0
        )
        logger.debug(f"parse_time_string_to_datetime: Time-only initial datetime: {scheduled_datetime}")
        # If the parsed time (e.g., 10 AM) is <= current time (e.g., 10:05 AM), assume next day
        if scheduled_datetime <= current_datetime:
            scheduled_datetime += timedelta(days=1)
            logger.debug(f"parse_time_string_to_datetime: Time-only '{time_string_lower}' passed today, moved to tomorrow. Result: {scheduled_datetime}")
        else:
            logger.debug(f"parse_time_string_to_datetime: Time-only '{time_string_lower}' parsed for today. Result: {scheduled_datetime}")
        return scheduled_datetime

    # --- Attempt 4: Date-only (e.g., "tomorrow", "next Monday", "june 25") ---
    logger.debug(f"parse_time_string_to_datetime: Attempting date-only parsing from '{time_string_lower}'.")
    parsed_date_date = _parse_date_component(time_string_lower, current_datetime)
    if parsed_date_date:
        default_time = time(9, 0) # Default to 9 AM
        final_dt = _BOT_TIMEZONE.localize(datetime.combine(parsed_date_date, default_time))
        logger.debug(f"parse_time_string_to_datetime: Date-only initial datetime (with default time): {final_dt}")
        # If the date is today and default time (9 AM) has passed, move to next day
        current_time_at_default_hour = current_datetime.replace(hour=default_time.hour, minute=default_time.minute, second=0, microsecond=0)
        if final_dt <= current_time_at_default_hour: 
            final_dt += timedelta(days=1)
            logger.debug(f"parse_time_string_to_datetime: Date-only '{time_string_lower}' parsed, default time (9AM) passed today, moved to next day. Result: {final_dt}")
        else:
            logger.debug(f"parse_time_string_to_datetime: Date-only '{time_string_lower}' parsed. Result: {final_dt}")
        return final_dt

    logger.debug(f"parse_time_string_to_datetime: All parsing attempts failed for: '{time_string_lower}'")
    return None

async def handle_reminder_command(text_after_mention: str, user_id: str, channel_id: str, say_function):
    logger.debug(f"handle_reminder_command: Received text_after_mention='{text_after_mention}' from user='{user_id}' in channel='{channel_id}'")
    original_command_text_lower = text_after_mention.strip().lower()

    if original_command_text_lower in ["remind", "reminders", "reminder"]:
        logger.info(f"handle_reminder_command: Bare '{original_command_text_lower}' command received. Redirecting to 'help' display.")
        original_command_text_lower = "help"

    if original_command_text_lower == "help":
        help_blocks = [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"Hey there <@{user_id}>! I can help you set reminders. You can either type a custom reminder or use one of these quick options below:"
                }
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*Custom Reminders (Type freely):*\n"
                            "`remind me in 5 minutes to take a break`\n"
                            "`remind #channel tomorrow at 10 AM to start daily standup`\n"
                            "`remind <@someone> on June 25th 2PM to send the report`\n"
                            "`remind to call John in 1 hour` (defaults to your DM)\n"
                            "`remind today 12:45pm to eat lunch`\n" 
                            "`remind tomorrow 9am to do standup`\n" 
                            "`remind 22:30 to finish report`\n" 
                            "`remind 10:00 to start meeting` (assumes 10 AM today or tomorrow)\n" 
                }
            },
            {
                "type": "divider"
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*Quick Reminders (Click a button):*\n"
                            "_(These will remind you in your *personal Slack DM*)_"
                }
            },
            {
                "type": "actions",
                "elements": [
                    { 
                        "type": "button",
                        "text": {"type": "plain_text", "text": "30 sec", "emoji": True}, # Changed to 30 sec
                        "value": json.dumps({"time_offset_value": 30, "time_offset_unit": "seconds"}), # Pass time info in value
                        "action_id": "open_quick_reminder_modal_30sec" # UNIQUE action_id
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "5 min", "emoji": True},
                        "value": json.dumps({"time_offset_value": 5, "time_offset_unit": "minutes"}),
                        "action_id": "open_quick_reminder_modal_5min" # UNIQUE action_id
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "15 min", "emoji": True},
                        "value": json.dumps({"time_offset_value": 15, "time_offset_unit": "minutes"}),
                        "action_id": "open_quick_reminder_modal_15min" # UNIQUE action_id
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "1 hour", "emoji": True},
                        "value": json.dumps({"time_offset_value": 1, "time_offset_unit": "hours"}),
                        "action_id": "open_quick_reminder_modal_1hour" # UNIQUE action_id
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "6 hours", "emoji": True},
                        "value": json.dumps({"time_offset_value": 6, "time_offset_unit": "hours"}),
                        "action_id": "open_quick_reminder_modal_6hours" # UNIQUE action_id
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "12 hours", "emoji": True},
                        "value": json.dumps({"time_offset_value": 12, "time_offset_unit": "hours"}),
                        "action_id": "open_quick_reminder_modal_12hours" # UNIQUE action_id
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "1 day", "emoji": True},
                        "value": json.dumps({"time_offset_value": 1, "time_offset_unit": "days"}),
                        "action_id": "open_quick_reminder_modal_1day" # UNIQUE action_id
                    }
                ]
            },
            {"type": "divider"}
        ]
        await say_function(blocks=help_blocks)
        logger.info(f"Reminder help message with quick buttons sent to <@{user_id}> in {channel_id}.")
        return

    # If not a bare command, proceed with parsing the full command.
    target_channel_id = user_id
    target_user_id = user_id

    # Make a mutable copy for parsing, ensuring we start with the original input
    initial_text_for_parsing = text_after_mention.strip()
    logger.debug(f"handle_reminder_command: Initial text_for_parsing (after 'help' check)='{initial_text_for_parsing}'")

    # --- REVISED LOGIC FOR STRIPPING INITIAL COMMAND WORD & TARGET ---
    # This captures the command, optional target, and the remaining command body.
    # The `text_for_parsing` will be the actual command body to process.
    # Regex to capture optional "remind/reminder/reminders" followed by optional target, then the rest.
    # Group 1: command word (e.g., "remind")
    # Group 2: target (e.g., "me", "#channel", "<@user>")
    # Group 3: the rest of the command string
    command_and_target_pattern = re.match(r"^(remind|reminder)s?\b\s*(me|#\w+|<@\w+>)?\s*(.*)", initial_text_for_parsing, re.IGNORECASE)

    text_for_parsing = initial_text_for_parsing # Default to original if no match
    if command_and_target_pattern:
        parsed_target_string = command_and_target_pattern.group(2) # e.g., "me", "#channel", "<@user>"
        text_for_parsing = command_and_target_pattern.group(3).strip() # This is the actual time/message part
        logger.debug(f"handle_reminder_command: Command/target matched. Target='{parsed_target_string}'. Remaining text_for_parsing='{text_for_parsing}'")

        if parsed_target_string:
            parsed_target_string = parsed_target_string.lower()
            if parsed_target_string == "me":
                logger.debug(f"handle_reminder_command: Explicit 'me' target. Reminder will go to user's DM.")
            elif parsed_target_string.startswith('#'):
                channel_name = parsed_target_string[1:]
                try:
                    response = await slack_client.conversations_list(types="public_channel,private_channel")
                    found_channel = None
                    for c in response["channels"]:
                        if c["name_normalized"] == channel_name:
                            found_channel = c["id"]
                            break
                    if found_channel:
                        target_channel_id = found_channel
                        logger.debug(f"handle_reminder_command: Explicit channel target: '{channel_name}' -> '{target_channel_id}'.")
                    else:
                        await say_function(channel=channel_id, text=f"Sorry <@{user_id}>, I couldn't find a channel named `#{channel_name}`. Please make sure the bot is in the channel if it's private.")
                        return
                except Exception as e:
                    logger.error(f"handle_reminder_command: Error resolving channel name '{channel_name}': {e}", exc_info=True)
                    await say_function(channel=channel_id, text=f"Error resolving channel `#{channel_name}`. Please try again.")
                    return
            elif parsed_target_string.startswith('<@'):
                target_user_id = parsed_target_string.strip('<@>')
                target_channel_id = target_user_id # If mentioning a user, send to their DM
                logger.debug(f"handle_reminder_command: Explicit user mention target: <@{target_user_id}>. Reminder will go to their DM.")
        else:
            logger.debug(f"handle_reminder_command: No explicit target keyword found after command. Defaulting to 'me'.")
    else:
        logger.debug(f"handle_reminder_command: No initial command word or target pattern detected. Proceeding with full text_after_mention.")
        # `text_for_parsing` remains `initial_text_for_parsing` as set above.

    logger.debug(f"handle_reminder_command: Final text_for_parsing for time/message extraction='{text_for_parsing}'")

    scheduled_time = None
    reminder_message = ""

    # Get current time in _BOT_TIMEZONE for parsing relative times correctly
    current_time_for_parsing = datetime.now(_BOT_TIMEZONE)

    # --- REVISED MESSAGE/TIME EXTRACTION LOGIC ---
    # This logic aims to find a time phrase first and then define the message.
    # Define common patterns for time and date phrases here for use in search patterns below
    time_phrase_pattern = r"\b(\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?)\b" 
    date_phrase_pattern = r"\b(?:today|tomorrow|yesterday|next\s+\w+|mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?|\d{1,2}[/\-]\d{1,2}(?:[/\-]\d{2,4})?|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?(?:,\s*\d{4})?)\b"

    time_search_patterns = [
        # Date followed by "at/on" time: "tomorrow at 9am"
        (rf"({date_phrase_pattern})\s+(?:at|on)\s+({time_phrase_pattern})", "date_at_time"),
        # Time followed by "on" date: "9am on tomorrow" (less common but possible)
        (rf"({time_phrase_pattern})\s+on\s+({date_phrase_pattern})", "time_on_date"),
        # Date followed by time (no preposition): "tomorrow 9am"
        (rf"({date_phrase_pattern})\s*({time_phrase_pattern})", "date_time"),
        # Time followed by date (no preposition): "9am tomorrow"
        (rf"({time_phrase_pattern})\s*({date_phrase_pattern})", "time_date"),
        # "in X units": "in 5 minutes", "in 1 hour"
        (r"in\s+\d+\s*(?:second|seconds|sec|s|minute|minutes|min|mins|hour|hours|hr|hrs|day|days|week|weeks|wk|wks)\b", "in_relative"),
        # "X units": "5 minutes", "1 hour" (This must be after "in X units" to prefer "in")
        (r"\d+\s*(?:second|seconds|sec|s|minute|minutes|min|mins|hour|hours|hr|hrs|day|days|week|weeks|wk|wks)\b", "relative_alone"),
        # Time-only: "10am", "22:30"
        (rf"({time_phrase_pattern})", "time_only"),
        # Date-only: "tomorrow", "June 25th"
        (rf"({date_phrase_pattern})", "date_only"),
    ]

    matched_time_substring = None
    for pattern_regex_str, pattern_name in time_search_patterns:
        # Use re.search because the time pattern might not be at the very beginning
        match = re.search(pattern_regex_str, text_for_parsing, re.IGNORECASE)
        if match:
            # We found a potential time string. Try to parse it.
            temp_time_string = match.group(0).strip()
            logger.debug(f"handle_reminder_command: Attempting to parse time from '{temp_time_string}' using pattern '{pattern_name}'")
            parsed_dt_candidate = parse_time_string_to_datetime(temp_time_string, current_time_for_parsing)

            if parsed_dt_candidate:
                scheduled_time = parsed_dt_candidate
                matched_time_substring = temp_time_string
                # The message is whatever is left after removing the time substring.
                # Use replace(..., 1) to remove only the first occurrence to avoid removing
                # identical strings that are part of the message content.
                reminder_message = text_for_parsing.replace(matched_time_substring, "", 1).strip()
                logger.debug(f"handle_reminder_command: Successfully parsed time: '{matched_time_substring}'. Remaining message: '{reminder_message}'")
                break # Time found and processed, exit loop
            else:
                logger.debug(f"handle_reminder_command: parse_time_string_to_datetime failed for '{temp_time_string}'. Trying next pattern.")

    # If a preposition (to/that/about) exists, and we didn't find time before it,
    # it means the message is *before* the preposition and the time is *after*.
    # This covers "remind to call John in 1 hour" where "to" is the key separator.
    if not scheduled_time:
        match_with_preposition = re.match(r"(.+?)\s+(?:to|that|about)\s+(.*)", text_for_parsing, re.IGNORECASE)
        if match_with_preposition:
            message_candidate = match_with_preposition.group(1).strip()
            time_candidate = match_with_preposition.group(2).strip()
            logger.debug(f"handle_reminder_command: No time found yet. Attempting preposition method. Message candidate: '{message_candidate}', Time candidate: '{time_candidate}'")
            parsed_dt = parse_time_string_to_datetime(time_candidate, current_time_for_parsing)
            if parsed_dt:
                scheduled_time = parsed_dt
                reminder_message = message_candidate
                matched_time_substring = time_candidate # For consistency in logging
                logger.debug(f"handle_reminder_command: SUCCESS - Preposition method. Time='{time_candidate}', Message='{message_candidate}'")
            else:
                logger.debug(f"handle_reminder_command: Preposition method failed to parse time from '{time_candidate}'.")

    # If after all attempts, no time was parsed:
    if not scheduled_time:
        logger.debug(f"handle_reminder_command: No scheduled_time parsed after all attempts for: '{text_for_parsing}'. Sending error message.")
        await say_function(channel=channel_id, text=f"Sorry <@{user_id}>, I couldn't understand *when* you want to be reminded from your command: '{text_after_mention}'. Please specify a time (e.g., `in 10 minutes`, `at 3:00 PM`, `tomorrow at 9am`, `on Monday`, `today 12:45pm`, `14:30`). Type `remind help` for more examples.", ephemeral=True)
        return

    # Final cleanup of reminder message (remove any leading/trailing prepositions if they are there, and standardize whitespace)
    reminder_message = re.sub(r"^(?:to|that|about)\s+", "", reminder_message, flags=re.IGNORECASE).strip()
    reminder_message = re.sub(r"\s+", " ", reminder_message).strip() # Standardize whitespace

    # If message is still empty after removing time and prepositions, prompt user
    if not reminder_message:
        logger.debug(f"handle_reminder_command: Reminder message is empty after all parsing and stripping. Prompting for message.")
        await say_function(channel=channel_id, text=f"What do you want me to remind you about, <@{user_id}>? I understood the time as {scheduled_time.strftime('%I:%M %p %Z')}.", ephemeral=True)
        return

    logger.debug(f"handle_reminder_command: Final parsed scheduled_time: {scheduled_time}")
    logger.debug(f"handle_reminder_command: Final reminder_message: '{reminder_message}'")
    logger.debug(f"handle_reminder_command: Final target_channel_id: '{target_channel_id}'")
    logger.debug(f"handle_reminder_command: Final target_user_id: '{target_user_id}'")

    # Final call to set the reminder
    await set_new_reminder(
        message=reminder_message,
        scheduled_time=scheduled_time,
        target_channel=target_channel_id,
        user_id=target_user_id,
        say_function=say_function
    )