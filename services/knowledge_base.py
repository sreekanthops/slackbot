import os
import re
import logging
from collections import defaultdict
from urllib.parse import quote
from fuzzywuzzy import fuzz, process
import glob # Needed for file discovery

# Ensure the logger for this module is configured.
logger = logging.getLogger(__name__)

# --- Global State for Knowledge Base (only within this module) ---
loaded_knowledge_bases = {}
normalized_service_names = {} # Stores user-friendly names mapped to actual service keys

# --- Configuration ---
DOCS_DIR = "docs" # Path relative to the main bot directory

# Base URL for the GitHub repository, where services READMEs are expected to live.
# The {repo_name} placeholder will now use the mapped repository name.
# IMPORTANT: Adjust this to your actual GitHub URL structure.
GITHUB_REPO_BASE_URL_PATTERN = "https://github.ibm.com/nettools/{repo_name}/blob/develop"

# --- MAPPING FOR GITHUB REPOSITORY NAMES ---
# This dictionary maps the local service key (from filename) to the actual GitHub repo name.
# Add entries here ONLY for services where the .md filename is different from the GitHub repo name.
# If the .md filename is the same as the GitHub repo name, you DO NOT need to add it here.
# IMPORTANT: Adjust these mappings to your actual repository names.
GITHUB_REPO_NAME_MAPPING = {
    "metrics-alerts-sm": "metrics-alerts-self-monitoring", # Example: maps 'metrics-alerts-sm.md' to 'metrics-alerts-self-monitoring' repo
    "vun-ticket": "vulnerability-ticket-repo", # Assuming 'vun-ticket.md' maps to 'vulnerability-ticket-repo' repo
    # Add other necessary mappings specific to your environment
}

# --- MAPPING FOR DISPLAY NAMES ---
# This dictionary maps the internal service key (from filename) to a user-friendly display name.
# This name will be used in bot responses.
# IMPORTANT: Adjust these display names as needed.
SERVICE_DISPLAY_NAMES = {
    "metrics-alerts-sm": "Metrics Alerts Self Monitoring",
    "log-alerts": "Log Alerts",
    "vun-ticket": "Vulnerability Ticket",
    # Add other display names as needed. If a service isn't here, it will default to Title Case of its key.
}


class KnowledgeBaseCore:
    def __init__(self, service_name, readme_path, base_github_url):
        self.service_name = service_name # e.g., "metrics-alerts-sm"
        # Set a user-friendly display name for the service
        self.display_name = SERVICE_DISPLAY_NAMES.get(service_name, service_name.replace('-', ' ').title())

        self.readme_path = readme_path
        self.base_github_url = base_github_url
        self.content = self._load_readme_content()
        # sections will now store: normalized_key -> (original_display_title, full_content)
        self.sections = {}
        # section_order will store: normalized_key in the order they appear in the README
        self.section_order = []
        self._parse_sections()

    def _load_readme_content(self):
        if not os.path.exists(self.readme_path):
            raise FileNotFoundError(f"README file not found: {self.readme_path}")
        with open(self.readme_path, "r", encoding="utf-8") as f:
            return f.read()

    def _normalize_section_key(self, title_text):
        """Helper to create a consistent, normalized key for internal lookup (can be singularized)."""
        normalized_key = title_text.lower().replace(' ', '-')
        # Remove any characters that are not alphanumeric, hyphens, or underscores
        # This makes keys more robust to special characters in headings.
        normalized_key = re.sub(r'[^\w-]', '', normalized_key)
        # Apply specific normalization rules for 's' and 'faq' only for the KEY
        if normalized_key.endswith("s") and normalized_key not in ["faqs", "metrics"]:
            normalized_key = normalized_key[:-1] # This is for internal lookup consistency
        if normalized_key == "faqs":
            normalized_key = "faq"
        return normalized_key

    def _parse_sections(self):
        # 1. Identify fenced code blocks (lines starting with ```)
        code_fence_pattern = re.compile(r"^```[^\n]*$", re.MULTILINE)
        code_blocks = [] # Stores (start_index, end_index) for each code block
        in_code_block = False
        current_code_block_start_index = -1

        lines = self.content.splitlines(keepends=True) # Keep newlines to preserve accurate indices
        current_char_index = 0

        for line in lines:
            if code_fence_pattern.match(line):
                if not in_code_block:
                    in_code_block = True
                    current_code_block_start_index = current_char_index # Start of the opening fence line
                else:
                    in_code_block = False
                    # End of the closing fence line, exclusive of the fence itself
                    code_blocks.append((current_code_block_start_index, current_char_index + len(line)))
                    current_code_block_start_index = -1 # Reset
            current_char_index += len(line)

        # Handle case where file ends with an unclosed code block (unlikely but robust)
        if in_code_block and current_code_block_start_index != -1:
            code_blocks.append((current_code_block_start_index, len(self.content)))

        logger.debug(f"KnowledgeBaseCore '{self.service_name}': Detected code blocks: {code_blocks}")


        # 2. Find headings, excluding those within identified code blocks
        heading_pattern = re.compile(r"^(#+)\s*(.*?)\s*$", re.MULTILINE)
        found_headings_meta = []

        for match in heading_pattern.finditer(self.content):
            heading_start_index = match.start()

            is_inside_code_block = False
            for cb_start, cb_end in code_blocks:
                # Check if heading_start_index falls within a code block range.
                # A heading line should not be included if its start is strictly
                # after the opening fence and before the closing fence.
                if cb_start < heading_start_index < cb_end:
                    is_inside_code_block = True
                    break

            if is_inside_code_block:
                continue # Skip this match, it's inside a code block

            level = len(match.group(1)) # Number of '#' characters
            original_title_text = match.group(2).strip()

            if level == 1 or level == 2: # Only consider H1 and H2 for sections/buttons
                found_headings_meta.append((level, original_title_text, match.start()))

        logger.debug(f"KnowledgeBaseCore '{self.service_name}': Found headings meta: {found_headings_meta}")


        # 3. Now, iterate through the filtered headings and extract their content
        sections_temp = {}
        section_order_temp = []

        for i, (level, original_title_text, start_index) in enumerate(found_headings_meta):
            content_end_index = len(self.content)
            if i + 1 < len(found_headings_meta):
                content_end_index = found_headings_meta[i+1][2] # Start index of the next heading

            full_section_content = self.content[start_index:content_end_index].strip()

            normalized_key = self._normalize_section_key(original_title_text)

            if normalized_key not in sections_temp: # Prevent duplicates for identical headings
                sections_temp[normalized_key] = (original_title_text, full_section_content)
                section_order_temp.append(normalized_key)
            else:
                logger.debug(f"KnowledgeBaseCore '{self.service_name}': Skipping duplicate normalized key '{normalized_key}' for heading '{original_title_text}'")

        self.sections = sections_temp
        self.section_order = section_order_temp
        logger.debug(f"KnowledgeBaseCore '{self.service_name}': Final sections keys: {list(self.sections.keys())}")
        logger.debug(f"KnowledgeBaseCore '{self.service_name}': Final section order: {self.section_order}")


    def _format_section_for_slack(self, normalized_section_key, original_section_title, section_content):
        # Anchor name: derived directly from original title, lowercased, hyphenated, NO singularization.
        anchor_name = original_section_title.lower().replace(' ', '-')
        anchor_name = re.sub(r'[^\w-]', '', anchor_name) # Final cleanup for non-word chars

        # Use the base_github_url that was already correctly resolved to the actual repo name
        github_link = f"{self.base_github_url}/README.md#{quote(anchor_name)}"

        # Convert Markdown to Slack's mrkdwn format
        slack_formatted_content = section_content
        slack_formatted_content = re.sub(r'\[(.*?)\]\((.*?)\)', r'<\2|\1>', slack_formatted_content) # [text](link) -> <link|text>
        slack_formatted_content = re.sub(r'\*\*(.*?)\*\*', r'*\1*', slack_formatted_content) # **bold** -> *bold*
        slack_formatted_content = re.sub(r'__(.*?)__', r'*\1*', slack_formatted_content) # __bold__ -> *bold*

        # Convert code blocks to Slack's multiline code block format
        slack_formatted_content = re.sub(r'```(.*?)```', r'```\n\1\n```', slack_formatted_content, flags=re.DOTALL)

        # Remove only the heading line itself, as the full section content was passed in
        slack_formatted_content = re.sub(r'^(#+)\s*.*$', '', slack_formatted_content, flags=re.MULTILINE)
        slack_formatted_content = slack_formatted_content.strip()


        # Append the "Read full wiki" link, ensuring it uses the original_section_title for display
        if github_link:
            link_text = f"{self.display_name} - {original_section_title} Section"
            slack_formatted_content += f"\n\n📖 _Read full wiki: <{github_link}|{link_text}>_"

        return slack_formatted_content

    def get_answer_blocks(self, query, user_id):
        query_lower = query.lower().strip()

        found_section_content = None
        section_key = None

        # Normalize query to match how section keys are stored (lowercase, hyphenated, s-removed)
        normalized_query = query_lower.replace(' ', '-')
        if normalized_query.endswith("s") and normalized_query not in ["faqs", "metrics"]:
            normalized_query = normalized_query[:-1]
        if normalized_query == "faqs":
            normalized_query = "faq"

        # Prioritize exact section match
        for key in self.sections.keys():
            if normalized_query == key or \
               (key.endswith("s") and normalized_query == key[:-1]) or \
               (normalized_query == "faq" and key == "faqs") or \
               (key == "faqs" and normalized_query == "faq"):
                found_section_content = self.sections[key] # This will be (original_title, full_content)
                section_key = key
                break

        blocks = []
        fallback_text = "I couldn't find information for your query."

        if found_section_content:
            original_title_display, content_text = found_section_content
            fallback_text = f"Here's information on {original_title_display} for {self.display_name}."

            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"✅ *{self.display_name} - {original_title_display}*\n\n"
                            f"{self._format_section_for_slack(section_key, original_title_display, content_text)}"
                }
            })
        else:
            # Fallback to searching within content if no direct section match
            relevant_content = []
            for sec_title_key, (original_sec_title_display, content) in self.sections.items():
                # Search within the full section content
                if re.search(r'\b' + re.escape(query_lower) + r'\b', content.lower()):
                    # Create a snippet for the search result
                    summary_start_index = content.lower().find(query_lower)
                    snippet_length = 300
                    start_index = max(0, summary_start_index - 50)
                    end_index = start_index + snippet_length

                    snippet = content[start_index:end_index]
                    if len(content) > end_index:
                        snippet += "..."

                    # Format the snippet with a clear header
                    relevant_content.append(
                        f"🔍 *Found in {original_sec_title_display} Section:*\n"
                        f"{self._format_section_for_slack(sec_title_key, original_sec_title_display, snippet)}"
                    )

            if relevant_content:
                fallback_text = f"I found some related information for '{query}' in {self.display_name}."
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"🧐 Here's what I found for '{query}' in *{self.display_name}*:\n\n" + "\n\n".join(relevant_content)
                    }
                })
            else:
                # If nothing found, provide the help blocks for the service
                blocks, fallback_text = self.get_help_blocks(user_id) # get_help_blocks now returns a list of blocks
                blocks.insert(0, { # Insert this introductory message at the beginning of the list of blocks
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"😔 Sorry <@{user_id}>, I couldn't find specific information for '{query}' within *{self.display_name}*."
                    }
                })

        return blocks, fallback_text

    def get_help_blocks(self, user_id):
        fallback_text = f"Here's how I can help with {self.display_name}."

        # Use the base_github_url that was already correctly resolved to the actual repo name
        full_wiki_url = f"{self.base_github_url}/README.md"

        # Initial message section for the help block
        initial_message_block = {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"👋 Hey <@{user_id}>! Here's what I can tell you about *{self.display_name}*:\n"
                                f"Click a button below for quick info or type `{self.service_name.replace('-', ' ')} <topic>`.\n\n"
                                f"To view the full wiki: <{full_wiki_url}|{self.display_name} Full Wiki>"
            }
        }
        
        all_blocks_to_return = [initial_message_block]

        # Break buttons into multiple action blocks (max 5 per block)
        current_actions_block_elements = []
        max_buttons_per_block = 5

        # Add buttons for all sections found from H1 or H2 headings, preserving order
        for section_key in self.section_order:
            original_title_display, _ = self.sections[section_key] # Get the original display title
            button_text = original_title_display # Use the original title for the button label

            # Ensure button text doesn't exceed Slack's limit
            if len(button_text) > 75:
                button_text = button_text[:72] + "..."

            button_element = {
                "type": "button",
                "text": {"type": "plain_text", "text": button_text, "emoji": True},
                "value": section_key, # The value is the normalized key for lookup
                "style": "primary",
                "action_id": f"{self.service_name}_topic_query_button_{section_key.replace('-', '_')}" # Action ID uses underscores
            }
            
            current_actions_block_elements.append(button_element)

            # If the current block has 5 elements, finalize it and start a new one
            if len(current_actions_block_elements) == max_buttons_per_block:
                all_blocks_to_return.append({"type": "actions", "elements": current_actions_block_elements})
                current_actions_block_elements = [] # Reset for the next block

        # Add any remaining buttons in the last (potentially not full) block
        if current_actions_block_elements:
            all_blocks_to_return.append({"type": "actions", "elements": current_actions_block_elements})

        return all_blocks_to_return, fallback_text

# --- Module-Level Initialization and Public Functions ---

def initialize_knowledge_base_system():
    """
    Dynamically initializes all knowledge bases by scanning the DOCS_DIR.
    This function is called once at bot startup by main.py.
    """
    if not os.path.exists(DOCS_DIR):
        logger.warning(f"Docs directory not found at {DOCS_DIR}. Creating it.")
        os.makedirs(DOCS_DIR)
        logger.info(f"Created '{DOCS_DIR}' directory for knowledge bases.")

    # Clear previously loaded data if this function is called multiple times (e.g., during testing)
    loaded_knowledge_bases.clear()
    normalized_service_names.clear()

    # Scan the docs directory for markdown files
    for filename in os.listdir(DOCS_DIR):
        if filename.endswith(".md"):
            service_name_key = filename[:-3] # Remove .md extension to get service name
            readme_path = os.path.join(DOCS_DIR, filename)

            # Use GITHUB_REPO_NAME_MAPPING for the actual repo name
            actual_github_repo_name = GITHUB_REPO_NAME_MAPPING.get(service_name_key, service_name_key)
            base_github_url_for_kb = GITHUB_REPO_BASE_URL_PATTERN.format(repo_name=actual_github_repo_name)

            # Populate normalized_service_names for fuzzy matching
            # Add exact key and space-separated version
            normalized_service_names[service_name_key] = service_name_key
            normalized_service_names[service_name_key.replace('-', ' ')] = service_name_key
            # Add specific aliases (e.g., short forms, common misspellings) that map to the service_name_key
            if service_name_key == "metrics-alerts-sm":
                normalized_service_names["metrics alerts self monitoring"] = service_name_key
                normalized_service_names["metrics alerts sm"] = service_name_key
                normalized_service_names["metrics self monitoring"] = service_name_key
            elif service_name_key == "vun-ticket":
                normalized_service_names["vulnerability ticket"] = service_name_key
                normalized_service_names["vun tickets"] = service_name_key


            try:
                kb_instance = KnowledgeBaseCore(
                    service_name=service_name_key,
                    readme_path=readme_path,
                    base_github_url=base_github_url_for_kb
                )
                loaded_knowledge_bases[service_name_key] = kb_instance
                logger.info(f"Loaded knowledge base for service: '{service_name_key}' from '{readme_path}'")
            except FileNotFoundError:
                logger.error(f"Error: README file not found for service '{service_name_key}' at '{readme_path}'. Skipping.")
            except Exception as e:
                logger.error(f"Error loading knowledge base for '{service_name_key}': {e}")


    if not loaded_knowledge_bases:
        logger.warning("No knowledge bases were loaded. Ensure .md files exist in the 'docs/' directory.")


def find_matching_service(query):
    """
    Fuzzy matches a user's query against known service names.
    Returns the actual service key (e.g., 'log-alerts') or None if no good match.
    """
    choices = list(normalized_service_names.keys())

    # Use token_set_ratio for better partial matches, with a reasonable cutoff
    best_match_tuple = process.extractOne(query, choices, scorer=fuzz.token_set_ratio, score_cutoff=75)

    if best_match_tuple:
        matched_user_friendly_name = best_match_tuple[0]
        return normalized_service_names[matched_user_friendly_name]
    return None

def get_service_help_blocks(service_key, user_id):
    """
    Returns help blocks for a specific knowledge base service.
    """
    if service_key not in loaded_knowledge_bases:
        logger.error(f"Attempted to get help for unknown service: {service_key}")
        return [{"type": "section", "text": {"type": "mrkdwn", "text": f"Sorry, I don't have help information for service: {service_key.replace('-', ' ')}."}}], "Service not found."

    kb_instance = loaded_knowledge_bases[service_key]
    # get_help_blocks now returns a list of blocks
    blocks_list, fallback_text = kb_instance.get_help_blocks(user_id)
    return blocks_list, fallback_text


def get_answer_blocks(service_key, query, user_id):
    """
    Retrieves answer blocks for a specific query within a given knowledge base.
    """
    if service_key not in loaded_knowledge_bases:
        logger.error(f"Attempted to get answer for unknown service: {service_key}")
        return [{"type": "section", "text": {"type": "mrkdwn", "text": f"Sorry, I can't find information for service: {service_key.replace('-', ' ')}."}}], "Service not found."

    kb_instance = loaded_knowledge_bases[service_key]
    return kb_instance.get_answer_blocks(query, user_id)


def process_query_command(cleaned_text, user_id):
    """
    Attempts to process the cleaned text as a knowledge base query.
    Returns (True, blocks, fallback_text) if processed, otherwise (False, None, None).
    """
    detected_service_key = None
    remaining_query = cleaned_text.lower()

    best_match_score = 0
    best_match_length = 0
    potential_service_key = None

    # Iterate through all normalized service names to find the best starting match
    for user_friendly_name, actual_service_key in normalized_service_names.items():
        # Check if the cleaned_text starts with a known service name (case-insensitive)
        if cleaned_text.lower().startswith(user_friendly_name):
            # Ensure it's a full word match or followed by a space
            if len(cleaned_text.lower()) == len(user_friendly_name) or \
               (len(cleaned_text.lower()) > len(user_friendly_name) and cleaned_text.lower()[len(user_friendly_name)] == ' '):
                
                # Use fuzzy logic for the match, but only for the prefix
                score = fuzz.token_set_ratio(user_friendly_name, cleaned_text.lower()[:len(user_friendly_name) + (1 if len(cleaned_text.lower()) > len(user_friendly_name) else 0)])
                
                # A score of 80 or more is a good confidence match for a service name
                if score > best_match_score and score >= 80:
                    best_match_score = score
                    best_match_length = len(user_friendly_name)
                    potential_service_key = actual_service_key

    if potential_service_key:
        detected_service_key = potential_service_key
        # Extract the part of the query after the service name
        remaining_query = cleaned_text[best_match_length:].strip()
        logger.info(f"Detected service '{detected_service_key}' with remaining query: '{remaining_query}'")

        kb_instance = loaded_knowledge_bases.get(detected_service_key) # Use .get() for safety
        if not kb_instance: # Should not happen if detected_service_key comes from loaded_knowledge_bases
            logger.error(f"Knowledge base instance not found for detected key: {detected_service_key}")
            return False, None, None

        if not remaining_query:
            logger.info(f"Only service name '{detected_service_key}' provided. Showing help with buttons.")
            # get_help_blocks now returns a list of blocks
            blocks_list, fallback_text = kb_instance.get_help_blocks(user_id=user_id) 
            return True, blocks_list, fallback_text
        else:
            logger.info(f"Processing query '{remaining_query}' for service: '{detected_service_key}'.")
            blocks, fallback_text = kb_instance.get_answer_blocks(
                query=remaining_query,
                user_id=user_id
            )
            return True, blocks, fallback_text

    return False, None, None

def process_button_query(service_name, selected_query, user_id):
    """
    Processes a button click query for a specific knowledge base service.
    """
    if service_name not in loaded_knowledge_bases:
        logger.error(f"Button clicked for unknown service: {service_name}")
        return [{"type": "section", "text": {"type": "mrkdwn", "text": f"Sorry, I don't have information for '{service_name.replace('-', ' ')}'."}}], "Service not found."

    kb_instance = loaded_knowledge_bases[service_name]
    return kb_instance.get_answer_blocks(selected_query, user_id)

def get_available_service_names():
    """
    Returns a list of all loaded service keys (e.g., 'log-alerts').
    """
    return list(loaded_knowledge_bases.keys())

def get_all_services_buttons():
    """
    Generates a LIST of actions blocks with buttons for all loaded knowledge base services.
    Each actions block will contain a maximum of 5 buttons to prevent Slack's "+X more" behavior.
    Returns a list of actions block dictionaries, or an empty list if no services are loaded.
    """
    if not loaded_knowledge_bases:
        logger.warning("No knowledge bases loaded, cannot generate service buttons.")
        return []

    all_action_blocks = []
    current_actions_block_elements = [] # Accumulates elements for the current actions block
    max_buttons_per_block = 5 # Slack's recommended max for a single actions block row for optimal display

    # Sort services by their display name for a consistent order
    sorted_service_keys = sorted(loaded_knowledge_bases.keys(), key=lambda k: loaded_knowledge_bases[k].display_name)

    for service_key in sorted_service_keys:
        kb_instance = loaded_knowledge_bases[service_key]
        button_text = kb_instance.display_name # Use the user-friendly display name

        if len(button_text) > 75: # Slack button text limit
            button_text = button_text[:72] + "..."

        button_element = {
            "type": "button",
            "text": {"type": "plain_text", "text": button_text, "emoji": True},
            "value": service_key, # Value will be the service_key (e.g., "log-alerts")
            "style": "primary", # Make them primary buttons
            "action_id": f"service_help_button_{service_key.replace('-', '_')}" # Unique action_id
        }

        current_actions_block_elements.append(button_element)

        # If the current block has 5 elements, or if this is the last button, finalize the current block
        if len(current_actions_block_elements) == max_buttons_per_block:
            all_action_blocks.append({"type": "actions", "elements": current_actions_block_elements})
            current_actions_block_elements = [] # Reset for the next block

    # Add any remaining buttons in the last (potentially not full) block
    if current_actions_block_elements:
        all_action_blocks.append({"type": "actions", "elements": current_actions_block_elements})
    
    return all_action_blocks
