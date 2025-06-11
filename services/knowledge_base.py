import os
import re
import logging
from collections import defaultdict
from urllib.parse import quote
from fuzzywuzzy import fuzz, process

logger = logging.getLogger(__name__)

# --- Global State for Knowledge Base (only within this module) ---
loaded_knowledge_bases = {}
normalized_service_names = {} # Stores user-friendly names mapped to actual service keys

# --- Configuration (Removed SERVICE_CONFIG, now dynamic) ---
DOCS_DIR = "docs" # Path relative to the main bot directory
# Base URL for the GitHub repository, where services READMEs are expected to live.
# The {service_name} will be inserted here dynamically for each README found.
GITHUB_REPO_BASE_URL_PATTERN = "https://github.ibm.com/nettools/{service_name}/blob/develop"


class KnowledgeBaseCore:
    def __init__(self, service_name, readme_path, base_github_url):
        self.service_name = service_name
        self.readme_path = readme_path
        self.base_github_url = base_github_url
        self.content = self._load_readme_content()
        self.sections = self._parse_sections()

    def _load_readme_content(self):
        if not os.path.exists(self.readme_path):
            raise FileNotFoundError(f"README file not found: {self.readme_path}")
        with open(self.readme_path, "r", encoding="utf-8") as f:
            return f.read()

    def _parse_sections(self):
        sections = defaultdict(str)
        # Regex to find H2 headings and capture content until next H1/H2 or end of file
        pattern = re.compile(r"(^##\s*(.*?)\s*$(.*?)(?=^#\s.*|^##\s.*|$))", re.MULTILINE | re.DOTALL)
        
        # Handle content before the first H2 as "overview"
        current_section = "overview"
        if self.content:
            first_h2_match = re.search(r"^##\s*.*$", self.content, re.MULTILINE)
            if first_h2_match:
                intro_content = self.content[:first_h2_match.start()].strip()
                if intro_content:
                    sections[current_section] = intro_content

            for match in pattern.finditer(self.content):
                full_match_content = match.group(0).strip()
                heading_title = match.group(2).strip().lower()
                
                # Normalize section titles for easier lookup
                if heading_title.endswith("s") and heading_title not in ["faqs", "metrics"]:
                    heading_title = heading_title[:-1]
                
                if heading_title == "faqs":
                    heading_title = "faq"
                
                sections[heading_title] = full_match_content
        return sections

    def _format_section_for_slack(self, section_title, section_content, github_link_suffix=""):
        # Generate GitHub anchor link. Use service-specific title for consistency.
        anchor_name = section_title.lower().replace(' ', '-')
        if anchor_name == "faqs":
             pass
        elif anchor_name.endswith("s") and anchor_name not in ["metrics"]:
             anchor_name = anchor_name[:-1]
        
        anchor_name = re.sub(r'[^\w-]', '', anchor_name)

        github_link = f"{self.base_github_url}/README.md#{quote(anchor_name)}"

        # Convert Markdown to Slack's mrkdwn format
        slack_formatted_content = section_content
        slack_formatted_content = re.sub(r'\[(.*?)\]\((.*?)\)', r'<\2|\1>', slack_formatted_content) # [text](link) -> <link|text>
        slack_formatted_content = re.sub(r'\*\*(.*?)\*\*', r'*\1*', slack_formatted_content) # **bold** -> *bold*
        slack_formatted_content = re.sub(r'__(.*?)__', r'*\1*', slack_formatted_content) # __bold__ -> *bold*
        slack_formatted_content = re.sub(r'```(.*?)```', r'`\1`', slack_formatted_content, flags=re.DOTALL) # Code blocks to inline code
        slack_formatted_content = re.sub(r'^##\s*', '', slack_formatted_content, flags=re.MULTILINE) # Remove H2 markdown
        slack_formatted_content = slack_formatted_content.strip()

        # Append the "Read full wiki" link, but ensure it's a new line and clear
        if github_link:
            link_text = f"{self.service_name.replace('-', ' ').title()} - {section_title.title()} Section"
            if github_link_suffix: # For cases like "Overview Section" vs "Full Wiki"
                link_text = f"{self.service_name.replace('-', ' ').title()} - {github_link_suffix} Section"

            slack_formatted_content += f"\n\n📖 _Read full wiki: <{github_link}|{link_text}>_"
        
        return slack_formatted_content

    def get_answer_blocks(self, query, user_id):
        query_lower = query.lower().strip()
        
        found_section_content = None
        section_key = None

        normalized_query = query_lower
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
                found_section_content = self.sections[key]
                section_key = key
                break
        
        blocks = []
        fallback_text = "I couldn't find information for your query."

        if found_section_content:
            fallback_text = f"Here's information on {section_key.title()} for {self.service_name.replace('-', ' ').title()}."
            
            # Use the "Service - Section Name" header as seen in the desired screenshot
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"✅ *{self.service_name.replace('-', ' ').title()} - {section_key.title()}*\n\n"
                            f"{self._format_section_for_slack(section_key, found_section_content, section_key.title())}"
                }
            })
        else:
            # Fallback to searching within content if no direct section match
            relevant_content = []
            for sec_title, content in self.sections.items():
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
                        f"🔍 *Found in {sec_title.title()} Section:*\n"
                        f"{self._format_section_for_slack(sec_title, snippet, sec_title.title())}"
                    )
            
            if relevant_content:
                fallback_text = f"I found some related information for '{query}' in {self.service_name.replace('-', ' ')}."
                blocks.append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"🧐 Here's what I found for '{query}' in *{self.service_name.replace('-', ' ').title()}*:\n\n" + "\n\n".join(relevant_content)
                    }
                })
            else:
                # If nothing found, provide the help blocks for the service
                blocks, fallback_text = self.get_help_blocks(user_id)
                blocks.insert(0, {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"😔 Sorry <@{user_id}>, I couldn't find specific information for '{query}' within *{self.service_name.replace('-', ' ').title()}*."
                    }
                })

        return blocks, fallback_text
    
    def get_help_blocks(self, user_id):
        fallback_text = f"Here's how I can help with {self.service_name.replace('-', ' ')}."
        
        full_wiki_url = f"{self.base_github_url}/README.md"
        
        # Initial message section for the help block
        initial_message_block = {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"👋 Hey <@{user_id}>! Here's what I can tell you about *{self.service_name.replace('-', ' ').title()}*:\n"
                        f"Click a button below for quick info or type `{self.service_name.replace('-', ' ')} <topic>`.\n\n"
                        f"To view the full wiki: <{full_wiki_url}|{self.service_name.replace('-', ' ').title()} Full Wiki>"
            }
        }
        
        # Actions block for buttons
        actions_block = {
            "type": "actions",
            "elements": []
        }

        # Add "Overview" button if content exists
        if "overview" in self.sections and self.sections["overview"].strip():
            actions_block["elements"].append({
                "type": "button",
                "text": {"type": "plain_text", "text": "Overview", "emoji": True},
                "value": "overview",
                "style": "primary", # <-- ADDED THIS LINE
                "action_id": f"{self.service_name}_topic_query_button_overview"
            })

        # Add buttons for other sections
        for section_key in sorted(self.sections.keys()):
            if section_key == "overview":
                continue 

            button_text = section_key.replace('_', ' ').title()
            
            if len(button_text) > 75:
                button_text = button_text[:72] + "..."

            actions_block["elements"].append({
                "type": "button",
                "text": {"type": "plain_text", "text": button_text, "emoji": True},
                "value": section_key,
                "style": "primary", # <-- ADDED THIS LINE
                "action_id": f"{self.service_name}_topic_query_button_{section_key.replace(' ', '_')}"
            })
            
        blocks = [initial_message_block]
        if actions_block["elements"]: # Only add actions block if there are buttons
            blocks.append(actions_block)

        return blocks, fallback_text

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
            
            # Dynamically construct the GitHub URL based on the service name
            base_github_url_for_kb = GITHUB_REPO_BASE_URL_PATTERN.format(service_name=service_name_key)
            
            # Populate normalized_service_names for fuzzy matching
            normalized_service_names[service_name_key] = service_name_key
            normalized_service_names[service_name_key.replace('-', ' ')] = service_name_key
            # Add specific aliases if needed (you can extend this with more complex aliases)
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
        # The first element is the blocks, the second is the fallback text.
        return [{"type": "section", "text": {"type": "mrkdwn", "text": f"Sorry, I don't have help information for service: {service_key.replace('-', ' ')}."}}], "Service not found."
    
    kb_instance = loaded_knowledge_bases[service_key]
    return kb_instance.get_help_blocks(user_id)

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

    for user_friendly_name, actual_service_key in normalized_service_names.items():
        if cleaned_text.lower().startswith(user_friendly_name):
            if len(cleaned_text.lower()) == len(user_friendly_name) or \
               (len(cleaned_text.lower()) > len(user_friendly_name) and cleaned_text.lower()[len(user_friendly_name)] == ' '):
                score = fuzz.token_set_ratio(user_friendly_name, cleaned_text.lower()[:len(user_friendly_name) + (1 if len(cleaned_text.lower()) > len(user_friendly_name) else 0)])
                if score > best_match_score and score >= 80:
                    best_match_score = score
                    best_match_length = len(user_friendly_name)
                    potential_service_key = actual_service_key
    
    if potential_service_key:
        detected_service_key = potential_service_key
        remaining_query = cleaned_text[best_match_length:].strip()
        logger.info(f"Detected service '{detected_service_key}' with remaining query: '{remaining_query}'")

        kb_instance = loaded_knowledge_bases[detected_service_key]
        
        if not remaining_query: 
            logger.info(f"Only service name '{detected_service_key}' provided. Showing help with buttons.")
            blocks, fallback_text = kb_instance.get_help_blocks(user_id=user_id)
            return True, blocks, fallback_text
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
