import os
import re

# --- Constants ---
LOG_ALERTS_WIKI_BASE_URL = "[https://github.ibm.com/nettools/log-alerts/blob/develop/README.md](https://github.ibm.com/nettools/log-alerts/blob/develop/README.md)"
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
                "text": f"Hey <@{user_id}>! 👋 I'm your **Log Alerts** info bot. 📚 Pick a topic below to get details:"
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
    return blocks, fallback_text

def get_log_alerts_answer_text(query, user_id, knowledge_base_instance):
    """
    Processes a text-based log-alerts query and returns the formatted response.
    """
    answer = knowledge_base_instance.get_answer_for_query(query)

    if answer:
        # REMOVED outer triple backticks. Slack will now interpret Markdown within 'answer'.
        if len(answer) > 3500: # Slack's message character limit is 4000, 3500 for safety
            answer = answer[:3500] + "...\n\n_Answer truncated. See full README._"
        return (
            f"Here's what I found for '{query}', <@{user_id}>: \n\n"
            f"{answer}\n\n" # Content is inserted directly
            f"Hope this helps! 😊"
        )
    else:
        available_topics_list = ", ".join([f"`{title}`" for title in knowledge_base_instance.section_titles])
        return (
            f"Hmm, <@{user_id}>, I couldn't find info for '{query}'. 🤔 Maybe try rephrasing or pick from these topics: {available_topics_list}. \n\n"
            f"Or see the full docs here: 📚 <{LOG_ALERTS_WIKI_BASE_URL}|Log Alerts README on GitHub>\n\n"
            f"Let's try again! ✨"
        )

def process_log_alerts_button_query(selected_query, user_id, knowledge_base_instance):
    """
    Processes a log-alerts query initiated by a button click and returns the formatted response.
    """
    answer = knowledge_base_instance.get_answer_for_query(selected_query)

    if answer:
        # REMOVED outer triple backticks. Slack will now interpret Markdown within 'answer'.
        if len(answer) > 3500:
            answer = answer[:3500] + "...\n\n_Answer truncated. See full README._"
        return (
            f"Here's what I found for '{selected_query}', <@{user_id}>: \n\n"
            f"{answer}\n\n" # Content is inserted directly
            f"Hope this helps! 😊"
        )
    else:
        available_topics_list = ", ".join([f"`{title}`" for title in knowledge_base_instance.section_titles])
        return (
            f"Hmm, <@{user_id}>, I couldn't find info for '{selected_query}'. 🤔\n"
            f"Maybe try rephrasing or pick from these topics: {available_topics_list}. \n"
            f"🔗 <{LOG_ALERTS_WIKI_BASE_URL}|Log Alerts README>\n\n"
            f"Let's try again! ✨"
        )
