# services/oncall.py

import requests
import os
from datetime import datetime, timedelta
import pytz
import logging
from collections import defaultdict
import re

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
    'PG40RO7', 'PBTJ9SG', 'PYBWINJ', 'PHIJZ8M', 'P0NLXEV',
    'PKE13WP', 'PH4D2GM', 'PSO9AO2', 'PHBX7BZ', 'P9TH8KT',
    'P8BN642', 'PYJRQN2', 'PSLGDYL'
    # Add or remove PagerDuty User IDs as needed
]

PAGERDUTY_BASE_URL = "https://api.pagerduty.com"
MAX_GAP_FOR_CONSOLIDATION = timedelta(hours=24) # Maximum gap between shifts to consolidate them

# --- Initialization Functions ---
def initialize_oncall_service(bot_timezone_str: str):
    """
    Initializes the on-call service's configuration using environment variables.
    This function MUST be called from main.py AFTER load_dotenv() has run.
    """
    global _PD_API_KEY, _PD_USER_EMAIL, _PAGERDUTY_API_HEADERS, _LOCAL_TIMEZONE

    # It's now safe to get environment variables as load_dotenv() should have run
    _PD_API_KEY = os.getenv("PAGERDUTY_API_KEY")
    _PD_USER_EMAIL = os.getenv("PAGERDUTY_USER_EMAIL")

    logger.info(f"DEBUG_ONCALL_INIT: PAGERDUTY_API_KEY: {'Set' if _PD_API_KEY else 'Not Set'}")
    logger.info(f"DEBUG_ONCALL_INIT: PAGERDUTY_USER_EMAIL: {'Set' if _PD_USER_EMAIL else 'Not Set'}")

    if not _PD_API_KEY or not _PD_USER_EMAIL:
        logger.critical("Error: PagerDuty API key or email is not set in environment variables. "
                        "On-call service will not function correctly. Please check your .env file.")
        return False # Indicate failure

    # Construct headers now that PD_API_KEY and PD_USER_EMAIL are set
    _PAGERDUTY_API_HEADERS = {
        "Accept": "application/vnd.pagerduty+json;version=2",
        "Authorization": f"Token token={_PD_API_KEY}",
        "Content-Type": "application/json",
        "From": _PD_USER_EMAIL # PagerDuty recommends setting a From header for API requests
    }

    try:
        _LOCAL_TIMEZONE = pytz.timezone(bot_timezone_str)
        logger.debug(f"Local timezone for oncall service set to: {bot_timezone_str}")
    except pytz.UnknownTimeZoneError:
        logger.error(f"Unknown timezone specified for BOT_TIMEZONE: {bot_timezone_str}. Defaulting to UTC for display.")
        _LOCAL_TIMEZONE = pytz.utc # Fallback to UTC if timezone is invalid

    logger.info("On-call service configuration initialized successfully.")
    return True # Indicate success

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
def fetch_oncall_schedule_from_pagerduty(user_ids: list, days_in_future: int = 7) -> list | None:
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
        "user_ids[]": user_ids, # Filter by specific PagerDuty user IDs
        "since": now_utc.isoformat(),
        "until": until_utc.isoformat(),
        "include[]": ["schedules", "users"], # Include schedule and user details for context and email
        "limit": 100 # Max limit per page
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

            response = requests.get(
                f"{PAGERDUTY_BASE_URL}/oncalls",
                headers=_PAGERDUTY_API_HEADERS,
                params=params
            )
            response.raise_for_status() # Raises an HTTPError for bad responses (4xx or 5xx)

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
    """
    if not shifts:
        return []

    # Sort shifts by start time
    shifts.sort(key=lambda x: x['start'])

    consolidated = []
    current_shift = shifts[0]

    for i in range(1, len(shifts)):
        next_shift = shifts[i]

        # Check if shifts are on the same schedule (important for consolidation logic)
        same_schedule = (current_shift.get('schedule_id') == next_shift.get('schedule_id') and current_shift.get('schedule_id') is not None) or \
                        (current_shift.get('schedule_summary') == next_shift.get('schedule_summary') and current_shift.get('schedule_summary') != 'Unknown Schedule')

        # Calculate gap between shifts
        gap = next_shift['start'] - current_shift['end']

        # Consolidate if they are on the same schedule, start immediately after or within max gap
        if same_schedule and gap >= timedelta(0) and gap <= MAX_GAP_FOR_CONSOLIDATION:
            current_shift['end'] = max(current_shift['end'], next_shift['end']) # Extend the end time
        else:
            consolidated.append(current_shift) # Add current consolidated block
            current_shift = next_shift # Start new consolidated block

    consolidated.append(current_shift) # Add the last consolidated block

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
        'email': None, # Stores the PagerDuty user's email
        'primary_raw': [],
        'backup_raw': []
    })

    for shift_index, shift_entry in enumerate(raw_oncalls):
        user_id = shift_entry.get('user', {}).get('id')
        user_summary = shift_entry.get('user', {}).get('summary')
        user_email = shift_entry.get('user', {}).get('email') # Extract email here

        if not user_id:
            logger.warning(f"On-call entry at index {shift_index} missing user ID, skipping: {shift_entry}")
            continue

        # Update user's name and email if not already set or more specific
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
            # PagerDuty timestamps might end with Z for UTC. .replace('Z', '+00:00') handles this.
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
        elif escalation_level is not None and escalation_level > 1: # Explicitly check for >1 for backup
            user_data[user_id]['backup_raw'].append(parsed_shift)
        else:
            logger.debug(f"On-call entry for {user_summary} (ID: {user_id}, Index: {shift_index}) "
                           f"has no valid escalation_level (value: {escalation_level}), skipping categorization: {shift_entry}")

    processed_users = {}
    for user_id, data in user_data.items():
        # Only add users who have at least one primary or backup shift
        if data['primary_raw'] or data['backup_raw']:
            processed_users[user_id] = {
                'name': data['name'],
                'email': data['email'], # Include email in the final processed data
                'primary_shifts': _consolidate_shifts(data['primary_raw']),
                'backup_shifts': _consolidate_shifts(data['backup_raw'])
            }

    logger.info(f"Processed on-call data for {len(processed_users)} unique users.")
    return processed_users

# --- Huddle-specific On-Call Lookup ---
async def get_current_oncall_person_for_huddle() -> tuple[str | None, str | None]:
    """
    Determines the current primary on-call person's Slack ID and PagerDuty name.
    If no primary is found, it attempts to find a current secondary on-call person.
    Leverages the existing fetch and process functions.

    Returns:
        tuple (str, str): (slack_user_id, pagerduty_user_name) of the person currently on-call,
                          or (None, None) if no one is found or an error occurs.
    """
    # Ensure necessary configurations are present
    if not _PD_API_KEY or not _PD_USER_EMAIL:
        logger.error("PagerDuty API Key or email not configured. Cannot determine on-call for huddle.")
        return None, None
    if not TARGET_USER_IDS:
        logger.warning("TARGET_USER_IDS is empty. Cannot determine on-call for huddle.")
        return None, None
    if slack_client_for_oncall_service is None:
        logger.error("Slack client not set in oncall_service. Cannot map PagerDuty user to Slack ID. Call set_slack_client_for_oncall_service().")
        return None, None

    # Fetch data for a small window around now (e.g., 1 day) to ensure we get current shifts.
    raw_oncall_data = fetch_oncall_schedule_from_pagerduty(TARGET_USER_IDS, days_in_future=1)

    if raw_oncall_data is None:
        logger.error("Failed to fetch raw on-call data from PagerDuty for huddle lookup.")
        return None, None
    elif not raw_oncall_data:
        logger.info("No on-call data found for target users for huddle lookup.")
        return None, None

    processed_oncalls = process_oncalls_for_display(raw_oncall_data)
    now_utc = datetime.now(pytz.utc)

    # Sort users by name for consistent (though not strictly necessary) selection if multiple are on-call
    sorted_users = sorted(processed_oncalls.items(), key=lambda item: item[1]['name'].lower())

    # --- Step 1: Look for an active Primary (Level 1) on-call person ---
    for user_id_key, data in sorted_users:
        for shift in data['primary_shifts']:
            # Check if the current time falls within this shift's duration
            if shift['start'] <= now_utc < shift['end']:
                if data['email']:
                    try:
                        # Attempt to lookup Slack user by email
                        slack_user_lookup_response = await slack_client_for_oncall_service.users_lookupByEmail(email=data['email'])
                        if slack_user_lookup_response["ok"]:
                            found_slack_id = slack_user_lookup_response["user"]["id"]
                            found_pd_name = data['name']
                            logger.info(f"Found current PRIMARY on-call for huddle: {found_pd_name} (Slack ID: {found_slack_id})")
                            return found_slack_id, found_pd_name # Return immediately, primary found and mapped
                        else:
                            logger.warning(f"Slack lookup failed for primary on-call {data['name']} ({data['email']}): {slack_user_lookup_response['error']}")
                    except Exception as e:
                        logger.error(f"Error looking up Slack ID for primary on-call {data['name']} ({data['email']}): {e}", exc_info=True)
                else:
                    logger.warning(f"No email found for primary on-call PagerDuty user {data['name']} (PD ID: {user_id_key}). Skipping Slack lookup.")
            # Continue to the next primary shift/user if current one isn't active or Slack mapping failed

    logger.info("No active primary on-call found or successfully mapped to Slack. Checking for secondary.")

    # --- Step 2: If no primary found/mapped, look for an active Secondary (Level >1) on-call person ---
    for user_id_key, data in sorted_users:
        for shift in data['backup_shifts']:
            # Check if the current time falls within this shift's duration
            if shift['start'] <= now_utc < shift['end']:
                if data['email']:
                    try:
                        # Attempt to lookup Slack user by email
                        slack_user_lookup_response = await slack_client_for_oncall_service.users_lookupByEmail(email=data['email'])
                        if slack_user_lookup_response["ok"]:
                            found_slack_id = slack_user_lookup_response["user"]["id"]
                            found_pd_name = data['name']
                            logger.info(f"Found current SECONDARY on-call for huddle: {found_pd_name} (Slack ID: {found_slack_id})")
                            return found_slack_id, found_pd_name # Return immediately, secondary found and mapped
                        else:
                            logger.warning(f"Slack lookup failed for secondary on-call {data['name']} ({data['email']}): {slack_user_lookup_response['error']}")
                    except Exception as e:
                        logger.error(f"Error looking up Slack ID for secondary on-call {data['name']} ({data['email']}): {e}", exc_info=True)
                else:
                    logger.warning(f"No email found for secondary on-call PagerDuty user {data['name']} (PD ID: {user_id_key}). Skipping Slack lookup.")

    logger.info("No active primary or secondary on-call found or successfully mapped to Slack for huddle initiation.")
    return None, None # Neither primary nor secondary found or could be mapped

# --- Helper to format a single shift or a list of shifts for Slack (display) ---
def _format_shift_range_for_slack(shifts: list) -> str:
    """
    Formats a list of consolidated shift dictionaries into a human-readable string for Slack.
    Uses 'Today', 'Tomorrow', or 'DayOfWeek' for clarity where appropriate.
    """
    if not shifts:
        return "None"

    formatted_ranges = []
    # Use the globally configured timezone for display
    now_local = datetime.now(_LOCAL_TIMEZONE)
    today_date = now_local.date()
    tomorrow_date = (now_local + timedelta(days=1)).date()

    for shift in shifts:
        start_local = shift['start'].astimezone(_LOCAL_TIMEZONE)
        end_local = shift['end'].astimezone(_LOCAL_TIMEZONE)

        # Determine start date string
        if start_local.date() == today_date:
            start_date_str = "Today"
        elif start_local.date() == tomorrow_date:
            start_date_str = "Tomorrow"
        else:
            start_date_str = start_local.strftime('%a, %b %d') # E.g., 'Mon, Jun 17'

        # Determine end date string
        # Only show end date if it's different from the start date for brevity
        end_date_part = ""
        if end_local.date() != start_local.date():
            if end_local.date() == today_date:
                end_date_part = " (ends Today)"
            elif end_local.date() == tomorrow_date:
                end_date_part = " (ends Tomorrow)"
            else:
                end_date_part = end_local.strftime(' - %a, %b %d') # E.g., ' - Tue, Jun 18'

        time_range_str = f"{start_local.strftime('%I:%M %p')}{end_date_part} - {end_local.strftime('%I:%M %p')}"

        # Add schedule name if available and not 'Unknown Schedule'
        schedule_info = ""
        if shift.get('schedule_summary') and shift['schedule_summary'] != 'Unknown Schedule':
            schedule_info = f" ({shift['schedule_summary']})"

        formatted_ranges.append(f"*{start_date_str}*, {time_range_str}{schedule_info}") # Bold date for emphasis

    return "\n".join([f"• {r}" for r in formatted_ranges])

# --- Function to Get Today's Specific Shift Times from Consolidated Data (display) ---
def _get_todays_specific_shifts(processed_oncalls: dict, target_date: datetime.date, level: str = "primary_shifts"):
    """
    Extracts morning, evening, and night shift segments for the given target_date
    from the already processed and consolidated on-call data.
    Ensures that each person appears only once per shift segment (morning, evening, night).
    
    This function has been modified to show all shifts that occurred on the target date,
    regardless of the current time.
    """
    daily_segments = {
        "morning_shift": [],  # ~ 6 AM to 6 PM
        "evening_shift": [],  # ~ 6 PM to 12 AM (end of the day)
        "night_shift": [],    # ~ 12 AM to 6 AM (start of the day, continuing from previous night)
    }

    # Define time boundaries for the target date, adjusted to the current _LOCAL_TIMEZONE
    # These represent the *display buckets* for the target_date
 # In _get_todays_specific_shifts:
# Create naive datetime objects first
    morning_naive = datetime(target_date.year, target_date.month, target_date.day, 6, 0, 0)
    evening_naive = datetime(target_date.year, target_date.month, target_date.day, 18, 0, 0)
    night_naive_start = datetime(target_date.year, target_date.month, target_date.day, 0, 0, 0)
    night_naive_end = datetime(target_date.year, target_date.month, target_date.day, 6, 0, 0)
    last_second_of_day_naive = datetime(target_date.year, target_date.month, target_date.day, 23, 59, 59, 999999)


    # Then localize them (this is what you're already doing, but making it explicit)
    morning_segment_start = _LOCAL_TIMEZONE.localize(morning_naive)
    morning_segment_end = _LOCAL_TIMEZONE.localize(evening_naive)

    evening_segment_start = _LOCAL_TIMEZONE.localize(evening_naive)
    evening_segment_end = _LOCAL_TIMEZONE.localize(last_second_of_day_naive)

    night_segment_start = _LOCAL_TIMEZONE.localize(night_naive_start)
    night_segment_end = _LOCAL_TIMEZONE.localize(night_naive_end)
    # Use sets to track people already added to a segment to avoid output duplicates
    added_to_morning = set()
    added_to_evening = set()
    added_to_night = set()

    for user_id, data in processed_oncalls.items():
        person_name = data['name']
        shifts_to_check = data.get(level, [])

        for shift in shifts_to_check:
            shift_start_dt_local = shift['start'].astimezone(_LOCAL_TIMEZONE)
            shift_end_dt_local = shift['end'].astimezone(_LOCAL_TIMEZONE)

            # Check for Morning Shift overlap (6 AM - 6 PM on target_date)
            # A shift overlaps if its start is before the segment's end AND its end is after the segment's start
            if (shift_start_dt_local < morning_segment_end and shift_end_dt_local > morning_segment_start):
                actual_segment_start = max(shift_start_dt_local, morning_segment_start)
                actual_segment_end = min(shift_end_dt_local, morning_segment_end)

                if actual_segment_start < actual_segment_end and person_name not in added_to_morning:
                    daily_segments["morning_shift"].append(
                        (person_name, actual_segment_start.strftime("%I:%M %p"), actual_segment_end.strftime("%I:%M %p"))
                    )
                    added_to_morning.add(person_name)

            # Check for Evening Shift overlap (6 PM - 12 AM on target_date)
            if (shift_start_dt_local < evening_segment_end and shift_end_dt_local > evening_segment_start):
                actual_segment_start = max(shift_start_dt_local, evening_segment_start)
                actual_segment_end = min(shift_end_dt_local, evening_segment_end)

                if actual_segment_start < actual_segment_end and person_name not in added_to_evening:
                    daily_segments["evening_shift"].append(
                        (person_name, actual_segment_start.strftime("%I:%M %p"), actual_segment_end.strftime("%I:%M %p"))
                    )
                    added_to_evening.add(person_name)

            # Check for Night Shift overlap (12 AM - 6 AM on target_date, from previous night or starting this day)
            # This segment specifically looks for shifts that cover the early morning hours of target_date.
            if (shift_start_dt_local < night_segment_end and shift_end_dt_local > night_segment_start):
                actual_segment_start = max(shift_start_dt_local, night_segment_start)
                actual_segment_end = min(shift_end_dt_local, night_segment_end)

                if actual_segment_start < actual_segment_end and person_name not in added_to_night:
                    daily_segments["night_shift"].append(
                        (person_name, actual_segment_start.strftime("%I:%M %p"), actual_segment_end.strftime("%I:%M %p"))
                    )
                    added_to_night.add(person_name)
    return daily_segments

# --- Slack Block Generation Functions (for /oncall command) ---

async def get_oncall_today_slack_blocks(user_id: str) -> tuple[list, str]:
    """
    Fetches and formats today's primary on-call shifts into Slack blocks.
    The 'await' keyword is used because it attempts to resolve Slack User IDs.
    """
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
    
    if not _LOCAL_TIMEZONE:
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

    # Fetch data for today and part of yesterday to capture night shifts that started yesterday
    # but extend into today's early morning. Fetching 2 days in future should be sufficient
    # to ensure all of 'today's' shifts are covered, even if they end tomorrow.
    raw_oncall_data = fetch_oncall_schedule_from_pagerduty(TARGET_USER_IDS, days_in_future=2)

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
    # Use datetime.now(_LOCAL_TIMEZONE) to get a timezone-aware object for tzname
    now_localized_for_tzname = datetime.now(_LOCAL_TIMEZONE)
    # timezone_abbr = _LOCAL_TIMEZONE.tzname(now_localized_for_tzname) or 'Unknown Timezone' # <-- OLD LINE CAUSING ERROR
    timezone_abbr = now_localized_for_tzname.tzname() or 'Unknown Timezone' # <-- NEW LINE
    fallback_text = f"Today's Primary On-Call Schedule ({today_formatted} {timezone_abbr}):"
    blocks.append({
        "type": "header",
        "text": {
            "type": "plain_text",
            "text": f"🗓️ Today's Primary On-Call ({today_formatted} {timezone_abbr})",
            "emoji": True
        }
    })

    # Helper to resolve Slack ID and format person display
    async def get_person_display(person_name, processed_data):
        slack_id = None
        if slack_client_for_oncall_service:
            try:
                # Find the email for the person_name
                user_email_for_lookup = next((data['email'] for uid, data in processed_data.items() if data['name'] == person_name), None)
                if user_email_for_lookup:
                    slack_user_lookup_response = await slack_client_for_oncall_service.users_lookupByEmail(email=user_email_for_lookup)
                    if slack_user_lookup_response["ok"]:
                        slack_id = slack_user_lookup_response["user"]["id"]
            except Exception as e:
                # Log a warning but don't fail the entire process for one user's lookup
                logger.warning(f"Failed to lookup Slack ID for {person_name} (email: {user_email_for_lookup if 'user_email_for_lookup' in locals() else 'N/A'}): {e}")
        return f"<@{slack_id}>" if slack_id else person_name

    # Morning Shift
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
            "text": "*☀️ Morning Shift (approx. 6:00 AM - 6:00 PM):*\n" + "\n".join(morning_text_lines)
        }
    })

    # Evening Shift
    evening_text_lines = []
    if todays_primary_shifts["evening_shift"]:
        for person, start, end in sorted(todays_primary_shifts["evening_shift"]):
            person_display = await get_person_display(person, processed_oncalls)
            evening_text_lines.append(f"• *{person_display}*: {start} - {end}")
    else:
        evening_text_lines.append("No Level 1 on-call found for this period.")
    blocks.append({
        "type": "section",
        "text": {
            "type": "mrkdwn",
            "text": "*🌆 Evening Shift (approx. 6:00 PM - 12:00 AM):*\n" + "\n".join(evening_text_lines)
        }
    })

    # Night Shift
    night_text_lines = []
    if todays_primary_shifts["night_shift"]:
        for person, start, end in sorted(todays_primary_shifts["night_shift"]):
            person_display = await get_person_display(person, processed_oncalls)
            night_text_lines.append(f"• *{person_display}*: {start} - {end}")
    else:
        night_text_lines.append("No Level 1 on-call found for this period.")
    blocks.append({
        "type": "section",
        "text": {
            "type": "mrkdwn",
            "text": "*🌙 Night Shift (ending today, approx. 12:00 AM - 6:00 AM):*\n" + "\n".join(night_text_lines)
        }
    })

    return blocks, fallback_text


async def get_oncall_1week_slack_blocks(user_id: str) -> tuple[list, str]:
    """
    Fetches and formats the next 7 days of on-call shifts into Slack blocks.
    The 'await' keyword is used because it attempts to resolve Slack User IDs.
    """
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
    
    if not _LOCAL_TIMEZONE:
        logger.error("BOT_TIMEZONE is not initialized in oncall_service.")
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": "Error: Bot timezone not initialized. Please check your bot's configuration."
            }
        })
        return blocks, "Bot timezone not initialized."

    # Fetch 7 days from now (inclusive of today) + an extra day to catch shifts spanning midnight
    # So, days_in_future should be 7 to get data for the next 7 full days, starting from now.
    # If you want 7 *full* days from *today's start*, you might fetch for 8 days.
    # For a "next 7 days" view starting from now:
    raw_oncall_data = fetch_oncall_schedule_from_pagerduty(TARGET_USER_IDS, days_in_future=7)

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

    # Use datetime.now(_LOCAL_TIMEZONE) to get a timezone-aware object for tzname
    now_localized_for_tzname = datetime.now(_LOCAL_TIMEZONE)
    timezone_abbr = _LOCAL_TIMEZONE.tzname(now_localized_for_tzname) or 'Unknown Timezone'
    
    fallback_text = f"Upcoming 7-Day On-Call Schedule ({timezone_abbr}):"
    blocks.append({
        "type": "header",
        "text": {
            "type": "plain_text",
            "text": f"🗓️ On-Call Schedule (Next 7 Days - {timezone_abbr})",
            "emoji": True
        }
    })

    sorted_users = sorted(processed_oncalls.items(), key=lambda item: item[1]['name'].lower())

    # Helper to resolve Slack ID and format person display (re-using the one from get_oncall_today_slack_blocks)
    async def get_person_display(person_name, processed_data):
        slack_id = None
        if slack_client_for_oncall_service:
            try:
                user_email_for_lookup = next((data['email'] for uid, data in processed_data.items() if data['name'] == person_name), None)
                if user_email_for_lookup:
                    slack_user_lookup_response = await slack_client_for_oncall_service.users_lookupByEmail(email=user_email_for_lookup)
                    if slack_user_lookup_response["ok"]:
                        slack_id = slack_user_lookup_response["user"]["id"]
            except Exception as e:
                logger.warning(f"Failed to lookup Slack ID for {person_name} (email: {user_email_for_lookup if 'user_email_for_lookup' in locals() else 'N/A'}): {e}")
        return f"<@{slack_id}>" if slack_id else person_name

    for user_id_key, data in sorted_users:
        name = data['name']
        primary_shifts = data['primary_shifts']
        backup_shifts = data['backup_shifts']

        # Determine the cutoff date for 7 days (exclusive, so up to start of 8th day)
        # We fetch 7 days in future, so shifts ending on the 7th day should be included.
        # This will show shifts from 'now' for 7 days forward.
        seven_days_from_now = datetime.now(_LOCAL_TIMEZONE) + timedelta(days=7)

        # Filter and format primary shifts for display within the 7-day window
        formatted_primary_shifts = []
        if primary_shifts:
            for shift in primary_shifts:
                start_local = shift['start'].astimezone(_LOCAL_TIMEZONE)
                end_local = shift['end'].astimezone(_LOCAL_TIMEZONE)
                
                # Check if the shift overlaps with the next 7 days from the *current moment*
                # A shift is relevant if it starts before our 7-day cutoff AND ends after "now"
                if start_local < seven_days_from_now and end_local > datetime.now(_LOCAL_TIMEZONE):
                    
                    # Ensure the formatted range doesn't show dates far in the past if a long shift
                    # started before the 7-day window but extends into it.
                    display_start_local = max(start_local, datetime.now(_LOCAL_TIMEZONE))

                    start_date_str = display_start_local.strftime('%a, %b %d')
                    
                    end_date_part = ""
                    if end_local.date() != start_local.date():
                        end_date_part = end_local.strftime(' - %a, %b %d')

                    time_range_str = f"{display_start_local.strftime('%I:%M %p')}{end_date_part} - {end_local.strftime('%I:%M %p')}"
                    
                    schedule_info = ""
                    if shift.get('schedule_summary') and shift['schedule_summary'] != 'Unknown Schedule':
                        schedule_info = f" ({shift['schedule_summary']})"
                        
                    formatted_primary_shifts.append(f"*{start_date_str}*, {time_range_str}{schedule_info}")
        
        primary_shift_text = "None"
        if formatted_primary_shifts:
            primary_shift_text = "\n".join([f"• {r}" for r in formatted_primary_shifts])


        # Filter and format backup shifts for display within the 7-day window
        formatted_backup_shifts = []
        if backup_shifts:
            for shift in backup_shifts:
                start_local = shift['start'].astimezone(_LOCAL_TIMEZONE)
                end_local = shift['end'].astimezone(_LOCAL_TIMEZONE)

                # Check if the shift overlaps with the next 7 days from the *current moment*
                if start_local < seven_days_from_now and end_local > datetime.now(_LOCAL_TIMEZONE):
                    
                    display_start_local = max(start_local, datetime.now(_LOCAL_TIMEZONE))

                    start_date_str = display_start_local.strftime('%a, %b %d')
                    
                    end_date_part = ""
                    if end_local.date() != start_local.date():
                        end_date_part = end_local.strftime(' - %a, %b %d')

                    time_range_str = f"{display_start_local.strftime('%I:%M %p')}{end_date_part} - {end_local.strftime('%I:%M %p')}"

                    schedule_info = ""
                    if shift.get('schedule_summary') and shift['schedule_summary'] != 'Unknown Schedule':
                        schedule_info = f" ({shift['schedule_summary']})"

                    formatted_backup_shifts.append(f"*{start_date_str}*, {time_range_str}{schedule_info}")

        backup_shift_text = "None"
        if formatted_backup_shifts:
            backup_shift_text = "\n".join([f"• {r}" for r in formatted_backup_shifts])

        # Only add user's block if they have *any* shifts (primary or backup) in the next 7 days
        if formatted_primary_shifts or formatted_backup_shifts:
            person_display_name = await get_person_display(name, processed_oncalls)
            user_block_text = f"*👤 {person_display_name}*\n"
            user_block_text += f"> *Primary (Level 1):*\n>{primary_shift_text.replace('\n', '\n>')}\n"
            user_block_text += f"> *Backup (Level >1):*\n>{backup_shift_text.replace('\n', '\n>')}"

            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": user_block_text
                }
            })
            blocks.append({"type": "divider"}) # Add a divider between users for readability

    # Remove the last divider if it exists
    if blocks and blocks[-1].get("type") == "divider":
        blocks.pop()

    return blocks, fallback_text
