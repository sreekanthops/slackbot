# services/oncall.py

import os
import logging
from datetime import datetime, timedelta
import pytz
from typing import List, Dict, Any, Optional
from collections import defaultdict
import httpx
import asyncio
import json

logger = logging.getLogger(__name__)

# --- Configuration for PagerDuty API ---
_PD_API_KEY: Optional[str] = None
_PD_USER_EMAIL: Optional[str] = None
_PAGERDUTY_API_HEADERS: Optional[Dict[str, str]] = None
_LOCAL_TIMEZONE: Optional[pytz.tzinfo] = None

# --- Global Slack client instance ---
slack_client_for_oncall_service: Optional[Any] = None

# --- PagerDuty User IDs to Query (Customize this list for general on-call display) ---
TARGET_USER_IDS = [
    'PHIJZ8M', 'PKE13WP', 'PH4D3GM', 'P9TH8KT', 'PYJRQN2',
    'PBTJ9SG', 'PHBX7BZ'
    # Add or remove PagerDuty User IDs as needed
]

# --- IMPORTANT: HARDCODED PAGERDUTY USER DETAILS ---
# These are the actual names and emails you provided earlier, used for the dropdown.
HARDCODED_PD_USER_DETAILS = {
    'PHIJZ8M': {'name': 'Gokilavani Dhanaraj', 'email': 'gokilavani.dhanaraj@ibm.com'},
    'P9TH8KT': {'name': 'Sreekanth Chityala', 'email': 'sreekanth.chityala@ibm.com'},
    'PKE13WP': {'name': 'Nikhilesh Kumar', 'email': 'nikhilesh.kumar12@ibm.com'},
    'PH4D3GM': {'name': 'Pratik Chawda', 'email': 'prchawda@ibm.com'}, # Corrected ID from PH4D2GM based on TARGET_USER_IDS
    'PYJRQN2': {'name': 'Sumit Chakrabarti', 'email': 'sumchak1@in.ibm.com'},
    'PBTJ9SG': {'name': 'Christopher Duesman', 'email': 'Chris.Duesman@ibm.com'},
    'PHBX7BZ': {'name': 'Silpa Akkina', 'email': 'Silpa.Akkina1@ibm.com'},
}

# --- Slack Channel for On-Call Schedule Updates ---
# IMPORTANT: This is the hardcoded channel ID where update messages will be sent.
ONCALL_UPDATE_CHANNEL_ID = 'C091H9T3Y00'

PAGERDUTY_BASE_URL = "https://api.pagerduty.com"
MAX_GAP_FOR_CONSOLIDATION = timedelta(hours=1)
# Define a custom timeout for PagerDuty API calls
PAGERDUTY_API_TIMEOUT = 15.0

# Global cache for PagerDuty schedules and users to avoid repeated API calls
_CACHED_PD_SCHEDULES: List[Dict[str, Any]] = []
_LAST_SCHEDULE_FETCH_TIME: Optional[datetime] = None
_CACHED_PD_USERS: List[Dict[str, Any]] = [] # This cache is largely unused for the dropdown now.
_LAST_USER_FETCH_TIME: Optional[datetime] = None

# --- Initialization Functions ---
def initialize_oncall_service(bot_timezone_str: str) -> bool:
    """
    Initializes the on-call service's configuration using environment variables.
    This function MUST be called from main.py AFTER load_dotenv() has run.
    """
    global _PD_API_KEY, _PD_USER_EMAIL, _PAGERDUTY_API_HEADERS, _LOCAL_TIMEZONE
    _PD_API_KEY = os.getenv("PAGERDUTY_API_KEY")
    _PD_USER_EMAIL = os.getenv("PAGERDUTY_USER_EMAIL")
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

def set_slack_client_for_oncall_service(client: Any):
    """
    Sets the Slack client instance for the on-call service.
    This allows the on-call service to make Slack API calls (e.g., user lookups).
    This MUST be called from main.py after the Slack Bolt App is initialized.
    """
    global slack_client_for_oncall_service
    slack_client_for_oncall_service = client
    logger.info("Slack client for on-call service has been set.")

# --- Slack Message Sending Function ---
async def send_schedule_update_message(channel: str, message: str):
    """
    Sends a Slack message to the specified channel.
    """
    if slack_client_for_oncall_service is None:
        logger.error("Slack client not set in oncall_service. Cannot send schedule update message.")
        return
    try:
        response = await slack_client_for_oncall_service.chat_postMessage(
            channel=channel,
            text=message
        )
        if response["ok"]:
            logger.info(f"Successfully sent schedule update message to channel {channel}")
        else:
            logger.error(f"Failed to send schedule update message to channel {channel}: {response.get('error')}")
    except Exception as e:
        logger.error(f"Error sending schedule update message to channel {channel}: {e}", exc_info=True)

# --- PagerDuty API Interaction Functions (retained for other functionalities, not for dropdown) ---
async def _fetch_and_cache_pagerduty_schedules() -> List[Dict[str, Any]]:
    """
    Fetches all PagerDuty schedules and caches them for a short period.
    """
    global _CACHED_PD_SCHEDULES, _LAST_SCHEDULE_FETCH_TIME
    if _CACHED_PD_SCHEDULES and _LAST_SCHEDULE_FETCH_TIME and \
       (datetime.now() - _LAST_SCHEDULE_FETCH_TIME) < timedelta(hours=1):
        return _CACHED_PD_SCHEDULES
    logger.info("Fetching all PagerDuty schedules.")
    if not _PAGERDUTY_API_HEADERS:
        logger.error("PagerDuty API headers not configured. Cannot fetch schedules.")
        return []
    schedules_data: List[Dict[str, Any]] = []
    offset = 0
    more_pages_exist = True
    try:
        async with httpx.AsyncClient(headers=_PAGERDUTY_API_HEADERS, timeout=PAGERDUTY_API_TIMEOUT) as client:
            while more_pages_exist:
                params = {"limit": 100, "offset": offset}
                response = await client.get(f"{PAGERDUTY_BASE_URL}/schedules", params=params)
                response.raise_for_status()
                json_data = response.json()
                schedules_data.extend(json_data.get('schedules', []))
                more_pages_exist = json_data.get('more', False)
                offset += json_data.get('limit', 100)
        _CACHED_PD_SCHEDULES = schedules_data
        _LAST_SCHEDULE_FETCH_TIME = datetime.now()
        logger.info(f"Successfully fetched {len(schedules_data)} PagerDuty schedules.")
        return schedules_data
    except httpx.RequestError as e:
        logger.error(f"Network or PagerDuty API error during schedule fetch: {e}", exc_info=True)
        return []
    except httpx.HTTPStatusError as e:
        logger.error(f"PagerDuty API responded with error status {e.response.status_code}: {e.response.text}", exc_info=True)
        return []
    except Exception as e:
        logger.error(f"An unexpected error occurred during schedule fetch: {e}", exc_info=True)
        return []

async def _fetch_and_cache_pagerduty_users(query: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Fetches PagerDuty users and caches them. Can filter by query.
    (This function is retained for other parts of the bot that might use it,
    but it's no longer directly used for the dropdown population in open_add_schedule_modal).
    """
    global _CACHED_PD_USERS, _LAST_USER_FETCH_TIME
    if _CACHED_PD_USERS and _LAST_USER_FETCH_TIME and \
       (datetime.now() - _LAST_USER_FETCH_TIME) < timedelta(hours=1) and not query:
        return _CACHED_PD_USERS
    logger.info(f"Fetching all PagerDuty users (query: {query if query else 'None'}).")
    if not _PAGERDUTY_API_HEADERS:
        logger.error("PagerDuty API headers not configured. Cannot fetch users.")
        return []
    users_data: List[Dict[str, Any]] = []
    offset = 0
    more_pages_exist = True
    try:
        async with httpx.AsyncClient(headers=_PAGERDUTY_API_HEADERS, timeout=PAGERDUTY_API_TIMEOUT) as client:
            while more_pages_exist:
                params = {"limit": 100, "offset": offset}
                if query:
                    params["query"] = query
                response = await client.get(f"{PAGERDUTY_BASE_URL}/users", params=params)
                response.raise_for_status()
                json_data = response.json()
                users_data.extend(json_data.get('users', []))
                more_pages_exist = json_data.get('more', False)
                offset += json_data.get('limit', 100)
        if not query:
            _CACHED_PD_USERS = users_data
            _LAST_USER_FETCH_TIME = datetime.now()
        logger.info(f"Successfully fetched {len(users_data)} PagerDuty users.")
        return users_data
    except httpx.RequestError as e:
        logger.error(f"Network or PagerDuty API error during user fetch: {e}", exc_info=True)
        return []
    except httpx.HTTPStatusError as e:
        logger.error(f"PagerDuty API responded with error status {e.response.status_code}: {e.response.text}", exc_info=True)
        return []
    except Exception as e:
        logger.error(f"An unexpected error occurred during user fetch: {e}", exc_info=True)
        return []

async def fetch_oncall_schedule_from_pagerduty(user_ids: List[str], days_in_future: int = 7) -> Optional[List[Dict[str, Any]]]:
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
    all_oncalls: List[Dict[str, Any]] = []
    offset = 0
    more_pages_exist = True
    try:
        user_id_preview = ', '.join(user_ids[:3]) + ('...' if len(user_ids) > 3 else '')
        logger.debug(f"Attempting to fetch on-call schedule for users [{user_id_preview}] from PagerDuty API "
                     f"({now_utc.strftime('%Y-%m-%d %H:%M UTC')} to {until_utc.strftime('%Y-%m-%d %H:%M UTC')})...")
        async with httpx.AsyncClient(headers=_PAGERDUTY_API_HEADERS, timeout=PAGERDUTY_API_TIMEOUT) as client:
            while more_pages_exist:
                params = {
                    "user_ids[]": user_ids,
                    "since": now_utc.isoformat(),
                    "until": until_utc.isoformat(),
                    "include[]": ["schedules", "users"],
                    "limit": 100,
                    "offset": offset
                }
                response = await client.get(
                    f"{PAGERDUTY_BASE_URL}/oncalls",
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
    except httpx.RequestError as e:
        logger.error(f"Network or PagerDuty API error during fetch: {e}", exc_info=True)
        return None
    except httpx.HTTPStatusError as e:
        logger.error(f"PagerDuty API responded with error status {e.response.status_code}: {e.response.text}", exc_info=True)
        return None
    except Exception as e:
        logger.error(f"An unexpected error occurred during schedule fetch: {e}", exc_info=True)
        return None

# --- Data Processing and Consolidation Functions ---
def _consolidate_shifts(shifts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Consolidates a list of shifts (e.g., primary or backup) for a single user
    into longer, contiguous blocks if they are on the same schedule and within a MAX_GAP.
    """
    if not shifts:
        return []
    shifts.sort(key=lambda x: x['start'])
    consolidated: List[Dict[str, Any]] = []
    current_shift = dict(shifts[0])
    for i in range(1, len(shifts)):
        next_shift = dict(shifts[i])
        same_schedule = (current_shift.get('schedule_id') == next_shift.get('schedule_id'))
        gap = next_shift['start'] - current_shift['end']
        if same_schedule and gap < MAX_GAP_FOR_CONSOLIDATION:
            current_shift['end'] = max(current_shift['end'], next_shift['end'])
        else:
            consolidated.append(current_shift)
            current_shift = next_shift
    consolidated.append(current_shift)
    return consolidated

def process_oncalls_for_display(raw_oncalls: List[Dict[str, Any]]) -> Dict[str, Any]:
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
async def get_current_oncall_person_for_huddle() -> tuple[Optional[str], Optional[str]]:
    if not _PD_API_KEY or not _PD_USER_EMAIL:
        logger.error("PagerDuty API Key or email not configured. Cannot determine on-call for huddle.")
        return None, None
    if not TARGET_USER_IDS:
        logger.warning("TARGET_USER_IDS list is empty. Cannot determine on-call for huddle.")
        return None, None
    if slack_client_for_oncall_service is None:
        logger.error("Slack client not set in oncall_service. Cannot map PagerDuty user to Slack ID. Call set_slack_client_for_oncall_service().")
        return None, None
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
def _get_todays_specific_shifts(processed_oncalls: Dict[str, Any], target_date: datetime.date, level: str = "primary_shifts") -> Dict[str, List[tuple]]:
    """
    Extracts morning and evening/night shift segments for the given target_date
    from the already processed and consolidated on-call data.
    Ensures that each person appears only once per shift segment (morning, evening/night).
    """
    daily_segments: Dict[str, List[tuple]] = {
        "morning_shift": [],  # 6 AM to 6 PM
        "evening_night_shift": [], # 6 PM to 6 AM (next day)
    }
    if _LOCAL_TIMEZONE is None:
        logger.error("BOT_TIMEZONE is not initialized in oncall_service. Cannot process shifts for specific times.")
        return daily_segments
    morning_start_naive = datetime(target_date.year, target_date.month, target_date.day, 6, 0, 0)
    morning_end_naive = datetime(target_date.year, target_date.month, target_date.day, 18, 0, 0)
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

            if (shift_start_dt_local < morning_segment_end and shift_end_dt_local > morning_segment_start):
                actual_segment_start = max(shift_start_dt_local, morning_segment_start)
                actual_segment_end = min(shift_end_dt_local, morning_segment_end)
                if actual_segment_start < actual_segment_end and person_name not in added_to_morning:
                    daily_segments["morning_shift"].append(
                        (person_name, actual_segment_start.strftime("%I:%M %p"), actual_segment_end.strftime("%I:%M %p"))
                    )
                    added_to_morning.add(person_name)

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
async def get_oncall_today_slack_blocks(user_id: str) -> tuple[List[Dict[str, Any]], str]:
    blocks: List[Dict[str, Any]] = []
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

    async def get_person_display(person_name: str, all_processed_data: Dict[str, Any]) -> str:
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

    morning_text_lines: List[str] = []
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

    evening_night_text_lines: List[str] = []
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

def _find_active_backup(time_point: datetime, all_processed_oncalls: Dict[str, Any]) -> str:
    """
    Finds the name of a backup person active at a given time_point.
    Returns the name of the first found backup, or "N/A" if none.
    """
    for user_id, data in all_processed_oncalls.items():
        for shift in data['backup_shifts']:
            if time_point.tzinfo is None: # Defensive check for timezone awareness
                logger.warning(f"time_point {time_point} is naive in _find_active_backup. Assuming UTC.")
                time_point = time_point.replace(tzinfo=pytz.utc)
            if shift['start'] <= time_point < shift['end']:
                return data['name']
    return "N/A"

def _format_oncall_table_for_slack(processed_oncalls: Dict[str, Any], days_to_show: int, current_local_dt: datetime, max_chunk_size: int = 2800) -> List[str]:
    """
    Formats the on-call schedule for a given number of days into a list of table-like Markdown strings,
    chunking them to respect Slack's 3000-character limit per block.
    """
    if not processed_oncalls:
        return ["No on-call data available."]
    if _LOCAL_TIMEZONE is None:
        logger.error("BOT_TIMEZONE is not initialized in oncall_service. Cannot format on-call table.")
        return ["Error: Bot timezone not initialized for table formatting."]

    all_table_lines: List[str] = []
    header = f"{'Date':<12} | {'Time (Local)':<20} | {'Primary Person':<20} | {'Backup':<20}"
    separator = "-" * (12 + 3 + 20 + 3 + 20 + 3 + 20)
    current_chunk_lines = ["```", header, separator]
    current_chunk_length = len("```") + len(header) + len(separator) + 2 # +2 for newlines

    all_shifts_by_time = defaultdict(list)
    for user_id, data in processed_oncalls.items():
        for shift in data['primary_shifts']:
            all_shifts_by_time['primary'].append({
                'name': data['name'],
                'start': shift['start'],
                'end': shift['end'],
            })
        for shift in data['backup_shifts']:
            all_shifts_by_time['backup'].append({
                'name': data['name'],
                'start': shift['start'],
                'end': shift['end'],
            })

    all_shifts_by_time['primary'].sort(key=lambda x: x['start'])
    all_shifts_by_time['backup'].sort(key=lambda x: x['start'])

    for i in range(days_to_show):
        target_date = (current_local_dt + timedelta(days=i)).date()
        date_str = target_date.strftime('%a, %b %d')

        day_start_local = _LOCAL_TIMEZONE.localize(datetime(target_date.year, target_date.month, target_date.day, 0, 0, 0))
        day_end_local = _LOCAL_TIMEZONE.localize(datetime(target_date.year, target_date.month, target_date.day, 23, 59, 59, 999999)) # End of day

        daily_primary_shifts: List[Dict[str, Any]] = []
        for shift in all_shifts_by_time['primary']:
            shift_start_local = shift['start'].astimezone(_LOCAL_TIMEZONE)
            shift_end_local = shift['end'].astimezone(_LOCAL_TIMEZONE)

            # Check for overlap with the current day
            if (shift_start_local < day_end_local and shift_end_local > day_start_local):
                display_start_local = max(shift_start_local, day_start_local)
                display_end_local = min(shift_end_local, day_end_local)
                
                if display_start_local < display_end_local: # Ensure the segment has duration
                    daily_primary_shifts.append({
                        'person': shift['name'],
                        'start_time': display_start_local,
                        'end_time': display_end_local,
                    })
        
        daily_primary_shifts.sort(key=lambda x: x['start_time'])

        if daily_primary_shifts:
            # Consolidate display shifts for printing (can be multiple within a day if different people or large gaps)
            consolidated_display_shifts: List[Dict[str, Any]] = []
            if daily_primary_shifts:
                current_display_shift = {**daily_primary_shifts[0]}
                for j in range(1, len(daily_primary_shifts)):
                    next_display_shift = daily_primary_shifts[j]
                    # Consolidate if same person and contiguous/small gap
                    if (current_display_shift['person'] == next_display_shift['person'] and
                        next_display_shift['start_time'] - current_display_shift['end_time'] < timedelta(minutes=1)): # < 1 min gap is contiguous
                        current_display_shift['end_time'] = max(current_display_shift['end_time'], next_display_shift['end_time'])
                    else:
                        consolidated_display_shifts.append(current_display_shift)
                        current_display_shift = {**next_display_shift}
                consolidated_display_shifts.append(current_display_shift) # Add the last one
            
            for shift in consolidated_display_shifts:
                mid_shift_time = shift['start_time'] + (shift['end_time'] - shift['start_time']) / 2
                backup_person = _find_active_backup(mid_shift_time.astimezone(pytz.utc), processed_oncalls) # Find backup at mid-point
                
                line = (
                    f"{date_str:<12} | "
                    f"{shift['start_time'].strftime('%I:%M %p')} - {shift['end_time'].strftime('%I:%M %p'):<8} | "
                    f"{shift['person']:<20} | "
                    f"{backup_person:<20}"
                )
                
                if current_chunk_length + len(line) + 1 + len("```") > max_chunk_size: # +1 for newline, +len("```") for closing/opening
                    current_chunk_lines.append("```")
                    all_table_lines.append("\n".join(current_chunk_lines))
                    current_chunk_lines = ["```", header, separator]
                    current_chunk_length = len("```") + len(header) + len(separator) + 2
                
                current_chunk_lines.append(line)
                current_chunk_length += len(line) + 1 # +1 for newline

        else: # No primary shifts for this day
            line = f"{date_str:<12} | {'No Primary On-Call':<20} | {'':<20} | {'':<20}" # Placeholder
            if current_chunk_length + len(line) + 1 + len("```") > max_chunk_size:
                current_chunk_lines.append("```")
                all_table_lines.append("\n".join(current_chunk_lines))
                current_chunk_lines = ["```", header, separator]
                current_chunk_length = len("```") + len(header) + len(separator) + 2
            current_chunk_lines.append(line)
            current_chunk_length += len(line) + 1

    if len(current_chunk_lines) > 2: # Check if there's content beyond just ``` and header/separator
        current_chunk_lines.append("```")
        all_table_lines.append("\n".join(current_chunk_lines))

    return all_table_lines

async def get_oncall_1week_slack_blocks(user_id: str) -> tuple[List[Dict[str, Any]], str]:
    return await get_oncall_for_days_slack_blocks(user_id, 7)

async def get_oncall_1month_slack_blocks(user_id: str) -> tuple[List[Dict[str, Any]], str]:
    return await get_oncall_for_days_slack_blocks(user_id, 30)

async def get_oncall_for_days_slack_blocks(user_id: str, num_days: int) -> tuple[List[Dict[str, Any]], str]:
    blocks: List[Dict[str, Any]] = []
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

    MAX_ALLOWED_DAYS = 90
    if num_days > MAX_ALLOWED_DAYS:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": f"I can only fetch schedules for up to {MAX_ALLOWED_DAYS} days at a time. Please specify a smaller range."}})
        fallback_text = f"Too many days requested. Max {MAX_ALLOWED_DAYS}."
        return blocks, fallback_text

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

# --- NEW PagerDuty Schedule Management Functions ---
async def create_pagerduty_override(schedule_id: str, user_id_pd: str, start_dt_utc: datetime, end_dt_utc: datetime) -> Dict[str, Any]:
    """
    Makes an API call to PagerDuty to create a new schedule override.
    Returns the JSON response from PagerDuty.
    """
    if not _PAGERDUTY_API_HEADERS:
        raise ValueError("PagerDuty API headers not configured.")

    payload = {
        "override": {
            "start": start_dt_utc.isoformat().replace('+00:00', 'Z'),
            "end": end_dt_utc.isoformat().replace('+00:00', 'Z'),
            "user": {"id": user_id_pd, "type": "user"}
        }
    }

    logger.info(f"Creating PagerDuty override for user {user_id_pd} on schedule {schedule_id} from {start_dt_utc} to {end_dt_utc}")
    try:
        async with httpx.AsyncClient(headers=_PAGERDUTY_API_HEADERS, timeout=PAGERDUTY_API_TIMEOUT) as client:
            response = await client.post(
                f"{PAGERDUTY_BASE_URL}/schedules/{schedule_id}/overrides",
                json=payload
            )
            response.raise_for_status() # Raise an exception for 4xx or 5xx responses
            return response.json()
    except httpx.RequestError as e:
        logger.error(f"Network or PagerDuty API error during override creation: {e}", exc_info=True)
        raise ValueError(f"Network or API error: {e}")
    except httpx.HTTPStatusError as e:
        logger.error(f"PagerDuty API responded with error status {e.response.status_code}: {e.response.text}", exc_info=True)
        raise ValueError(f"PagerDuty API error ({e.response.status_code}): {e.response.text}")
    except Exception as e:
        logger.error(f"An unexpected error occurred during override creation: {e}", exc_info=True)
        raise ValueError(f"An unexpected error occurred: {e}")

# --- New Slack Modal Open Function ---
async def open_add_schedule_modal(client: Any, trigger_id: str, channel_id: str, user_id: str):
    """
    Opens the modal for adding a new on-call schedule override.
    It first opens a loading modal, then updates it with the full form.
    Includes error handling for initial modal opening.
    """
    # Store channel_id and user_id in private_metadata to be used by the submission handler
    private_metadata = json.dumps({"channel_id": channel_id, "user_id": user_id})

    # 1. Open an empty/loading modal IMMEDIATELY to consume trigger_id
    initial_modal_view = {
        "type": "modal",
        "callback_id": "submit_pagerduty_schedule_modal",
        "title": {"type": "plain_text", "text": "Loading On-Call Form..."},
        "private_metadata": private_metadata, # Pass metadata with initial modal
        "blocks": [
            {"type": "section", "text": {"type": "mrkdwn", "text": "Please wait while I fetch data from PagerDuty..."}}
        ]
    }
    try:
        response = await client.views_open(trigger_id=trigger_id, view=initial_modal_view)
        if not response["ok"]:
            logger.error(f"Failed to open initial modal for user {user_id} in channel {channel_id}: {response.get('error', 'Unknown error')}")
            # Send ephemeral message if initial modal fails (trigger_id likely expired)
            await client.chat_postEphemeral(
                channel=channel_id, # Use channel_id from input
                user=user_id,      # Use user_id from input
                text="❌ Sorry, I couldn't open the form. The request might have timed out. Please try again immediately."
            )
            return

        view_id = response["view"]["id"] # Get the view_id of the opened modal

        # --- Generate user options from HARDCODED_PD_USER_DETAILS ---
        dynamic_user_options = []
        for user_id_val, user_detail in HARDCODED_PD_USER_DETAILS.items():
            option_text = f"{user_detail['name']} ({user_detail['email']})"
            dynamic_user_options.append({
                "text": {"type": "plain_text", "text": option_text},
                "value": user_id_val
            })
        dynamic_user_options.sort(key=lambda x: x['text']['text'])

        # Define your hardcoded schedule options here (remains unchanged for now)
        hardcoded_schedule_options = [
            {
                "text": {"type": "plain_text", "text": "SRE On-Call Schedule"},
                "value": "PQOVX5L"
            },
            {
                "text": {"type": "plain_text", "text": "SRE Back Up On-Call Schedule"},
                "value": "PH21OXA"
            },
        ]

        # 2. Construct the full modal content
        full_modal_blocks = [
            {"type": "section", "text": {"type": "mrkdwn", "text": "Fill in the details for the new on-call entry (as an override)."}, "block_id": "intro_section"},
            {"type": "divider", "block_id": "divider_1"},
            {
                "type": "input",
                "block_id": "pd_schedule_block",
                "label": {"type": "plain_text", "text": "Select PagerDuty Schedule"},
                "element": {
                    "type": "static_select",
                    "action_id": "schedule_select_action",
                    "placeholder": {"type": "plain_text", "text": "Choose a schedule"},
                    "options": hardcoded_schedule_options
                }
            },
            {
                "type": "input",
                "block_id": "pd_user_block",
                "label": {"type": "plain_text", "text": "Select User"},
                "element": {
                    "type": "static_select",
                    "action_id": "user_select_action",
                    "placeholder": {"type": "plain_text", "text": "Select a user"},
                    "options": dynamic_user_options
                }
            },
            {
                "type": "input",
                "block_id": "start_date_block",
                "label": {"type": "plain_text", "text": "Start Date"},
                "element": {"type": "datepicker", "action_id": "start_date_action", "initial_date": datetime.now().strftime('%Y-%m-%d')}
            },
            {
                "type": "input",
                "block_id": "start_time_block",
                "label": {"type": "plain_text", "text": "Start Time (HH:MM)"},
                "element": {"type": "plain_text_input", "action_id": "start_time_action", "placeholder": {"type": "plain_text", "text": "e.g., 09:00"}}
            },
            {
                "type": "input",
                "block_id": "end_date_block",
                "label": {"type": "plain_text", "text": "End Date"},
                "element": {"type": "datepicker", "action_id": "end_date_action", "initial_date": (datetime.now() + timedelta(days=1)).strftime('%Y-%m-%d')}
            },
            {
                "type": "input",
                "block_id": "end_time_block",
                "label": {"type": "plain_text", "text": "End Time (HH:MM)"},
                "element": {"type": "plain_text_input", "action_id": "end_time_action", "placeholder": {"type": "plain_text", "text": "e.g., 17:00"}}
            }
        ]

        # 4. Update the opened modal with the full content
        await client.views_update(
            view_id=view_id,
            view={
                "type": "modal",
                "callback_id": "submit_pagerduty_schedule_modal",
                "title": {"type": "plain_text", "text": "Add On-Call Schedule"},
                "private_metadata": private_metadata, # Pass metadata with updated modal as well
                "blocks": full_modal_blocks,
                "submit": {"type": "plain_text", "text": "Add Entry"}
            }
        )
        logger.info(f"Updated Add On-Call Schedule modal for {user_id}")

    except Exception as e:
        logger.error(f"Error in open_add_schedule_modal during initial open or update for user {user_id} in channel {channel_id}: {e}", exc_info=True)
        # Fallback ephemeral message in case update also fails or original open had issues
        await client.chat_postEphemeral(
            channel=channel_id,
            user=user_id,
            text=f"❌ Sorry, I encountered an error setting up the on-call form. Error: {e}. Please try again."
        )

# --- New Slack Modal Submission Handler ---
async def handle_schedule_submission(client: Any, user_id: str, view: Dict[str, Any]):
    logger.debug(f"Received view payload for schedule submission from user {user_id}:\n{json.dumps(view, indent=2)}")

    # Retrieve private_metadata to get original channel_id
    private_metadata = json.loads(view.get("private_metadata", "{}"))
    original_channel_id = private_metadata.get("channel_id", user_id) # Default to user_id if not found

    try:
        state_values = view.get('state', {}).get('values', {})
        schedule_id = state_values.get('pd_schedule_block', {}).get('schedule_select_action', {}).get('selected_option', {}).get('value')
        user_id_pd = state_values.get('pd_user_block', {}).get('user_select_action', {}).get('selected_option', {}).get('value')
        start_date_str = state_values.get('start_date_block', {}).get('start_date_action', {}).get('selected_date')
        start_time_str = state_values.get('start_time_block', {}).get('start_time_action', {}).get('value')
        end_date_str = state_values.get('end_date_block', {}).get('end_date_action', {}).get('selected_date')
        end_time_str = state_values.get('end_time_block', {}).get('end_time_action', {}).get('value')

        if not all([schedule_id, user_id_pd, start_date_str, start_time_str, end_date_str, end_time_str]):
            logger.error(f"Missing one or more required fields in schedule submission for user {user_id}. "
                         f"Schedule ID: {schedule_id}, User ID PD: {user_id_pd}, "
                         f"Start Date: {start_date_str}, Start Time: {start_time_str}, "
                         f"End Date: {end_date_str}, End Time: {end_time_str}")
            await client.chat_postEphemeral(channel=user_id, user=user_id, text="❌ Please fill in all required fields (schedule, user, start/end dates/times).")
            return

        time_format = "%H:%M"
        try:
            datetime.strptime(start_time_str, time_format)
            datetime.strptime(end_time_str, time_format)
        except ValueError:
            await client.chat_postEphemeral(channel=user_id, user=user_id, text="❌ Invalid time format. Please use HH:MM (e.g., 09:00).")
            return

        start_dt_local_naive = datetime.strptime(f"{start_date_str} {start_time_str}", "%Y-%m-%d %H:%M")
        end_dt_local_naive = datetime.strptime(f"{end_date_str} {end_time_str}", "%Y-%m-%d %H:%M")

        if _LOCAL_TIMEZONE is None:
            await client.chat_postEphemeral(channel=user_id, user=user_id, text="❌ Bot timezone not initialized for date/time conversion.")
            return

        start_dt_utc = _LOCAL_TIMEZONE.localize(start_dt_local_naive).astimezone(pytz.utc)
        end_dt_utc = _LOCAL_TIMEZONE.localize(end_dt_local_naive).astimezone(pytz.utc)

        if end_dt_utc <= start_dt_utc:
            await client.chat_postEphemeral(channel=user_id, user=user_id, text="❌ End time must be after start time.")
            return

        if schedule_id == "no_schedules":
            await client.chat_postEphemeral(channel=user_id, user=user_id, text="❌ No PagerDuty schedules available. Please ensure your PagerDuty API is configured and has schedules.")
            return

        await create_pagerduty_override(schedule_id, user_id_pd, start_dt_utc, end_dt_utc)

        selected_schedule_text = state_values.get('pd_schedule_block', {}).get('schedule_select_action', {}).get('selected_option', {}).get('text', {}).get('text', 'Unknown Schedule')
        # Retrieve selected user's name/email from HARDCODED_PD_USER_DETAILS for confirmation message
        selected_user_display_name = "Unknown User"
        user_details_for_confirm = HARDCODED_PD_USER_DETAILS.get(user_id_pd)
        if user_details_for_confirm:
            selected_user_display_name = f"{user_details_for_confirm['name']} ({user_details_for_confirm['email']})"

        # --- Message to the user who submitted the form (ephemeral) ---
        confirmation_message = (
            f"✅ Successfully created on-call override:\n"
            f"• *User:* {selected_user_display_name}\n"
            f"• *Schedule:* {selected_schedule_text}\n"
            f"• *Period (Local Time):* {start_dt_local_naive.strftime('%Y-%m-%d %H:%M')} {_LOCAL_TIMEZONE.tzname(start_dt_local_naive)} to {end_dt_local_naive.strftime('%Y-%m-%d %H:%M')} {_LOCAL_TIMEZONE.tzname(end_dt_local_naive)}"
        )
        await client.chat_postEphemeral(channel=user_id, user=user_id, text=confirmation_message)

        # --- Message to the designated channel (public) ---
        update_message_for_channel = (
            f"🗓️ *New PagerDuty On-Call Override Created!* 🗓️\n"
            f"• *User:* {selected_user_display_name}\n"
            f"• *Schedule:* {selected_schedule_text}\n"
            f"• *Period (UTC):* {start_dt_utc.strftime('%Y-%m-%d %H:%M UTC')} to {end_dt_utc.strftime('%Y-%m-%d %H:%M UTC')}"
        )
        await send_schedule_update_message(original_channel_id, update_message_for_channel) # Use original_channel_id

    except Exception as e:
        logger.error(f"An error occurred during schedule submission for user {user_id}: {e}", exc_info=True)
        await client.chat_postEphemeral(channel=user_id, user=user_id, text=f"❌ Failed to add on-call entry. An unexpected error occurred: {e}. Please check bot logs for more details.")

# --- Slack Options Load Handler (for external_select menus) ---
# These functions are no longer directly used by open_add_schedule_modal for the user dropdown
# but are kept in case they are used elsewhere or if you switch back to external_select.
async def search_pagerduty_users_for_slack_options(query: str) -> List[Dict[str, Any]]:
    """
    Searches PagerDuty users based on query and formats them for Slack external_select options.
    """
    logger.info(f"Searching PagerDuty users for query: '{query}'")
    if not _PAGERDUTY_API_HEADERS:
        logger.error("PagerDuty API headers not configured. Cannot search users.")
        return []
    pd_users = await _fetch_and_cache_pagerduty_users(query=query) # This will still make API calls
    options: List[Dict[str, Any]] = []
    for user in pd_users:
        option_text = f"{user.get('name', 'N/A')} ({user.get('email', 'N/A')})"
        option_value = user.get('id', 'no_id')
        if not option_value or option_value == 'no_id':
            logger.warning(f"Skipping user option due to invalid/missing PagerDuty ID for user: {user.get('name', 'N/A')}")
            continue
        options.append({
            "text": {"type": "plain_text", "text": option_text},
            "value": option_value
        })
    if len(options) > 100: # Slack API limit for options
        options = options[:100]
    logger.debug(f"Found {len(options)} options for query '{query}'")
    logger.debug(f"Options sent to Slack for query '{query}': {json.dumps(options, indent=2)}")
    return options

async def search_pagerduty_schedules_for_slack_options(query: str) -> List[Dict[str, Any]]:
    """
    Searches PagerDuty schedules based on query and formats them for Slack external_select options.
    """
    logger.info(f"Searching PagerDuty schedules for query: '{query}'")
    if not _PAGERDUTY_API_HEADERS:
        logger.error("PagerDuty API headers not configured. Cannot search schedules.")
        return []
    all_schedules = await _fetch_and_cache_pagerduty_schedules()
    options: List[Dict[str, Any]] = []
    normalized_query = query.strip().lower()
    for schedule in all_schedules:
        schedule_name = schedule.get('name')
        if schedule_name:
            normalized_schedule_name = schedule_name.strip().lower()
            if normalized_query in normalized_schedule_name:
                options.append({
                    "text": {"type": "plain_text", "text": schedule_name},
                    "value": schedule.get('id', 'no_id')
                })
    if len(options) > 100: # Slack API limit for options
        options = options[:100]
    logger.debug(f"Found {len(options)} options for query '{query}')")
    return options