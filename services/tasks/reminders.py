import asyncio
import re
import logging
import pytz
import os
from datetime import datetime, timedelta, time, date

logger = logging.getLogger(__name__)

reminders_store = {}
next_reminder_id = 1
slack_client = None

# Define your bot's timezone from environment variable, default to UTC for safety if not set
# CRITICAL: Ensure BOT_TIMEZONE is set to "Asia/Kolkata" in your main.py or environment.
BOT_TIMEZONE_STR = os.getenv("BOT_TIMEZONE", "UTC")
try:
    BOT_TIMEZONE = pytz.timezone(BOT_TIMEZONE_STR)
    logger.info(f"Bot timezone set to: {BOT_TIMEZONE.tzname(datetime.now())} ({BOT_TIMEZONE_STR})")
except pytz.UnknownTimeZoneError:
    logger.error(f"Unknown BOT_TIMEZONE specified: {BOT_TIMEZONE_STR}. Defaulting to UTC.")
    BOT_TIMEZONE = pytz.timezone("UTC")


def initialize_reminder_system(client):
    global slack_client
    slack_client = client
    logger.info("Reminder system initialized.")
    asyncio.create_task(check_reminders_loop())

async def set_new_reminder(message: str, scheduled_time: datetime, target_channel: str, user_id: str, say_function):
    global next_reminder_id

    # Ensure scheduled_time is timezone-aware in BOT_TIMEZONE first if it's naive
    if scheduled_time.tzinfo is None or scheduled_time.tzinfo.utcoffset(scheduled_time) is None:
        scheduled_time = BOT_TIMEZONE.localize(scheduled_time)
        logger.debug(f"set_new_reminder: Naive scheduled_time localized to BOT_TIMEZONE: {scheduled_time}")
    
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
        await asyncio.sleep(1)
        now_utc = datetime.now(pytz.utc)
        
        reminders_to_trigger_ids = []
        for reminder_id, reminder in list(reminders_store.items()):
            if now_utc >= reminder["scheduled_time"]:
                reminders_to_trigger_ids.append(reminder_id)
        
        for reminder_id in reminders_to_trigger_ids:
            await send_reminder(reminder_id)
            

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
            del reminders_store[reminder_id]
        except Exception as e:
            logger.error(f"Error sending reminder '{reminder_id}' to {channel}: {e}", exc_info=True)
    else:
        logger.warning(f"Attempted to send non-existent reminder {reminder_id}.")

async def get_user_timezone_aware_datetime(user_id: str, utc_datetime: datetime) -> datetime:
    logger.debug(f"get_user_timezone_aware_datetime: Input UTC datetime: {utc_datetime}")
    if not slack_client:
        logger.warning("Slack client not initialized for timezone lookup. Returning BOT_TIMEZONE datetime.")
        return utc_datetime.astimezone(BOT_TIMEZONE)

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
    
    logger.warning(f"get_user_timezone_aware_datetime: Could not determine timezone for user {user_id}. Using BOT_TIMEZONE as fallback: {utc_datetime.astimezone(BOT_TIMEZONE)}")
    return utc_datetime.astimezone(BOT_TIMEZONE)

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
                else:
                    continue # Skip to next format if it doesn't match the specific regex for %I%p
            elif fmt == "%H":
                # Handle cases like "14" by adding ":00" for strptime
                if re.fullmatch(r"\d{1,2}", time_str):
                    parsed_time = datetime.strptime(f"{time_str}:00", "%H:%M").time()
                    logger.debug(f"_parse_time_of_day_component matched '{time_str}' with '{fmt}' -> {parsed_time}")
                    return parsed_time
                else:
                    continue # Skip to next format if it doesn't match the specific regex for %H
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
    weekday_match = re.match(r"^(?:next\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)$", date_str)
    if weekday_match:
        target_day_name = weekday_match.group(1)
        target_weekday = weekday_map[target_day_name]
        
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
            if (not mdy_match.group(3) or len(mdy_match.group(3)) == 2) and parsed_date < today_date:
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
            if not month_day_match.group(3) and parsed_date < today_date:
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
    if unit in ["second", "seconds", "sec", "s"]: # Added 's' and 'sec'
        return timedelta(seconds=value)
    elif unit in ["minute", "minutes", "min", "mins"]: # Added 'min', 'mins'
        return timedelta(minutes=value)
    elif unit in ["hour", "hours", "hr", "hrs"]: # Added 'hr', 'hrs'
        return timedelta(hours=value)
    elif unit in ["day", "days"]:
        return timedelta(days=value)
    elif unit in ["week", "weeks", "wk", "wks"]: # Added 'wk', 'wks'
        return timedelta(weeks=value)
    logger.debug(f"_parse_relative_time_delta: Unrecognized relative time unit: {unit}")
    return None

# --- Main Time String Parser ---
def parse_time_string_to_datetime(time_string: str, current_datetime_input: datetime) -> datetime | None:
    # Do not strip all spaces here, as "in 5 minutes" relies on it.
    # Instead, each regex will handle its own leading/trailing spaces.
    time_string_lower = time_string.lower().strip() 
    
    # Ensure current_datetime_input is localized to BOT_TIMEZONE for consistent parsing base
    if current_datetime_input.tzinfo is None or current_datetime_input.tzinfo.utcoffset(current_datetime_input) is None:
        current_datetime = BOT_TIMEZONE.localize(current_datetime_input)
    else:
        current_datetime = current_datetime_input.astimezone(BOT_TIMEZONE)

    logger.debug(f"*** parse_time_string_to_datetime: Input='{time_string_lower}', Relative to='{current_datetime}' ({current_datetime.tzinfo}) ***")

    # Define common patterns for date and time phrases locally within this function
    # Regex for a time component (e.g., "2pm", "14:30")
    time_phrase_pattern = r"\b(\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?)\b" 
    
    # Regex for a date component (e.g., "today", "tomorrow", "june 25th", "6/25")
    date_phrase_pattern = r"\b(?:today|tomorrow|yesterday|next\s+\w+|last\s+\w+|mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?|\d{1,2}[/\-]\d{1,2}(?:[/\-]\d{2,4})?|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?(?:,\s*\d{4})?)\b"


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
            final_dt = BOT_TIMEZONE.localize(datetime.combine(parsed_date_date, parsed_time_time))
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
            final_dt = BOT_TIMEZONE.localize(datetime.combine(parsed_date_date, parsed_time_time))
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
            final_dt = BOT_TIMEZONE.localize(datetime.combine(parsed_date_date, parsed_time_time))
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
        final_dt = BOT_TIMEZONE.localize(datetime.combine(parsed_date_date, default_time))
        logger.debug(f"parse_time_string_to_datetime: Date-only initial datetime (with default time): {final_dt}")
        
        # If the date is today and default time (9 AM) has passed, move to next day
        current_time_at_default_hour = current_datetime.replace(hour=default_time.hour, minute=default_time.minute, second=0, microsecond=0)
        if final_dt <= current_time_at_default_hour: # This check needs to be against current_datetime, not a modified one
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
                        "text": {"type": "plain_text", "text": "5 sec", "emoji": True},
                        "value": "5_sec_quick_reminder", 
                        "action_id": "quick_reminder_5_sec"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "5 min", "emoji": True},
                        "value": "5_min_quick_reminder",
                        "action_id": "quick_reminder_5_min"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "15 min", "emoji": True},
                        "value": "15_min_quick_reminder",
                        "action_id": "quick_reminder_15_min"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "1 hour", "emoji": True},
                        "value": "1_hour_quick_reminder",
                        "action_id": "quick_reminder_1_hour"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "6 hours", "emoji": True},
                        "value": "6_hours_quick_reminder",
                        "action_id": "quick_reminder_6_hours"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "12 hours", "emoji": True},
                        "value": "12_hours_quick_reminder",
                        "action_id": "quick_reminder_12_hours"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "1 day", "emoji": True},
                        "value": "1_day_quick_reminder",
                        "action_id": "quick_reminder_1_day"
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
        # parsed_command_word = command_and_target_pattern.group(1) # Not strictly needed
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
                target_channel_id = target_user_id 
                logger.debug(f"handle_reminder_command: Explicit user mention target: <@{target_user_id}>. Reminder will go to their DM.")
        else:
            logger.debug(f"handle_reminder_command: No explicit target keyword found after command. Defaulting to 'me'.")
    else:
        logger.debug(f"handle_reminder_command: No initial command word or target pattern detected. Proceeding with full text_after_mention.")
        # `text_for_parsing` remains `initial_text_for_parsing` as set above.


    logger.debug(f"handle_reminder_command: Final text_for_parsing for time/message extraction='{text_for_parsing}'")

    scheduled_time = None
    reminder_message = ""
    
    # Get current time in BOT_TIMEZONE for parsing relative times correctly
    current_time_for_parsing = datetime.now(BOT_TIMEZONE)

    # --- REVISED MESSAGE/TIME EXTRACTION LOGIC ---
    # This logic aims to find a time phrase first and then define the message.
    
    # Pattern: 'to <message> <time_phrase>'
    match_to_message_time = re.match(r"to\s+(.+)\s+(?:at|on|in)\s+(.+)", text_for_parsing, re.IGNORECASE)
    if match_to_message_time:
        reminder_message = match_to_message_time.group(1).strip()
        time_string = match_to_message_time.group(2).strip()
        scheduled_time = parse_time_string_to_datetime(time_string, current_time_for_parsing)
        logger.debug(f"handle_reminder_command: Matched 'to <message> <time_phrase>'. Message='{reminder_message}', Time_string='{time_string}'")

    if not scheduled_time:
        # Pattern: '<time_phrase> to <message>'
        match_time_to_message = re.match(r"(.+)\s+to\s+(.+)", text_for_parsing, re.IGNORECASE)
        if match_time_to_message:
            time_string_potential = match_time_to_message.group(1).strip()
            # Try to parse the time_string_potential. If it works, then this pattern holds.
            temp_scheduled_time = parse_time_string_to_datetime(time_string_potential, current_time_for_parsing)
            if temp_scheduled_time:
                scheduled_time = temp_scheduled_time
                reminder_message = match_time_to_message.group(2).strip()
                logger.debug(f"handle_reminder_command: Matched '<time_phrase> to <message>'. Time_string='{time_string_potential}', Message='{reminder_message}'")
            else:
                logger.debug(f"handle_reminder_command: Failed to parse time from '{time_string_potential}' in '<time_phrase> to <message>' pattern.")


    if not scheduled_time:
        # Fallback 1: 'at/on/in <time_phrase> <message>' (implies message is after time)
        match_time_then_message_prefix = re.match(r"(?:at|on|in)\s+(.+?)\s+(.+)", text_for_parsing, re.IGNORECASE)
        if match_time_then_message_prefix:
            potential_time_string = match_time_then_message_prefix.group(1).strip()
            temp_scheduled_time = parse_time_string_to_datetime(potential_time_string, current_time_for_parsing)
            if temp_scheduled_time:
                scheduled_time = temp_scheduled_time
                reminder_message = match_time_then_message_prefix.group(2).strip()
                logger.debug(f"handle_reminder_command: Matched 'at/on/in <time_phrase> <message>'. Time_string='{potential_time_string}', Message='{reminder_message}'")
            else:
                logger.debug(f"handle_reminder_command: Failed to parse time from '{potential_time_string}' in 'at/on/in <time_phrase> <message>' pattern.")

    if not scheduled_time:
        # Fallback 2: General match for a time phrase anywhere, assume remainder is message
        # This is the least specific, and should ideally be last.
        # It tries to find any time phrase, then takes whatever is left as the message.
        # It's difficult to robustly extract "message" vs "time" if no clear "to" is present.
        # For simplicity, if a time is found, and there's other text, assume it's the message.
        # This can be refined later if needed.
        
        # Split the text by potential time phrases and try to parse
        # This is a bit more complex. Let's try iterating through parts.

        # Heuristic: if 'to' is present, it's usually 'to <message> <time>' or '<time> to <message>'
        if " to " in text_for_parsing:
            parts = text_for_parsing.split(" to ", 1)
            # Try parsing time from first part, rest is message
            time_string_candidate_1 = parts[0].strip()
            temp_scheduled_time = parse_time_string_to_datetime(time_string_candidate_1, current_time_for_parsing)
            if temp_scheduled_time:
                scheduled_time = temp_scheduled_time
                reminder_message = parts[1].strip()
                logger.debug(f"handle_reminder_command: Heuristic (time before 'to'). Message='{reminder_message}', Time='{time_string_candidate_1}'")
            else:
                # Try parsing time from second part, first part is message
                time_string_candidate_2 = parts[1].strip()
                temp_scheduled_time = parse_time_string_to_datetime(time_string_candidate_2, current_time_for_parsing)
                if temp_scheduled_time:
                    scheduled_time = temp_scheduled_time
                    reminder_message = parts[0].strip()
                    logger.debug(f"handle_reminder_command: Heuristic (time after 'to'). Message='{reminder_message}', Time='{time_string_candidate_2}'")
                else:
                    logger.debug(f"handle_reminder_command: Heuristic with 'to' failed to find time in either part.")
        else: # No 'to' keyword, assume time is at end, or start.
            # Try to extract a time from the end of the string
            time_match_at_end = re.search(rf"\b(?:at|on|in)?\s*({time_phrase_pattern}|{date_phrase_pattern}(?:\s*(?:at|on)\s*{time_phrase_pattern})?)\s*$", text_for_parsing, re.IGNORECASE)
            if time_match_at_end:
                time_string_candidate = time_match_at_end.group(1).strip()
                temp_scheduled_time = parse_time_string_to_datetime(time_string_candidate, current_time_for_parsing)
                if temp_scheduled_time:
                    scheduled_time = temp_scheduled_time
                    # Message is everything before the time string
                    reminder_message = text_for_parsing[:time_match_at_end.start()].strip()
                    # Clean up any residual "at/on/in" from the message
                    reminder_message = re.sub(r"(?:at|on|in)\s*$", "", reminder_message, flags=re.IGNORECASE).strip()
                    logger.debug(f"handle_reminder_command: Time found at end. Message='{reminder_message}', Time='{time_string_candidate}'")
                else:
                    logger.debug(f"handle_reminder_command: Failed to parse time from end candidate '{time_string_candidate}'")
            
            if not scheduled_time:
                # Last resort: Try to find *any* parsable time string within the input
                # This is less reliable for message extraction.
                # Iterate through potential time components
                time_candidates = re.findall(rf"(?:at|on|in)?\s*({time_phrase_pattern}|{date_phrase_pattern}(?:\s*(?:at|on)\s*{time_phrase_pattern})?)", text_for_parsing, re.IGNORECASE)
                
                found_time_part = None
                for tc in time_candidates:
                    # `tc` might be a tuple if there are capturing groups, we need the first actual string
                    time_str_to_parse = tc[0] if isinstance(tc, tuple) else tc 
                    
                    temp_scheduled_time = parse_time_string_to_datetime(time_str_to_parse, current_time_for_parsing)
                    if temp_scheduled_time:
                        scheduled_time = temp_scheduled_time
                        found_time_part = time_str_to_parse
                        break # Found a valid time, stop searching

                if scheduled_time and found_time_part:
                    # Try to remove the found time part from the original string to get the message
                    # This is imperfect as regex finds might not be exact substrings
                    message_temp = text_for_parsing.replace(found_time_part, "").replace("at", "").replace("on", "").replace("in", "").strip()
                    
                    # If message_temp is empty or just whitespace, or too short, maybe the original text *was* just the time.
                    if not message_temp or len(message_temp) < 3: # Arbitrary small length check
                        reminder_message = "a reminder" # Default message
                    else:
                        reminder_message = message_temp
                    logger.debug(f"handle_reminder_command: General time found. Message='{reminder_message}', Time='{found_time_part}'")
                else:
                    logger.debug(f"handle_reminder_command: No parsable time found after all attempts.")

    # Final validation and response
    if scheduled_time and reminder_message:
        success = await set_new_reminder(
            message=reminder_message,
            scheduled_time=scheduled_time,
            target_channel=target_channel_id,
            user_id=target_user_id, # This is the user who requested the reminder
            say_function=say_function
        )
        if not success:
            logger.warning(f"Failed to set reminder due to past time, response handled by set_new_reminder.")
    else:
        logger.warning(f"handle_reminder_command: Could not parse time or message. Text='{text_for_parsing}'")
        await say_function(
            channel=user_id,
            text=f"Sorry <@{user_id}>, I couldn't understand the time or message for your reminder. "
                 f"Please try again using formats like:\n"
                 f"`remind me in 5 minutes to take a break`\n"
                 f"`remind #general tomorrow at 9 AM to do standup`\n"
                 f"Or just type `remind help` for more options.",
            ephemeral=True
        )