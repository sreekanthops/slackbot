# services/oncall.py

import requests
import os
from datetime import datetime, timedelta
import pytz
import logging
from collections import defaultdict
import re
import asyncio # Added for async operations and potential delays if needed for API calls

logger = logging.getLogger(__name__)

# --- Configuration for PagerDuty API (These will be set later by initialize_oncall_service) ---
_PD_API_KEY = None
_PD_USER_EMAIL = None # This will be used in the 'From' header for PagerDuty API requests
_PAGERDUTY_API_HEADERS = None
_LOCAL_TIMEZONE = None # Stores the pytz timezone object configured for the bot

# --- Global Slack client instance for lookup within oncall service ---
# This will be set by main.py using set_slack_client_for_oncall_service()
slack_client_for_oncall_service = None

# --- PagerDuty User IDs to Query (Customize this list with your PagerDuty User IDs) ---
TARGET_USER_IDS = [
    'PHIJZ8M', 'PKE13WP', 'PH4D2GM', 'P9TH8KT', 'PYJRQN2',
    'PBTJ9SG', 'PHBX7BZ'
    # Add or remove PagerDuty User IDs as needed
]

PAGERDUTY_BASE_URL = "https://api.pagerduty.com"
MAX_GAP_FOR_CONSOLIDATION = timedelta(hours=1) # Reduced gap for consolidation for tighter shifts

# --- Initialization Functions ---

def initialize_oncall_service(bot_timezone_str: str):
    """
    Initializes the on-call service's configuration using environment variables.
    This function MUST be called from main.py AFTER load_dotenv() has run.
    """
    global _PD_API_KEY, _PD_USER_EMAIL, _PAGERDUTY_API_HEADERS, _LOCAL_TIMEZONE
    _PD_API_KEY = os.getenv("PAGERDUTY_API_KEY")
    _PD_USER_EMAIL = os.getenv("PAGERDUTY_USER_EMAIL")
    logger.info(f"DEBUG_ONCALL_INIT: PAGERDUTY_API_KEY: {'Set' if _PD_API_KEY else 'Not Set'}")
    logger.info(f"DEBUG_ONCALL_INIT: PAGERDUTY_USER_EMAIL: {'Set' if _PD_USER_EMAIL else 'Not Set'}")
    if not _PD_API_KEY or not _PD_USER_EMAIL:
        logger.critical("Error: PagerDuty API key or email is not set in environment variables. "
                        "On-call service will not function correctly. Please check your .env file.")
        return False
    _PAGERDUTY_API_HEADERS = {
        "Accept": "application/vnd.pagerduty+json;version=2",
        "Authorization": f"Token token={_PD_API_KEY}",
        "Content-Type": "application/json",
        "From": _PD_USER_EMAIL
    }
    try:
        _LOCAL_TIMEZONE = pytz.timezone(bot_timezone_str)
        logger.debug(f"Local timezone for oncall service set to: {bot_timezone_str}")
    except pytz.UnknownTimeZoneError:
        logger.error(f"Unknown timezone specified for BOT_TIMEZONE: {bot_timezone_str}. Defaulting to UTC for display.")
        _LOCAL_TIMEZONE = pytz.utc
    logger.info("On-call service configuration initialized successfully.")
    return True

def set_slack_client_for_oncall_service(client):
    """
    Sets the Slack client instance for the on-call service.
    This allows the on-call service to make Slack API calls (e.g., user lookups).
    This MUST be called from main.py after the Slack Bolt App is initialized.
    """
    global slack_client_for_oncall_service
    slack_client_for_oncall_service = client
    logger.info("Slack client for on-call service has been set.")

# --- PagerDuty API Interaction Function ---

# Changed to async as it might involve network operations and to align with main.py's async calls
async def fetch_oncall_schedule_from_pagerduty(user_ids: list, days_in_future: int = 7) -> list | None:
    """
    Fetches the on-call schedule for a list of specific PagerDuty User IDs from the PagerDuty API.
    Handles pagination to retrieve all available shifts within the timeframe.
    Returns a list of raw on-call entry dictionaries or None if an error occurs.
    """
    if not _PD_API_KEY or not _PD_USER_EMAIL or not _PAGERDUTY_API_HEADERS:
        logger.critical("Error: PagerDuty API key, email, or headers are not configured. Call initialize_oncall_service() first.")
        return None

    if not user_ids:
        logger.warning("Warning: TARGET_USER_IDS list is empty. No users to query for on-call.")
        return []

    now_utc = datetime.now(pytz.utc)
    until_utc = now_utc + timedelta(days=days_in_future)

    params = {
        "user_ids[]": user_ids,
        "since": now_utc.isoformat(),
        "until": until_utc.isoformat(),
        "include[]": ["schedules", "users"],
        "limit": 100
    }

    all_oncalls = []
    offset = 0
    more_pages_exist = True

    try:
        user_id_preview = ', '.join(user_ids[:3]) + ('...' if len(user_ids) > 3 else '')
        logger.debug(f"Attempting to fetch on-call schedule for users [{user_id_preview}] from PagerDuty API "
                     f"({now_utc.strftime('%Y-%m-%d %H:%M UTC')} to {until_utc.strftime('%Y-%m-%d %H:%M UTC')})...")

        while more_pages_exist:
            params['offset'] = offset
            # Use await for requests.get if you are using an async HTTP client (e.g., aiohttp, httpx)
            # If you are using synchronous 'requests' library, this function should not be async
            # or you should run requests.get in a separate thread/process executor.
            # For simplicity, assuming requests.get is blocking and calling directly,
            # but in a production async app, you'd want to make this non-blocking.
            response = requests.get(
                f"{PAGERDUTY_BASE_URL}/oncalls",
                headers=_PAGERDUTY_API_HEADERS,
                params=params
            )
            response.raise_for_status()

            json_data = response.json()
            data = json_data.get("oncalls", [])
            all_oncalls.extend(data)

            more_pages_exist = json_data.get('more', False)
            offset += json_data.get('limit', 100)

            if more_pages_exist:
                logger.debug(f"Fetched {len(data)} shifts, more available. Fetching next page from offset {offset}...")

        logger.debug(f"Successfully fetched a total of {len(all_oncalls)} on-call entries from PagerDuty API.")
        return all_oncalls

    except requests.exceptions.RequestException as e:
        logger.error(f"Network or PagerDuty API error during fetch: {e}")
        if hasattr(e, 'response') and e.response is not None:
            logger.error(f"PagerDuty API responded with status {e.response.status_code}: {e.response.text}")
        return None
    except Exception as e:
        logger.error(f"An unexpected error occurred during schedule fetch: {e}", exc_info=True)
        return None

# --- Data Processing and Consolidation Functions ---

def _consolidate_shifts(shifts: list) -> list:
    """
    Consolidates a list of shifts (e.g., primary or backup) for a single user
    into longer, contiguous blocks if they are on the same schedule and within a MAX_GAP.
    This version specifically aims to consolidate shifts that might represent a continuous
    period for a person, especially across midnight, if they are on the same schedule
    and the gap between them is minimal (e.g., 0-60 minutes).
    """
    if not shifts:
        return []
    shifts.sort(key=lambda x: x['start'])

    consolidated = []
    current_shift = dict(shifts[0]) # Make a copy to avoid modifying original list elements

    for i in range(1, len(shifts)):
        next_shift = dict(shifts[i]) # Make a copy
        # Check if shifts are on the same schedule (important for consolidation logic)
        same_schedule = (current_shift.get('schedule_id') == next_shift.get('schedule_id'))

        # Calculate gap between shifts. PagerDuty shifts can sometimes have tiny gaps or overlaps.
        # Consider a shift continuous if the next one starts within MAX_GAP_FOR_CONSOLIDATION
        # of the current one's end, and they are on the same schedule.
        gap = next_shift['start'] - current_shift['end']

        if same_schedule and gap < MAX_GAP_FOR_CONSOLIDATION: # Allow for small gaps/overlaps to consolidate
            current_shift['end'] = max(current_shift['end'], next_shift['end'])
        else:
            consolidated.append(current_shift)
            current_shift = next_shift
    consolidated.append(current_shift)
    return consolidated

def process_oncalls_for_display(raw_oncalls: list) -> dict:
    """
    Processes raw PagerDuty on-call data, grouping shifts by user,
    categorizing them into primary (Level 1) and backup (Level >1),
    and then consolidating continuous blocks for each category.
    Includes user email for Slack mapping.
    Returns a dictionary of processed user data, keyed by PagerDuty User ID.
    """
    user_data = defaultdict(lambda: {
        'name': 'Unknown User',
        'email': None,
        'primary_raw': [],
        'backup_raw': []
    })

    for shift_index, shift_entry in enumerate(raw_oncalls):
        user_id = shift_entry.get('user', {}).get('id')
        user_summary = shift_entry.get('user', {}).get('summary')
        user_email = shift_entry.get('user', {}).get('email')

        if not user_id:
            logger.warning(f"On-call entry at index {shift_index} missing user ID, skipping: {shift_entry}")
            continue

        if user_summary and user_data[user_id]['name'] == 'Unknown User':
            user_data[user_id]['name'] = user_summary
        if user_email and user_data[user_id]['email'] is None:
            user_data[user_id]['email'] = user_email

        shift_start_str = shift_entry.get('start')
        shift_end_str = shift_entry.get('end')

        if not shift_start_str or not shift_end_str:
            logger.debug(f"Skipping on-call entry for {user_summary} (ID: {user_id}, Index: {shift_index}) "
                           f"due to missing start/end time. Full entry: {shift_entry}")
            continue

        try:
            # Ensure proper ISO 8601 parsing with timezone info
            start_utc = datetime.fromisoformat(shift_start_str.replace('Z', '+00:00')).astimezone(pytz.utc)
            end_utc = datetime.fromisoformat(shift_end_str.replace('Z', '+00:00')).astimezone(pytz.utc)
        except ValueError as e:
            logger.debug(f"Skipping on-call entry for {user_summary} (ID: {user_id}, Index: {shift_index}) "
                           f"due to invalid date format '{shift_start_str}' or '{shift_end_str}'. Error: {e}")
            continue

        schedule_id = shift_entry.get('schedule', {}).get('id')
        schedule_summary = shift_entry.get('schedule', {}).get('summary', 'Unknown Schedule')

        parsed_shift = {
            'start': start_utc,
            'end': end_utc,
            'schedule_id': schedule_id,
            'schedule_summary': schedule_summary
        }

        escalation_level = shift_entry.get('escalation_level')
        if escalation_level == 1:
            user_data[user_id]['primary_raw'].append(parsed_shift)
        elif escalation_level is not None and escalation_level > 1:
            user_data[user_id]['backup_raw'].append(parsed_shift)
        else:
            logger.debug(f"On-call entry for {user_summary} (ID: {user_id}, Index: {shift_index}) "
                           f"has no valid escalation_level (value: {escalation_level}), skipping categorization: {shift_entry}")

    processed_users = {}
    for user_id, data in user_data.items():
        if data['primary_raw'] or data['backup_raw']:
            processed_users[user_id] = {
                'name': data['name'],
                'email': data['email'],
                'primary_shifts': _consolidate_shifts(data['primary_raw']),
                'backup_shifts': _consolidate_shifts(data['backup_raw'])
            }
    logger.info(f"Processed on-call data for {len(processed_users)} unique users.")
    return processed_users

# --- Huddle-specific On-Call Lookup ---

async def get_current_oncall_person_for_huddle() -> tuple[str | None, str | None]:
    if not _PD_API_KEY or not _PD_USER_EMAIL:
        logger.error("PagerDuty API Key or email not configured. Cannot determine on-call for huddle.")
        return None, None

    if not TARGET_USER_IDS:
        logger.warning("TARGET_USER_IDS list is empty. Cannot determine on-call for huddle.")
        return None, None

    if slack_client_for_oncall_service is None:
        logger.error("Slack client not set in oncall_service. Cannot map PagerDuty user to Slack ID. Call set_slack_client_for_oncall_service().")
        return None, None

    # Made fetch_oncall_schedule_from_pagerduty async, so await it
    raw_oncall_data = await fetch_oncall_schedule_from_pagerduty(TARGET_USER_IDS, days_in_future=1)

    if raw_oncall_data is None:
        logger.error("Failed to fetch raw on-call data from PagerDuty for huddle lookup.")
        return None, None
    elif not raw_oncall_data:
        logger.info("No on-call data found for target users for huddle lookup.")
        return None, None

    processed_oncalls = process_oncalls_for_display(raw_oncall_data)
    now_utc = datetime.now(pytz.utc)
    sorted_users = sorted(processed_oncalls.items(), key=lambda item: item[1]['name'].lower())

    for user_id_key, data in sorted_users:
        for shift in data['primary_shifts']:
            if shift['start'] <= now_utc < shift['end']:
                if data['email']:
                    try:
                        slack_user_lookup_response = await slack_client_for_oncall_service.users_lookupByEmail(email=data['email'])
                        if slack_user_lookup_response["ok"]:
                            found_slack_id = slack_user_lookup_response["user"]["id"]
                            found_pd_name = data['name']
                            logger.info(f"Found current PRIMARY on-call for huddle: {found_pd_name} (Slack ID: {found_slack_id})")
                            return found_slack_id, found_pd_name
                        else:
                            logger.warning(f"Slack lookup failed for primary on-call {data['name']} ({data['email']}): {slack_user_lookup_response['error']}")
                    except Exception as e:
                        logger.error(f"Error looking up Slack ID for primary on-call {data['name']} ({data['email']}): {e}", exc_info=True)
                else:
                    logger.warning(f"No email found for primary on-call PagerDuty user {data['name']} (PD ID: {user_id_key}). Skipping Slack lookup.")

    logger.info("No active primary on-call found or successfully mapped to Slack. Checking for secondary.")

    for user_id_key, data in sorted_users:
        for shift in data['backup_shifts']:
            if shift['start'] <= now_utc < shift['end']:
                if data['email']:
                    try:
                        slack_user_lookup_response = await slack_client_for_oncall_service.users_lookupByEmail(email=data['email'])
                        if slack_user_lookup_response["ok"]:
                            found_slack_id = slack_user_lookup_response["user"]["id"]
                            found_pd_name = data['name']
                            logger.info(f"Found current SECONDARY on-call for huddle: {found_pd_name} (Slack ID: {found_slack_id})")
                            return found_slack_id, found_pd_name
                        else:
                            logger.warning(f"Slack lookup failed for secondary on-call {data['name']} ({data['email']}): {slack_user_lookup_response['error']}")
                    except Exception as e:
                        logger.error(f"Error looking up Slack ID for secondary on-call {data['name']} ({data['email']}): {e}", exc_info=True)
                else:
                    logger.warning(f"No email found for secondary on-call PagerDuty user {data['name']} (PD ID: {user_id_key}). Skipping Slack lookup.")

    logger.info("No active primary or secondary on-call found or successfully mapped to Slack for huddle initiation.")
    return None, None

# --- Function to Get Today's Specific Shift Times from Consolidated Data (display) ---

def _get_todays_specific_shifts(processed_oncalls: dict, target_date: datetime.date, level: str = "primary_shifts"):
    """
    Extracts morning and evening/night shift segments for the given target_date
    from the already processed and consolidated on-call data.
    Ensures that each person appears only once per shift segment (morning, evening/night).
    """
    daily_segments = {
        "morning_shift": [],  # 6 AM to 6 PM
        "evening_night_shift": [], # 6 PM to 6 AM (next day)
    }

    if _LOCAL_TIMEZONE is None:
        logger.error("BOT_TIMEZONE is not initialized in oncall_service. Cannot process shifts for specific times.")
        return daily_segments

    morning_start_naive = datetime(target_date.year, target_date.month, target_date.day, 6, 0, 0)
    morning_end_naive = datetime(target_date.year, target_date.month, target_date.day, 18, 0, 0)
    
    # For the evening/night shift, we consider it from 6 PM today until 6 AM the next day.
    evening_start_naive = datetime(target_date.year, target_date.month, target_date.day, 18, 0, 0)
    evening_end_naive = datetime(target_date.year, target_date.month, target_date.day + 1, 6, 0, 0)

    morning_segment_start = _LOCAL_TIMEZONE.localize(morning_start_naive)
    morning_segment_end = _LOCAL_TIMEZONE.localize(morning_end_naive)
    evening_night_segment_start = _LOCAL_TIMEZONE.localize(evening_start_naive)
    evening_night_segment_end = _LOCAL_TIMEZONE.localize(evening_end_naive)


    added_to_morning = set()
    added_to_evening_night = set()

    for user_id, data in processed_oncalls.items():
        person_name = data['name']
        shifts_to_check = data.get(level, [])

        for shift in shifts_to_check:
            shift_start_dt_local = shift['start'].astimezone(_LOCAL_TIMEZONE)
            shift_end_dt_local = shift['end'].astimezone(_LOCAL_TIMEZONE)

            # Check for Morning Shift overlap (6 AM - 6 PM on target_date)
            if (shift_start_dt_local < morning_segment_end and shift_end_dt_local > morning_segment_start):
                actual_segment_start = max(shift_start_dt_local, morning_segment_start)
                actual_segment_end = min(shift_end_dt_local, morning_segment_end)
                if actual_segment_start < actual_segment_end and person_name not in added_to_morning:
                    daily_segments["morning_shift"].append(
                        (person_name, actual_segment_start.strftime("%I:%M %p"), actual_segment_end.strftime("%I:%M %p"))
                    )
                    added_to_morning.add(person_name)

            # Check for Evening/Night Shift overlap (6 PM on target_date - 6 AM next day)
            if (shift_start_dt_local < evening_night_segment_end and shift_end_dt_local > evening_night_segment_start):
                actual_segment_start = max(shift_start_dt_local, evening_night_segment_start)
                actual_segment_end = min(shift_end_dt_local, evening_night_segment_end)
                if actual_segment_start < actual_segment_end and person_name not in added_to_evening_night:
                    daily_segments["evening_night_shift"].append(
                        (person_name, actual_segment_start.strftime("%I:%M %p"), actual_segment_end.strftime("%I:%M %p"))
                    )
                    added_to_evening_night.add(person_name)
    return daily_segments

# --- Slack Block Generation Functions (for /oncall command) ---

async def get_oncall_today_slack_blocks(user_id: str) -> tuple[list, str]:
    blocks = []
    fallback_text = "Couldn't fetch today's on-call information."

    if not _PD_API_KEY or not _PD_USER_EMAIL or not _PAGERDUTY_API_HEADERS:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"🚨 Sorry <@{user_id}>, I can't fetch on-call information. PagerDuty API key or email is not configured. Please contact an administrator."
            }
        })
        return blocks, "PagerDuty API not configured."

    if _LOCAL_TIMEZONE is None:
        logger.error("BOT_TIMEZONE is not initialized in oncall_service.")
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": "Error: Bot timezone not initialized. Please check your bot's configuration."
            }
        })
        return blocks, "Bot timezone not initialized."

    current_date_for_lookup = datetime.now(_LOCAL_TIMEZONE).date()

    # Await the fetch function
    raw_oncall_data = await fetch_oncall_schedule_from_pagerduty(TARGET_USER_IDS, days_in_future=2)

    if raw_oncall_data is None:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"❌ Apologies <@{user_id}>, I encountered an error fetching data from PagerDuty. Please try again later or check logs."
            }
        })
        return blocks, fallback_text
    elif not raw_oncall_data:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"🗓️ No on-call shifts found for the configured users today."
            }
        })
        return blocks, "No on-call shifts found today."

    processed_oncalls = process_oncalls_for_display(raw_oncall_data)
    todays_primary_shifts = _get_todays_specific_shifts(processed_oncalls, current_date_for_lookup, level="primary_shifts")

    today_formatted = datetime.now(_LOCAL_TIMEZONE).strftime('%Y-%m-%d')
    now_localized_for_tzname = datetime.now(_LOCAL_TIMEZONE)
    timezone_abbr = now_localized_for_tzname.tzname() or 'Unknown Timezone'

    fallback_text = f"Today's Primary On-Call Schedule ({today_formatted} {timezone_abbr}):"

    blocks.append({
        "type": "header",
        "text": {
            "type": "plain_text",
            "text": f"🗓️ Today's Primary On-Call ({today_formatted} {timezone_abbr})",
            "emoji": True
        }
    })

    async def get_person_display(person_name, all_processed_data):
        slack_id = None
        if slack_client_for_oncall_service:
            try:
                user_email_for_lookup = next((data['email'] for uid, data in all_processed_data.items() if data['name'] == person_name), None)
                if user_email_for_lookup:
                    slack_user_lookup_response = await slack_client_for_oncall_service.users_lookupByEmail(email=user_email_for_lookup)
                    if slack_user_lookup_response["ok"]:
                        slack_id = slack_user_lookup_response["user"]["id"]
            except Exception as e:
                logger.warning(f"Failed to lookup Slack ID for {person_name} (email: {user_email_for_lookup if 'user_email_for_lookup' in locals() else 'N/A'}): {e}")
        return f"<@{slack_id}>" if slack_id else person_name

    morning_text_lines = []
    if todays_primary_shifts["morning_shift"]:
        for person, start, end in sorted(todays_primary_shifts["morning_shift"]):
            person_display = await get_person_display(person, processed_oncalls)
            morning_text_lines.append(f"• *{person_display}*: {start} - {end}")
    else:
        morning_text_lines.append("No Level 1 on-call found for this period.")

    blocks.append({
        "type": "section",
        "text": {
            "type": "mrkdwn",
            "text": "*☀️ Morning Shift (6:00 AM - 6:00 PM):*\n" + "\n".join(morning_text_lines)
        }
    })

    evening_night_text_lines = []
    if todays_primary_shifts["evening_night_shift"]:
        for person, start, end in sorted(todays_primary_shifts["evening_night_shift"]):
            person_display = await get_person_display(person, processed_oncalls)
            evening_night_text_lines.append(f"• *{person_display}*: {start} - {end}")
    else:
        evening_night_text_lines.append("No Level 1 on-call found for this period.")

    blocks.append({
        "type": "section",
        "text": {
            "type": "mrkdwn",
            "text": "*🌃 Evening/Night Shift (6:00 PM - 6:00 AM):*\n" + "\n".join(evening_night_text_lines)
        }
    })

    return blocks, fallback_text

def _find_active_backup(time_point: datetime, all_processed_oncalls: dict) -> str:
    """
    Finds the name of a backup person active at a given time_point.
    Returns the name of the first found backup, or "N/A" if none.
    """
    for user_id, data in all_processed_oncalls.items():
        for shift in data['backup_shifts']:
            # Ensure time_point is timezone-aware for comparison with shift start/end
            if time_point.tzinfo is None:
                logger.warning(f"time_point {time_point} is naive. Assuming UTC for backup lookup.")
                time_point = time_point.replace(tzinfo=pytz.utc)

            if shift['start'] <= time_point < shift['end']:
                return data['name']
    return "N/A"

def _format_oncall_table_for_slack(processed_oncalls: dict, days_to_show: int, current_local_dt: datetime, max_chunk_size: int = 2800) -> list[str]:
    """
    Formats the on-call schedule for a given number of days into a list of table-like Markdown strings,
    chunking them to respect Slack's 3000-character limit per block.
    This version includes a 'Backup' column instead of 'Level' and 'Schedule'.
    Consolidates shifts for the same person if they are continuous (e.g., across midnight).
    """
    if not processed_oncalls:
        return ["No on-call data available."]

    if _LOCAL_TIMEZONE is None:
        logger.error("BOT_TIMEZONE is not initialized in oncall_service. Cannot format on-call table.")
        return ["Error: Bot timezone not initialized for table formatting."]

    all_table_lines = []
    # Table Header with new columns
    header = f"{'Date':<12} | {'Time (Local)':<20} | {'Primary Person':<20} | {'Backup':<20}"
    separator = "-" * (12 + 3 + 20 + 3 + 20 + 3 + 20) # Adjust separator length based on column widths
    current_chunk_lines = ["```", header, separator]
    current_chunk_length = len("```") + len(header) + len(separator) + 2 # +2 for newlines

    # Compile all relevant shifts (primary and backup) for easy lookup by time
    all_shifts_by_time = defaultdict(list)
    for user_id, data in processed_oncalls.items():
        # Iterate over consolidated primary shifts
        for shift in data['primary_shifts']:
            all_shifts_by_time['primary'].append({
                'name': data['name'],
                'start': shift['start'],
                'end': shift['end'],
            })
        # Iterate over consolidated backup shifts
        for shift in data['backup_shifts']:
            all_shifts_by_time['backup'].append({
                'name': data['name'],
                'start': shift['start'],
                'end': shift['end'],
            })

    # Sort shifts by start time
    all_shifts_by_time['primary'].sort(key=lambda x: x['start'])
    all_shifts_by_time['backup'].sort(key=lambda x: x['start'])

    for i in range(days_to_show):
        target_date = (current_local_dt + timedelta(days=i)).date()
        date_str = target_date.strftime('%a, %b %d')

        # Create localized datetime objects for the start and end of the current day
        # using _LOCAL_TIMEZONE, so comparisons with localized shifts are correct.
        day_start_local = _LOCAL_TIMEZONE.localize(datetime(target_date.year, target_date.month, target_date.day, 0, 0, 0))
        day_end_local = _LOCAL_TIMEZONE.localize(datetime(target_date.year, target_date.month, target_date.day, 23, 59, 59, 999999))


        # Filter primary shifts relevant for this specific day
        daily_primary_shifts = []
        for shift in all_shifts_by_time['primary']:
            shift_start_local = shift['start'].astimezone(_LOCAL_TIMEZONE)
            shift_end_local = shift['end'].astimezone(_LOCAL_TIMEZONE)

            if (shift_start_local < day_end_local and shift_end_local > day_start_local):
                # If a shift starts before today but extends into today,
                # or starts today and ends after today, adjust display times.
                display_start_local = max(shift_start_local, day_start_local)
                display_end_local = min(shift_end_local, day_end_local)

                if display_start_local < display_end_local: # Ensure there's actual overlap
                    daily_primary_shifts.append({
                        'person': shift['name'],
                        'start_time': display_start_local,
                        'end_time': display_end_local,
                    })

        # Sort daily primary shifts by start time
        daily_primary_shifts.sort(key=lambda x: x['start_time'])

        if daily_primary_shifts:
            # We need to re-consolidate here for display purposes to show continuous blocks
            # for the same person, even if PagerDuty returned them as separate segments.
            # Example: Person A 6pm-12am, Person A 12am-6am -> show as Person A 6pm-6am
            consolidated_display_shifts = []
            if daily_primary_shifts:
                current_display_shift = {**daily_primary_shifts[0]} # Make a copy
                for j in range(1, len(daily_primary_shifts)):
                    next_display_shift = daily_primary_shifts[j]
                    # Check if the next shift is for the same person and immediately follows
                    # or overlaps with the current one, within a small tolerance (e.g., 1 minute).
                    # This is key for consolidating 6pm-12am and 12am-6am if it's the same person.
                    if (current_display_shift['person'] == next_display_shift['person'] and
                        next_display_shift['start_time'] - current_display_shift['end_time'] < timedelta(minutes=1)):
                        current_display_shift['end_time'] = max(current_display_shift['end_time'], next_display_shift['end_time'])
                    else:
                        consolidated_display_shifts.append(current_display_shift)
                        current_display_shift = {**next_display_shift}
                consolidated_display_shifts.append(current_display_shift)

            for shift in consolidated_display_shifts:
                # Find active backup for the middle of this primary shift's display time
                mid_shift_time = shift['start_time'] + (shift['end_time'] - shift['start_time']) / 2
                # Pass mid_shift_time in UTC for _find_active_backup
                backup_person = _find_active_backup(mid_shift_time.astimezone(pytz.utc), processed_oncalls)

                line = (
                    f"{date_str:<12} | "
                    f"{shift['start_time'].strftime('%I:%M %p')} - {shift['end_time'].strftime('%I:%M %p'):<8} | "
                    f"{shift['person']:<20} | "
                    f"{backup_person:<20}"
                )

                if current_chunk_length + len(line) + 1 + len("```") > max_chunk_size:
                    current_chunk_lines.append("```")
                    all_table_lines.append("\n".join(current_chunk_lines))
                    current_chunk_lines = ["```", header, separator]
                    current_chunk_length = len("```") + len(header) + len(separator) + 2

                current_chunk_lines.append(line)
                current_chunk_length += len(line) + 1

        else:
            line = f"{date_str:<12} | {'No Primary On-Call':<20} | {'':<20} | {'':<20}"
            if current_chunk_length + len(line) + 1 + len("```") > max_chunk_size:
                current_chunk_lines.append("```")
                all_table_lines.append("\n".join(current_chunk_lines))
                current_chunk_lines = ["```", header, separator]
                current_chunk_length = len("```") + len(header) + len(separator) + 2

            current_chunk_lines.append(line)
            current_chunk_length += len(line) + 1

    if len(current_chunk_lines) > 2: # Check if there's content beyond header/separator
        current_chunk_lines.append("```")
        all_table_lines.append("\n".join(current_chunk_lines))

    return all_table_lines

async def get_oncall_1week_slack_blocks(user_id: str) -> tuple[list, str]:
    blocks = []
    fallback_text = "Couldn't fetch 1-week on-call schedule."

    if not _PD_API_KEY or not _PD_USER_EMAIL or not _PAGERDUTY_API_HEADERS:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"🚨 Sorry <@{user_id}>, I can't fetch on-call information. PagerDuty API key or email is not configured. Please contact an administrator."
            }
        })
        return blocks, "PagerDuty API not configured."

    if _LOCAL_TIMEZONE is None:
        logger.error("BOT_TIMEZONE is not initialized in oncall_service.")
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": "Error: Bot timezone not initialized. Please check your bot's configuration."
            }
        })
        return blocks, "Bot timezone not initialized."

    # Await the fetch function
    raw_oncall_data = await fetch_oncall_schedule_from_pagerduty(TARGET_USER_IDS, days_in_future=7)

    if raw_oncall_data is None:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"❌ Apologies <@{user_id}>, I encountered an error fetching data from PagerDuty. Please try again later or check logs."
            }
        })
        return blocks, fallback_text
    elif not raw_oncall_data:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"🗓️ No on-call shifts found for the configured users in the next 7 days."
            }
        })
        return blocks, "No on-call shifts found for next 7 days."

    processed_oncalls = process_oncalls_for_display(raw_oncall_data)
    now_localized_for_tzname = datetime.now(_LOCAL_TIMEZONE)
    timezone_abbr = now_localized_for_tzname.tzname() or 'Unknown Timezone'

    fallback_text = f"Upcoming 7-Day On-Call Schedule ({timezone_abbr}):"
    blocks.append({
        "type": "header",
        "text": {
            "type": "plain_text",
            "text": f"🗓️ On-Call Schedule (Next 7 Days - {timezone_abbr})",
            "emoji": True
        }
    })

    oncall_table_chunks = _format_oncall_table_for_slack(processed_oncalls, 7, now_localized_for_tzname)
    for chunk in oncall_table_chunks:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": chunk
            }
        })
    return blocks, fallback_text

async def get_oncall_1month_slack_blocks(user_id: str) -> tuple[list, str]:
    blocks = []
    fallback_text = "Couldn't fetch 1-month on-call schedule."

    if not _PD_API_KEY or not _PD_USER_EMAIL or not _PAGERDUTY_API_HEADERS:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"🚨 Sorry <@{user_id}>, I can't fetch on-call information. PagerDuty API key or email is not configured. Please contact an administrator."
            }
        })
        return blocks, "PagerDuty API not configured."

    if _LOCAL_TIMEZONE is None:
        logger.error("BOT_TIMEZONE is not initialized in oncall_service.")
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": "Error: Bot timezone not initialized. Please check your bot's configuration."
            }
        })
        return blocks, "Bot timezone not initialized."

    # Await the fetch function
    raw_oncall_data = await fetch_oncall_schedule_from_pagerduty(TARGET_USER_IDS, days_in_future=30)

    if raw_oncall_data is None:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"❌ Apologies <@{user_id}>, I encountered an error fetching data from PagerDuty. Please try again later or check logs."
            }
        })
        return blocks, fallback_text
    elif not raw_oncall_data:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"🗓️ No on-call shifts found for the configured users in the next 30 days."
            }
        })
        return blocks, "No on-call shifts found for next 30 days."

    processed_oncalls = process_oncalls_for_display(raw_oncall_data)
    now_localized_for_tzname = datetime.now(_LOCAL_TIMEZONE)
    timezone_abbr = now_localized_for_tzname.tzname() or 'Unknown Timezone'

    fallback_text = f"Upcoming 30-Day On-Call Schedule ({timezone_abbr}):"
    blocks.append({
        "type": "header",
        "text": {
            "type": "plain_text",
            "text": f"🗓️ On-Call Schedule (Next 30 Days - {timezone_abbr})",
            "emoji": True
        }
    })

    oncall_table_chunks = _format_oncall_table_for_slack(processed_oncalls, 30, now_localized_for_tzname)
    for chunk in oncall_table_chunks:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": chunk
            }
        })
    return blocks, fallback_text


# NEW FUNCTION: Handles arbitrary number of days
async def get_oncall_for_days_slack_blocks(user_id: str, num_days: int) -> tuple[list, str]:
    blocks = []
    fallback_text = f"Couldn't fetch {num_days}-day on-call schedule."

    if not _PD_API_KEY or not _PD_USER_EMAIL or not _PAGERDUTY_API_HEADERS:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"🚨 Sorry <@{user_id}>, I can't fetch on-call information. PagerDuty API key or email is not configured. Please contact an administrator."
            }
        })
        return blocks, "PagerDuty API not configured."

    if _LOCAL_TIMEZONE is None:
        logger.error("BOT_TIMEZONE is not initialized in oncall_service.")
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": "Error: Bot timezone not initialized. Please check your bot's configuration."
            }
        })
        return blocks, "Bot timezone not initialized."
    
    if num_days <= 0:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "Please provide a positive number of days for the on-call schedule."}})
        fallback_text = "Invalid number of days."
        return blocks, fallback_text
    
    MAX_ALLOWED_DAYS = 90 # Prevent excessively large requests
    if num_days > MAX_ALLOWED_DAYS:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"I can only fetch schedules for up to {MAX_ALLOWED_DAYS} days at a time. Please specify a smaller range."}})
        fallback_text = f"Too many days requested. Max {MAX_ALLOWED_DAYS}."
        return blocks, fallback_text


    # Await the fetch function with the dynamic num_days
    raw_oncall_data = await fetch_oncall_schedule_from_pagerduty(TARGET_USER_IDS, days_in_future=num_days)

    if raw_oncall_data is None:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"❌ Apologies <@{user_id}>, I encountered an error fetching data from PagerDuty. Please try again later or check logs."
            }
        })
        return blocks, fallback_text
    elif not raw_oncall_data:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"🗓️ No on-call shifts found for the configured users in the next {num_days} day(s)."
            }
        })
        return blocks, f"No on-call shifts found for next {num_days} day(s)."

    processed_oncalls = process_oncalls_for_display(raw_oncall_data)
    now_localized_for_tzname = datetime.now(_LOCAL_TIMEZONE)
    timezone_abbr = now_localized_for_tzname.tzname() or 'Unknown Timezone'

    fallback_text = f"Upcoming {num_days}-Day On-Call Schedule ({timezone_abbr}):"
    blocks.append({
        "type": "header",
        "text": {
            "type": "plain_text",
            "text": f"🗓️ On-Call Schedule (Next {num_days} Day(s) - {timezone_abbr})",
            "emoji": True
        }
    })

    oncall_table_chunks = _format_oncall_table_for_slack(processed_oncalls, num_days, now_localized_for_tzname)
    for chunk in oncall_table_chunks:
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": chunk
            }
        })
    return blocks, fallback_text
