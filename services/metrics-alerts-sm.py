import os
import re

# --- Constants for Metrics Alerts Self Monitoring ---
METRICS_ALERTS_SM_WIKI_BASE_URL = "https://github.ibm.com/nettools/metrics-alerts-self-monitoring/blob/develop/README.md"
METRICS_ALERTS_SM_BUTTON_ACTION_ID_BASE = "metrics_alerts_sm_topic_query_button"

# --- Helper function to slugify text (re-used) ---
def slugify(text):
    """
    Converts text into a URL-friendly slug.
    Ensures the slug is not empty.
    """
    text = text.lower()
    text = re.sub(r'[^a-z0-9\s-]', '', text)
    slug = re.sub(r'[\s-]+', '-', text).strip('-')
    # Ensure slug is never empty
    return slug if slug else "untitled-section" 

class MetricsAlertsSmKnowledgeBase:
    def __init__(self, readme_path):
        self.readme_path = readme_path
        self.section_titles = []
        self._load_section_titles()

    def _load_section_titles(self):
        """
        Loads only the section titles from the README, without their content.
        Filters out empty titles.
        """
        if not os.path.exists(self.readme_path):
            print(f"Error: README file not found at {self.readme_path}")
            return

        with open(self.readme_path, "r", encoding="utf-8") as f:
            content = f.read()

        headings = re.findall(r"^(#+)\s*(.*)", content, re.MULTILINE)
        
        # --- DEBUG PRINT ---
        print(f"\n--- DEBUG: Loading Metrics Alerts SM Section Titles from {self.readme_path} ---")
        # --- END DEBUG ---
        for _, heading_text in headings:
            stripped_title = heading_text.strip()
            if stripped_title:
                self.section_titles.append(stripped_title)
                # --- DEBUG PRINT ---
                print(f"DEBUG: Added Section Title: '{stripped_title}'")
                # --- END DEBUG ---
            else:
                # --- DEBUG PRINT ---
                print(f"DEBUG: Skipped Empty Section Title (Raw: '{heading_text}')")
                # --- END DEBUG ---
        # --- DEBUG PRINT ---
        print(f"DEBUG: Final Metrics Alerts SM Section Titles: {self.section_titles}")
        print(f"--- END DEBUG ---")
        # --- END DEBUG ---


    def get_answer_for_query(self, query):
        """
        Retrieves the full content for a given section query from the README.
        """
        if not os.path.exists(self.readme_path):
            print(f"Error: README file not found at {self.readme_path}")
            return None

        with open(self.readme_path, "r", encoding="utf-8") as f:
            full_readme_content = f.read()
        
        escaped_query = re.escape(query.strip())

        pattern = re.compile(
            rf"(?:^#+\s*{escaped_query}\s*[\r\n]+)([\s\S]*?)(?=^#+\s*|\Z)",
            re.MULTILINE | re.DOTALL
        )
        
        match = pattern.search(full_readme_content)

        if match:
            section_content = match.group(1).strip()
            return section_content
        else:
            return None

# --- Functions for metrics_alerts_sm responses ---

def get_metrics_alerts_sm_help_blocks(user_id, section_titles):
    """
    Generates the Block Kit message for metrics-alerts-self-monitoring help with interactive buttons.
    Returns: (blocks, fallback_text, attachment_color)
    """
    topic_buttons = []
    for title in section_titles:
        unique_action_id = f"{METRICS_ALERTS_SM_BUTTON_ACTION_ID_BASE}_{slugify(title)}"
        topic_buttons.append(
            {
                "type": "button",
                "text": {"type": "plain_text", "text": title, "emoji": True},
                "style": "primary",
                "value": title,
                "action_id": unique_action_id
            }
        )
    # --- DEBUG PRINT ---
    print(f"\n--- DEBUG: Metrics Alerts SM Help Blocks (first 5 elements): ---")
    for i, button in enumerate(topic_buttons[:5]):
        print(f"DEBUG: Button {i}: Text='{button['text']['text']}', Value='{button['value']}', ActionID='{button['action_id']}'")
    if len(topic_buttons) > 5:
        print(f"DEBUG: ... {len(topic_buttons) - 5} more buttons ...")
    print(f"--- END DEBUG ---")
    # --- END DEBUG ---

    blocks = [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"Hey <@{user_id}>! 👋 I'm your *Metrics Alerts Self-Monitoring* info bot. 📊 Pick a topic below for details:"
            }
        },
        {
            "type": "actions",
            "block_id": "metrics_alerts_sm_topic_buttons_block",
            "elements": topic_buttons
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"Want more? Check out the full wiki: 🔗 <{METRICS_ALERTS_SM_WIKI_BASE_URL}|Metrics Alerts SM README on GitHub>"
                }
            ]
        }
    ]
    fallback_text = "Metrics Alerts Self-Monitoring Help: Choose a topic or visit the wiki."
    attachment_color = "#6A1B9A"
    return blocks, fallback_text, attachment_color

def get_metrics_alerts_sm_answer_blocks(query, user_id, knowledge_base_instance):
    """
    Processes a metrics-alerts-self-monitoring query and returns Block Kit for the formatted response.
    Returns: (blocks, fallback_text, attachment_color)
    """
    answer = knowledge_base_instance.get_answer_for_query(query)
    
    response_text_mrkdwn = "" 
    fallback_text = "" 
    attachment_color = ""

    if answer:
        if len(answer) > 3500:
            answer = answer[:3500] + "...\n\n_Answer truncated. See full README._"
        
        response_text_mrkdwn = (
            f"*Here's what I found for _'{query}'_, <@{user_id}>:*\n\n"
            f"``````\n{answer}\n``````\n\n" # Uses 6 backticks for the outer code block
            f"Hope this helps! 📈"
        )
        # --- DEBUG PRINT ---
        print(f"\n--- DEBUG: Metrics Alerts SM Answer Block ---")
        print(f"DEBUG: Original Answer (first 200 chars): '{answer[:200]}...'")
        print(f"DEBUG: Constructed response_text_mrkdwn (first 500 chars): '{response_text_mrkdwn[:500]}...'")
        print(f"DEBUG: Full response_text_mrkdwn length: {len(response_text_mrkdwn)}")
        print(f"--- END DEBUG ---")
        # --- END DEBUG ---

        fallback_text = f"Answer for '{query}': {answer[:100]}..." 
        attachment_color = "#36a64f"

    else:
        available_topics_list = ", ".join([f"`{title}`" for title in knowledge_base_instance.section_titles])
        response_text_mrkdwn = (
            f"*Hmm, <@{user_id}>, I couldn't find info for _'{query}'_. 🤔*\n\n"
            f"Maybe try rephrasing or pick from these topics: {available_topics_list}. \n"
            f"Or see the full docs here: 📚 <{METRICS_ALERTS_SM_WIKI_BASE_URL}|Metrics Alerts SM README on GitHub>\n\n"
            f"Let's try again! ✨"
        )
        # --- DEBUG PRINT ---
        print(f"\n--- DEBUG: Metrics Alerts SM Not Found Block ---")
        print(f"DEBUG: Constructed response_text_mrkdwn (first 500 chars): '{response_text_mrkdwn[:500]}...'")
        print(f"DEBUG: Full response_text_mrkdwn length: {len(response_text_mrkdwn)}")
        print(f"--- END DEBUG ---")
        # --- END DEBUG ---

        fallback_text = f"No info found for '{query}'. Available topics: {available_topics_list}." 
        attachment_color = "#FFA500"

    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": response_text_mrkdwn}}
    ], fallback_text, attachment_color

def process_metrics_alerts_sm_button_query_blocks(selected_query, user_id, knowledge_base_instance):
    """
    Processes a metrics-alerts-self-monitoring query initiated by a button click and returns Block Kit for the formatted response.
    Returns: (blocks, fallback_text, attachment_color)
    """
    return get_metrics_alerts_sm_answer_blocks(selected_query, user_id, knowledge_base_instance)
