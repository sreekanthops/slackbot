import os
import re

# --- Constants ---
LOG_ALERTS_WIKI_BASE_URL = "https://github.ibm.com/nettools/log-alerts/blob/develop/README.md"
LOG_ALERTS_BUTTON_ACTION_ID_BASE = "log_alerts_topic_query_button"

# --- Helper function to slugify text ---
def slugify(text):
    """
    Converts text into a URL-friendly slug.
    """
    text = text.lower()
    text = re.sub(r'[^a-z0-9\s-]', '', text)
    text = re.sub(r'[\s-]+', '-', text).strip('-')
    return text

class LogAlertsKnowledgeBase:
    def __init__(self, readme_path):
        self.readme_path = readme_path
        self.section_titles = []
        self._load_section_titles()

    def _load_section_titles(self):
        """
        Loads only the section titles from the README, without their content.
        Content will be fetched on demand by get_answer_for_query.
        """
        if not os.path.exists(self.readme_path):
            print(f"Error: README file not found at {self.readme_path}")
            return

        with open(self.readme_path, "r", encoding="utf-8") as f:
            content = f.read()

        headings = re.findall(r"^(#+)\s*(.*)", content, re.MULTILINE)
        
        for _, heading_text in headings:
            self.section_titles.append(heading_text.strip())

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

# --- Functions for log_alerts responses ---

def get_log_alerts_help_blocks(user_id, section_titles):
    """
    Generates the Block Kit message for log-alerts help with interactive buttons.
    Returns: (blocks, fallback_text, attachment_color)
    """
    topic_buttons = []
    for title in section_titles:
        unique_action_id = f"{LOG_ALERTS_BUTTON_ACTION_ID_BASE}_{slugify(title)}"
        topic_buttons.append(
            {
                "type": "button",
                "text": {"type": "plain_text", "text": title, "emoji": True},
                "style": "primary",
                "value": title,
                "action_id": unique_action_id
            }
        )

    blocks = [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                # Bolded "Nettools Log Alerts info bot"
                "text": f"Hey <@{user_id}>! 👋 I'm your *Nettools Log Alerts info bot*. 📚 Pick a topic below to get details:"
            }
        },
        {
            "type": "actions",
            "block_id": "log_alerts_topic_buttons_block",
            "elements": topic_buttons
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"Want more? Check out the full wiki: 🔗 <{LOG_ALERTS_WIKI_BASE_URL}|Log Alerts README on GitHub>"
                }
            ]
        }
    ]
    fallback_text = "Log Alerts Help: Choose a topic or visit the wiki."
    attachment_color = "#3AA3E3"  # Blue for general info/help
    return blocks, fallback_text, attachment_color

def get_log_alerts_answer_blocks(query, user_id, knowledge_base_instance):
    """
    Processes a log-alerts query and returns Block Kit for the formatted response.
    Returns: (blocks, fallback_text, attachment_color)
    """
    answer = knowledge_base_instance.get_answer_for_query(query)
    
    response_text_mrkdwn = "" 
    fallback_text = "" 
    attachment_color = ""

    if answer:
        if len(answer) > 3500: # Slack's message character limit is 4000, 3500 for safety
            answer = answer[:3500] + "...\n\n_Answer truncated. See full README._"
        
        response_text_mrkdwn = (
            # Extra \n added here for the separate line
            f"*Here's what I found for _'{query}'_, <@{user_id}>:*\n\n"
            f"{answer}\n\n"
            f"Hope this helps! 😊"
        )
        fallback_text = f"Answer for '{query}': {answer[:100]}..." 
        attachment_color = "#36a64f"  # Green for success

    else:
        available_topics_list = ", ".join([f"`{title}`" for title in knowledge_base_instance.section_titles])
        response_text_mrkdwn = (
            # Extra \n added here for the separate line
            f"*Hmm, <@{user_id}>, I couldn't find info for _'{query}'_. 🤔*\n\n"
            f"Maybe try rephrasing or pick from these topics: {available_topics_list}. \n"
            f"Or see the full docs here: 📚 <{LOG_ALERTS_WIKI_BASE_URL}|Log Alerts README on GitHub>\n\n"
            f"Let's try again! ✨"
        )
        fallback_text = f"No info found for '{query}'. Available topics: {available_topics_list}." 
        attachment_color = "#FFA500" # Orange for warning/not found

    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": response_text_mrkdwn}}
    ], fallback_text, attachment_color

def process_log_alerts_button_query_blocks(selected_query, user_id, knowledge_base_instance):
    """
    Processes a log-alerts query initiated by a button click and returns Block Kit for the formatted response.
    Returns: (blocks, fallback_text, attachment_color)
    """
    # This directly calls get_log_alerts_answer_blocks as it handles both success/fail logic
    return get_log_alerts_answer_blocks(selected_query, user_id, knowledge_base_instance)
