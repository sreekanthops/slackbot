import asyncio
import re
import logging
import pytz
import os
from datetime import datetime, timedelta, time, date

logger = logging.getLogger(__name__)

reminders_store = {}
next_reminder_id = 1
slack_client = None # This will be set by initialize_reminder_system

# Define your bot's timezone from environment variable, default to UTC for safety if not set
# This string should be set by main.py based on its environment variable
BOT_TIMEZONE_STR = os.getenv("BOT_TIMEZONE", "UTC") 
BOT_TIMEZONE = pytz.timezone("UTC") # Default, will be updated by initialize_reminder_system

def initialize_reminder_system(client):
    global slack_client, BOT_TIMEZONE
    if slack_client is None: # Only initialize if not already set
        slack_client = client
        
        # Ensure BOT_TIMEZONE is properly set up here, in case main.py already passed the string
        try:
            BOT_TIMEZONE = pytz.timezone(BOT_TIMEZONE_STR)
            logger.info(f"Reminder system initialized. Bot timezone set to: {BOT_TIMEZONE.tzname(datetime.now())} ({BOT_TIMEZONE_STR})")
        except pytz.UnknownTimeZoneError:
            logger.error(f"Unknown BOT_TIMEZONE specified: {BOT_TIMEZONE_STR}. Defaulting to UTC for reminder system.")
            BOT_TIMEZONE = pytz.timezone("UTC")

        # Start the reminder checking loop as a background task
        asyncio.create_task(check_reminders_loop())
    else:
        logger.info("Reminder system already initialized.")

async def set_new_reminder(message: str, scheduled_time: datetime, target_channel: str, user_id: str, say_function):
    global next_reminder_id

    # Ensure scheduled_time is timezone-aware in BOT_TIMEZONE if it's naive
    if scheduled_time.tzinfo is None or scheduled_time.tzinfo.utcoffset(scheduled_time) is None:
        scheduled_time = BOT_TIMEZONE.localize(scheduled_time)
        logger.debug(f"set_new_reminder: Naive scheduled_time localized to BOT_TIMEZONE: {scheduled_time}")
    
    # Convert to UTC for storage and consistent comparison (best practice)
    scheduled_time_utc = scheduled_time.astimezone(pytz.utc)

    now_utc = datetime.now(pytz.utc)
    
    logger.debug(f"set_new_reminder: Comparing scheduled_time_utc ({scheduled_time_utc}) vs now_utc ({now_utc})")
    logger.debug(f"set_new_reminder: Is scheduled_time_utc <= now_utc? {scheduled_time_utc <= now_utc}")

    # Check if the scheduled time is in the past (allow a small buffer for processing time)
    # Give a 5-second buffer to account for network latency/processing time
    if scheduled_time_utc <= now_utc + timedelta(seconds=5): 
        logger.warning(f"set_new_reminder: Attempted to set reminder in the past or too soon. Scheduled UTC: {scheduled_time_utc}, Current UTC: {now_utc}")
        await say_function(channel=user_id, text=f"Sorry <@{user_id}>, I can't set a reminder for a time in the past or too soon. Please try again with a future time.", ephemeral=True)
        return False

    reminder_id = f"reminder_{next_reminder_id}"
    next_reminder_id += 1

    new_reminder = {
        "id": reminder_id,
        "message": message,
        "scheduled_time": scheduled_time_utc, # Stored in UTC
        "target_channel": target_channel,
        "user_id": user_id,
        "set_at": datetime.now(pytz.utc).isoformat() # Store set_at as ISO format string
    }
    reminders_store[reminder_id] = new_reminder
    logger.info(f"Reminder set: {new_reminder}")

    # Get user's local timezone aware datetime for display
    user_local_time_for_display = await get_user_timezone_aware_datetime(user_id, scheduled_time_utc) 
    formatted_time = user_local_time_for_display.strftime("%A, %B %d, %Y at %I:%M %p %Z")

    confirmation_message = f"Got it! I'll remind <@{user_id}> about '{message}' on {formatted_time}."
    if target_channel != user_id:
        # If target channel is a public/private channel (starts with C or G for group DMs/MPIMs)
        if target_channel.startswith('C') or target_channel.startswith('G'): 
             confirmation_message = f"Got it! I'll remind <@{user_id}> (and post in <#{target_channel}>) about '{message}' on {formatted_time}."
    
    # Send ephemeral confirmation to the user who invoked the command, in their current channel
    # The `say_function` is usually `app.client.chat_postEphemeral` or similar that can target the `channel` and `ephemeral` args
    await say_function(channel=user_id, text=confirmation_message, ephemeral=True) 
    logger.info(f"Confirmation sent for reminder ID {reminder_id}.")
    return True


async def check_reminders_loop():
    while True:
        await asyncio.sleep(10) # Check every 10 seconds to reduce load
        now_utc = datetime.now(pytz.utc)
        
        reminders_to_trigger_ids = []
        # Create a list copy to allow modification of reminders_store during iteration
        for reminder_id, reminder in list(reminders_store.items()):
            # Ensure 'scheduled_time' is a datetime object, not a string if loaded from persistence
            if isinstance(reminder["scheduled_time"], str):
                try:
                    reminder["scheduled_time"] = datetime.fromisoformat(reminder["scheduled_time"]).replace(tzinfo=pytz.utc)
                except ValueError:
                    logger.error(f"Invalid scheduled_time format for reminder {reminder_id}: {reminder['scheduled_time']}")
                    continue # Skip this reminder if time is malformed

            if now_utc >= reminder["scheduled_time"]:
                reminders_to_trigger_ids.append(reminder_id)
        
        for reminder_id in reminders_to_trigger_ids:
            await send_reminder(reminder_id)
            

async def send_reminder(reminder_id):
    if reminder_id in reminders_store:
        reminder = reminders_store[reminder_id]
        message = reminder["message"]
        channel = reminder["target_channel"]
        user_id = reminder["user_id"] # User to be mentioned in the reminder

        if slack_client is None:
            logger.error(f"Slack client not initialized when trying to send reminder {reminder_id}. Cannot send reminder.")
            return

        try:
            # Use slack_client directly for chat_postMessage
            await slack_client.chat_postMessage(
                channel=channel,
                text=f"🔔 Reminder for <@{user_id}>: {message}"
            )
            logger.info(f"Reminder '{reminder_id}' sent for '{message}' to {channel}.")
            del reminders_store[reminder_id] # Remove after sending
        except Exception as e:
            logger.error(f"Error sending reminder '{reminder_id}' to {channel}: {e}", exc_info=True)
    else:
        logger.warning(f"Attempted to send non-existent reminder {reminder_id}.")

async def get_user_timezone_aware_datetime(user_id: str, utc_datetime: datetime) -> datetime:
    """
    Fetches a user's timezone from Slack and converts a UTC datetime to that timezone.
    Falls back to bot's configured timezone if user's cannot be determined.
    """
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
                # pytz.FixedOffset creates a timezone object for a fixed UTC offset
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
    """Parses a string like '2pm', '14:30', '9:00' into a datetime.time object."""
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
                # Handle cases like "2pm" by adding ":00" for strptime, requires 'am' or 'pm'
                if re.fullmatch(r"\d{1,2}(?:am|pm)", time_str):
                    parsed_time = datetime.strptime(f"{time_str[:-2]}:00{time_str[-2:]}", "%I:%M%p").time()
                    logger.debug(f"_parse_time_of_day_component matched '{time_str}' with '{fmt}' -> {parsed_time}")
                    return parsed_time
                else:
                    continue # Skip to next format if it doesn't match the specific regex for %I%p
            elif fmt == "%H":
                # Handle cases like "14" by adding ":00" for strptime, requires only digits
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
    """
    Parses a string like 'today', 'tomorrow', 'next monday', '6/25', 'june 25th 2024' into a datetime.date object.
    `base_datetime` should be timezone-aware (bot's timezone) for accurate "today/tomorrow" calculations.
    """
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
        parsed_date = today_date - timedelta(days=1) # Less common for reminders, but included
        logger.debug(f"_parse_date_component: matched 'yesterday' -> {parsed_date}")
        return parsed_date

    weekday_map = {
        "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
        "friday": 4, "saturday": 5, "sunday": 6
    }
    # Adjusted regex to handle "next" or just weekday name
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
    """Parses a numeric value and unit into a timedelta object (e.g., 5, "minutes")."""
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
    """
    Parses a natural language time string into a timezone-aware datetime object.
    `current_datetime_input` should be timezone-aware (bot's timezone) as a reference.
    """
    time_string_lower = time_string.lower().strip() 
    
    # Ensure current_datetime is localized to BOT_TIMEZONE for consistent parsing base
    if current_datetime_input.tzinfo is None or current_datetime_input.tzinfo.utcoffset(current_datetime_input) is None:
        current_datetime = BOT_TIMEZONE.localize(current_datetime_input)
    else:
        current_datetime = current_datetime_input.astimezone(BOT_TIMEZONE)

    logger.debug(f"*** parse_time_string_to_datetime: Input='{time_string_lower}', Relative to='{current_datetime}' ({current_datetime.tzinfo}) ***")

    # Define common patterns for date and time phrases locally within this function
    # Regex for a time component (e.g., "2pm", "14:30")
    time_phrase_pattern = r"\b(?:\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?)\b" 
    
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
        # Compare as if both are just times on the current day, then adjust date
        if scheduled_datetime.time() <= current_datetime.time(): # Only compare time part if on same date
             # If the time has passed on the current day, set for tomorrow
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
        # Ensure comparison is done with timezone awareness
        if final_dt.date() == current_datetime.date() and final_dt.time() <= current_datetime.time():
            final_dt += timedelta(days=1)
            logger.debug(f"parse_time_string_to_datetime: Date-only '{time_string_lower}' parsed, default time (9AM) passed today, moved to next day. Result: {final_dt}")
        else:
            logger.debug(f"parse_time_string_to_datetime: Date-only '{time_string_lower}' parsed. Result: {final_dt}")
        return final_dt
    
    logger.debug(f"parse_time_string_to_datetime: All parsing attempts failed for: '{time_string_lower}'")
    return None

async def handle_reminder_command(text_after_mention: str, user_id: str, channel_id: str, say_function):
    """
    Handles incoming Slack reminder commands (e.g., `@bot remind me in 5 min to drink water`).
    Parses the command, extracts time and message, and sets the reminder.
    """
    logger.debug(f"handle_reminder_command: Received text_after_mention='{text_after_mention}' from user='{user_id}' in channel='{channel_id}'")

    original_command_text_lower = text_after_mention.strip().lower()

    if original_command_text_lower in ["remind", "reminders", "reminder", "help"]: # Included "help" explicitly
        logger.info(f"handle_reminder_command: Bare '{original_command_text_lower}' command received. Displaying help.")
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
                                "`remind to call John in 1 hour` (defaults to your DM if no target specified)\n"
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
                                "_(These will open a form to let you specify what to remind)_"
                }
            },
            {
                "type": "actions",
                "elements": [
                    { 
                        "type": "button",
                        "text": {"type": "plain_text", "text": "In 5 min", "emoji": True},
                        "value": "5_min_quick_reminder", 
                        "action_id": "quick_reminder_5_min"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "In 15 min", "emoji": True},
                        "value": "15_min_quick_reminder",
                        "action_id": "quick_reminder_15_min"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "In 1 hour", "emoji": True},
                        "value": "1_hour_quick_reminder",
                        "action_id": "quick_reminder_1_hour"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "In 6 hours", "emoji": True},
                        "value": "6_hours_quick_reminder",
                        "action_id": "quick_reminder_6_hours"
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Tomorrow 9 AM", "emoji": True},
                        "value": "9am_tomorrow_quick_reminder",
                        "action_id": "quick_reminder_0_9am" # 0 for value as it's not a duration
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "In 1 day", "emoji": True},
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
    target_channel_id = user_id # Default target channel is the user's DM
    # user_id variable will be used as the person to be mentioned in the reminder itself
    
    # Make a mutable copy for parsing, ensuring we start with the original input
    initial_text_for_parsing = text_after_mention.strip()
    logger.debug(f"handle_reminder_command: Initial text_for_parsing (after 'help' check)='{initial_text_for_parsing}'")

    # Regex to capture optional "remind/reminder/reminders" followed by optional target, then the rest.
    # Group 1: command word (e.g., "remind")
    # Group 2: target (e.g., "me", "#channel", "<@user>")
    # Group 3: the rest of the command string
    command_and_target_pattern = re.match(r"^(remind|reminder)s?\b\s*(me|#\w+|<@\w+>)?\s*(.*)", initial_text_for_parsing, re.IGNORECASE)

    text_for_parsing = initial_text_for_parsing # Default to original if no match
    
    if command_and_target_pattern:
        parsed_target_string = command_and_target_pattern.group(2) 
        text_for_parsing = command_and_target_pattern.group(3).strip() # This is the actual time/message part
        
        logger.debug(f"handle_reminder_command: Command/target matched. Target='{parsed_target_string}'. Remaining text_for_parsing='{text_for_parsing}'")

        if parsed_target_string:
            parsed_target_string = parsed_target_string.lower()
            if parsed_target_string == "me":
                logger.debug(f"handle_reminder_command: Explicit 'me' target. Reminder will go to user's DM.")
                target_channel_id = user_id
            elif parsed_target_string.startswith('#'):
                channel_name = parsed_target_string[1:]
                try:
                    if slack_client is None:
                        logger.error("Slack client not initialized for channel lookup in handle_reminder_command.")
                        await say_function(channel=channel_id, text="Sorry, an internal error occurred (Slack client not ready).", ephemeral=True)
                        return

                    # Fetch all channels (public and private) and find by normalized name
                    response = await slack_client.conversations_list(types="public_channel,private_channel")
                    found_channel_id = None
                    for c in response["channels"]:
                        if c["name_normalized"] == channel_name:
                            found_channel_id = c["id"]
                            break
                    if found_channel_id:
                        target_channel_id = found_channel_id
                        logger.debug(f"handle_reminder_command: Explicit channel target: '{channel_name}' -> '{target_channel_id}'.")
                    else:
                        await say_function(channel=channel_id, text=f"Sorry <@{user_id}>, I couldn't find a channel named `#{channel_name}`. Please make sure the bot is in the channel if it's private.")
                        return
                except Exception as e:
                    logger.error(f"handle_reminder_command: Error resolving channel name '{channel_name}': {e}", exc_info=True)
                    await say_function(channel=channel_id, text=f"Error resolving channel `#{channel_name}`. Please try again.")
                    return
            elif parsed_target_string.startswith('<@'):
                # When a user is mentioned, the reminder message itself goes to their DM
                # and mentions them. The original user is still the one who set it.
                target_user_id_mentioned = parsed_target_string.strip('<@>')
                target_channel_id = target_user_id_mentioned # Reminder message goes to mentioned user's DM
                user_id = target_user_id_mentioned # The mentioned user is the recipient of the reminder
                logger.debug(f"handle_reminder_command: Explicit user mention target: <@{target_user_id_mentioned}>. Reminder will go to their DM and mention them.")
        else:
            logger.debug(f"handle_reminder_command: No explicit target keyword found after command. Defaulting to 'me'.")
            # target_channel_id and user_id remain default (original user's DM)
    else:
        logger.debug(f"handle_reminder_command: No initial command word or target pattern detected. Proceeding with full text_after_mention.")
        # `text_for_parsing` remains `initial_text_for_parsing` as set above.

    # Extract time string and reminder message
    # Look for "at <time>", "on <date>", "in <duration>"
    time_phrases = [
        # Note: (?:...) creates a non-capturing group.
        # This makes the main match group (match.group(1)) contain only the relevant time string.
        r"(?:at|on)\s+(" + time_phrase_pattern + r"(?:\s+(?:on|for)\s+)?" + date_phrase_pattern + r")", # at <time> on <date> / at <time> for <date>
        r"(?:at|on)\s+(" + date_phrase_pattern + r"(?:\s+(?:at|for)\s+)?" + time_phrase_pattern + r")", # at <date> at <time> / at <date> for <time>
        r"(?:at|on)\s+(" + time_phrase_pattern + r")", # at <time>
        r"(?:at|on)\s+(" + date_phrase_pattern + r")", # on <date>
        r"(in\s+\d+\s*(?:second|seconds|sec|s|minute|minutes|min|mins|hour|hours|hr|hrs|day|days|week|weeks|wk|wks)\b)" # in <duration>
    ]

    time_string_found = None
    reminder_message = text_for_parsing # Default to full text, then remove time part

    for pattern in time_phrases:
        match = re.search(pattern, text_for_parsing, re.IGNORECASE)
        if match:
            time_string_found = match.group(1).strip()
            # Remove the time string part from the reminder_message
            reminder_message = text_for_parsing.replace(match.group(0), "").strip()
            break # Found a time phrase, stop searching

    if not time_string_found:
        await say_function(channel=channel_id, text=f"Sorry <@{user_id}>, I couldn't understand when to set the reminder. Please specify a time or date, e.g., `remind me in 5 minutes to take a break` or `remind tomorrow at 9am to do standup`.", ephemeral=True)
        return

    # If the message is empty after parsing out time, provide a default
    if not reminder_message or reminder_message.lower() in ["to", "that", "about"]:
        reminder_message = "something" # Default message if only time was specified

    logger.debug(f"handle_reminder_command: Time string found='{time_string_found}', Reminder message='{reminder_message}'")

    # Pass current time localized to BOT_TIMEZONE for consistent parsing base
    scheduled_time = parse_time_string_to_datetime(time_string_found, datetime.now(BOT_TIMEZONE))

    if scheduled_time:
        await set_new_reminder(reminder_message, scheduled_time, target_channel_id, user_id, say_function)
    else:
        await say_function(channel=channel_id, text=f"Sorry <@{user_id}>, I couldn't understand the time '{time_string_found}'. Please try a different format.", ephemeral=True)