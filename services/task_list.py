# services/task_list.py

import json
import os
import uuid
import logging
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional

# Configure logging for this module
logger = logging.getLogger(__name__)

# --- Global Configuration for Task List Service ---
_TASKS_FILE_PATH: Optional[str] = None # This will be set by initialize_task_service
_OVERDUE_THRESHOLD_DAYS: int = 7 # Default to 7 days for a task to become overdue

# --- Initialization Function ---
def initialize_task_service(data_dir: str = "data", overdue_threshold_days: int = 7):
    """
    Initializes the task service by setting up the data directory and task file path.
    This function *must* be called once at application startup.
    :param data_dir: Directory where the tasks.json file will be stored.
    :param overdue_threshold_days: Number of days after creation an incomplete task becomes overdue.
    """
    global _TASKS_FILE_PATH, _OVERDUE_THRESHOLD_DAYS
    _OVERDUE_THRESHOLD_DAYS = overdue_threshold_days

    # Ensure the data directory exists
    data_dir_path = os.path.abspath(data_dir)
    os.makedirs(data_dir_path, exist_ok=True)
    _TASKS_FILE_PATH = os.path.join(data_dir_path, "tasks.json")

    # Create the tasks.json file if it doesn't exist or is empty/corrupted
    if not os.path.exists(_TASKS_FILE_PATH):
        try:
            # Initialize with an empty dictionary. Use a temp file and os.replace for atomicity even on first creation.
            temp_file_path = _TASKS_FILE_PATH + ".tmp"
            with open(temp_file_path, 'w') as f:
                json.dump({}, f) 
            os.replace(temp_file_path, _TASKS_FILE_PATH)
            logger.info(f"Created new tasks file at: {_TASKS_FILE_PATH}")
        except Exception as e:
            logger.error(f"CRITICAL ERROR: Could not create tasks file at {_TASKS_FILE_PATH}: {e}", exc_info=True)
            _TASKS_FILE_PATH = None # Mark as uninitialized if creation failed
            return
    else:
        logger.info(f"Tasks file found at: {_TASKS_FILE_PATH}")
        # Add logging to check initial content on startup
        try:
            with open(_TASKS_FILE_PATH, 'r') as f:
                initial_content = json.load(f)
                logger.info(f"Initial tasks.json content on startup: {initial_content}")
        except json.JSONDecodeError as e:
            logger.error(f"Error decoding initial tasks JSON from {_TASKS_FILE_PATH}: {e}", exc_info=True)
            # Attempt to recover by backing up the corrupted file and starting fresh
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = f"{_TASKS_FILE_PATH}.corrupted.{timestamp}"
            try:
                os.rename(_TASKS_FILE_PATH, backup_path)
                logger.error(f"Backed up corrupted tasks file to {backup_path}. Starting with empty tasks.")
                # Recreate the file as empty after backup, using atomic write
                temp_file_path = _TASKS_FILE_PATH + ".tmp"
                with open(temp_file_path, 'w') as f:
                    json.dump({}, f)
                os.replace(temp_file_path, _TASKS_FILE_PATH)
            except Exception as rename_e:
                logger.error(f"Could not back up or recreate corrupted tasks file: {rename_e}")
        except Exception as e:
            logger.error(f"Error reading initial tasks.json content on startup: {e}", exc_info=True)

# --- Internal Helper Functions ---
def _load_tasks() -> Dict[str, List[Dict[str, Any]]]:
    """Loads all tasks from the JSON file."""
    if not _TASKS_FILE_PATH:
        logger.error("Task file path not initialized. Cannot load tasks.")
        return {}
    if not os.path.exists(_TASKS_FILE_PATH):
        logger.warning(f"Tasks file does not exist at {_TASKS_FILE_PATH} when trying to load. Returning empty tasks.")
        return {}
    try:
        with open(_TASKS_FILE_PATH, 'r') as f:
            tasks = json.load(f)
            logger.debug(f"Successfully loaded tasks from {_TASKS_FILE_PATH}: {json.dumps(tasks, indent=2)}")
            return tasks
    except json.JSONDecodeError as e:
        logger.error(f"Error decoding tasks JSON from {_TASKS_FILE_PATH}: {e}", exc_info=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = f"{_TASKS_FILE_PATH}.corrupted.{timestamp}"
        try:
            os.rename(_TASKS_FILE_PATH, backup_path)
            logger.error(f"Backed up corrupted tasks file to {backup_path}. Starting with empty tasks.")
        except Exception as rename_e:
            logger.error(f"Could not back up corrupted tasks file: {rename_e}")
        return {} # Return empty tasks after backup attempt
    except Exception as e:
        logger.error(f"Error loading tasks from {_TASKS_FILE_PATH}: {e}", exc_info=True)
        return {}

def _save_tasks(tasks: Dict[str, List[Dict[str, Any]]]) -> bool:
    """Saves all tasks to the JSON file atomically."""
    if not _TASKS_FILE_PATH:
        logger.error("Task file path not initialized. Cannot save tasks.")
        return False
    temp_file_path = _TASKS_FILE_PATH + ".tmp"
    try:
        logger.debug(f"Attempting to save tasks to temporary file {temp_file_path}: {json.dumps(tasks, indent=2)}")
        with open(temp_file_path, 'w') as f:
            json.dump(tasks, f, indent=4)
            # Explicitly flush and sync to disk
            f.flush()
            os.fsync(f.fileno()) # This is the main addition
        os.replace(temp_file_path, _TASKS_FILE_PATH)
        logger.debug(f"Successfully saved tasks to {_TASKS_FILE_PATH} using atomic write with fsync.")
        return True
    except Exception as e:
        logger.error(f"CRITICAL ERROR: Error saving tasks to {_TASKS_FILE_PATH} via temporary file: {e}", exc_info=True)
        if os.path.exists(temp_file_path):
            os.remove(temp_file_path)
        return False

# --- Public Task Management Functions ---
def add_task(user_id: str, description: str) -> Dict[str, Any]:
    """Adds a new task for a user."""
    tasks = _load_tasks()
    user_tasks = tasks.get(user_id, [])
    new_task = {
        "id": str(uuid.uuid4()), # Unique ID for the task
        "description": description.strip(),
        "completed": False,
        "created_at": datetime.now().isoformat()
    }
    user_tasks.append(new_task)
    tasks[user_id] = user_tasks
    _save_tasks(tasks)
    logger.info(f"Added task for user {user_id}: '{description}' with ID: {new_task['id']}")
    return new_task

def get_tasks(user_id: str, completed: Optional[bool] = None) -> List[Dict[str, Any]]:
    """
    Retrieves tasks for a user, optionally filtered by completion status.
    :param completed: True for completed, False for incomplete, None for all.
    """
    tasks = _load_tasks()
    user_tasks = tasks.get(user_id, [])
    logger.debug(f"get_tasks for user {user_id} (filter completed={completed}): Raw tasks fetched: {user_tasks}")
    if completed is None:
        # Sort by creation time, new tasks first
        filtered_tasks = sorted(user_tasks, key=lambda t: t.get("created_at", ""), reverse=True)
        return filtered_tasks
    else:
        # Use .get("completed", False) to handle cases where "completed" might be missing
        filtered_tasks = [task for task in user_tasks if task.get("completed", False) == completed] 
        # Sort by creation time, new tasks first
        filtered_tasks = sorted(filtered_tasks, key=lambda t: t.get("created_at", ""), reverse=True)
        logger.debug(f"get_tasks: Filtered tasks for user {user_id}: {filtered_tasks}")
        return filtered_tasks

def get_overdue_tasks(user_id: str) -> List[Dict[str, Any]]:
    """
    Retrieves incomplete tasks for a user that are past their overdue threshold.
    Tasks are considered overdue if their creation date + _OVERDUE_THRESHOLD_DAYS is in the past.
    """
    tasks = _load_tasks()
    user_tasks = tasks.get(user_id, [])
    overdue_tasks = []
    current_time = datetime.now()
    for task in user_tasks:
        if not task.get("completed", False): # Only consider incomplete tasks
            created_at_str = task.get("created_at")
            if created_at_str:
                try:
                    created_at = datetime.fromisoformat(created_at_str)
                    overdue_date = created_at + timedelta(days=_OVERDUE_THRESHOLD_DAYS)
                    if current_time > overdue_date:
                        overdue_tasks.append(task)
                except ValueError:
                    logger.warning(f"Task {task.get('id')} has invalid created_at format: {created_at_str}")
            else:
                logger.warning(f"Task {task.get('id')} is missing created_at timestamp.")
    # Sort overdue tasks by creation time, oldest first
    overdue_tasks.sort(key=lambda t: t.get("created_at", ""))
    logger.debug(f"Overdue tasks for user {user_id}: {overdue_tasks}")
    return overdue_tasks

def mark_task_complete(user_id: str, task_id: str) -> bool:
    """Marks a specific task as complete for a user."""
    tasks = _load_tasks()
    user_tasks = tasks.get(user_id)
    if user_tasks:
        for task in user_tasks:
            if task["id"] == task_id and not task.get("completed", False): # Use .get for safety and default to False
                task["completed"] = True
                task["completed_at"] = datetime.now().isoformat() # Add completion timestamp
                _save_tasks(tasks)
                logger.info(f"Marked task {task_id} as complete for user {user_id}.")
                return True
    logger.warning(f"Task {task_id} not found or already complete for user {user_id}.")
    return False

def delete_task(user_id: str, task_id: str) -> bool:
    """Deletes a specific task for a user."""
    tasks = _load_tasks()
    user_tasks = tasks.get(user_id)
    if user_tasks:
        initial_count = len(user_tasks)
        # Create a new list excluding the task to be deleted
        tasks[user_id] = [task for task in user_tasks if task["id"] != task_id]
        if len(tasks[user_id]) < initial_count: # Check if a task was actually removed
            _save_tasks(tasks)
            logger.info(f"Deleted task {task_id} for user {user_id}.")
            return True
    logger.warning(f"Task {task_id} not found for user {user_id}.")
    return False
