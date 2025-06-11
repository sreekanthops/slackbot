import os
import re

# --- Helper function to slugify text ---
def slugify(text):
    """
    Converts text into a URL-friendly slug.
    Ensures the slug is not empty.
    """
    text = text.lower()
    text = re.sub(r'[^a-z0-9\s-]', '', text)
    slug = re.sub(r'[\s-]+', '-', text).strip('-')
    return slug if slug else "untitled-section" 

class KnowledgeBaseCore:
    def __init__(self, service_name, readme_path, wiki_full_url):
        self.service_name = service_name
        self.readme_path = readme_path
        self.wiki_full_url = wiki_full_url 
        self.section_titles = []
        self._load_section_titles()

        self.button_action_id_base = f"{service_name}_topic_query_button"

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
        
        for _, heading_text in headings:
            stripped_title = heading_text.strip()
            if stripped_title:
                self.section_titles.append(stripped_title)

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

    def _get_display_service_name(self):
        """
        Helper to get the user-friendly display name for the service.
        Applies 'Self-Monitoring' logic if 'sm' is found in the service name.
        """
        display_name = self.service_name.replace('-', ' ').title()
        
        # Check if the original service_name contains 'sm' as a distinct word part
        # (case-insensitive search for 'sm' in the original service_name)
        if re.search(r'\bsm\b', self.service_name, re.IGNORECASE):
            # If found, replace 'Sm' (capitalized by .title()) with 'Self-Monitoring'
            # \b ensures it matches 'Sm' as a whole word part (e.g., prevents "Smoke" -> "Self-Monitoringoke")
            display_name = re.sub(r'\bSm\b', 'Self-Monitoring', display_name)
            
        return display_name

    def get_help_blocks(self, user_id):
        """
        Generates the Block Kit message for a service's help with interactive buttons.
        Returns: (blocks, fallback_text, attachment_color)
        """
        topic_buttons = []
        for title in self.section_titles:
            unique_action_id = f"{self.button_action_id_base}_{slugify(title)}" 
            topic_buttons.append(
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": title, "emoji": True},
                    "style": "primary",
                    "value": title, 
                    "action_id": unique_action_id
                }
            )

        # Truncate buttons if there are too many (Slack limit is 25 elements per actions block)
        if len(topic_buttons) > 25:
            topic_buttons = topic_buttons[:24] 
            topic_buttons.append(
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "More Topics...", "emoji": True},
                    "style": "danger",
                    "value": "more_topics", 
                    "action_id": f"{self.button_action_id_base}_more_topics"
                }
            )

        display_service_name = self._get_display_service_name()

        blocks = [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"Hey <@{user_id}>! 👋 I'm your *{display_service_name}* info bot. 📊 Pick a topic below for details:"
                }
            },
            {
                "type": "actions",
                "block_id": f"{self.service_name}_topic_buttons_block",
                "elements": topic_buttons
            },
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"For more or relevant word check full wiki: 🔗 <{self.wiki_full_url}|{display_service_name} Wiki>"
                    }
                ]
            }
        ]
        fallback_text = f"{display_service_name} Help: Choose a topic or visit the wiki."
        
        colors = {
            "log-alerts": "#3AA3E3",
            "metrics-alerts-sm": "#6A1B9A" # Color mapping remains specific to the service_name key
        }
        attachment_color = colors.get(self.service_name, "#CCCCCC") 

        return blocks, fallback_text, attachment_color

    def get_answer_blocks(self, query, user_id):
        """
        Processes a query and returns Block Kit for the formatted response.
        Returns: (blocks, fallback_text, attachment_color)
        """
        answer = self.get_answer_for_query(query)
        
        response_text_mrkdwn = "" 
        fallback_text = "" 
        attachment_color = ""

        if answer:
            if len(answer) > 3500:
                answer = answer[:3500] + "...\n\n_Answer truncated. See full README._"
            
            response_text_mrkdwn = (
                f"*Here's what I found for _'{query}'_, <@{user_id}>:*\n\n"
                f"{answer}\n\n"
                f"Hope this helps! 😊"
            )
            fallback_text = f"Answer for '{query}': {answer[:100]}..." 
            attachment_color = "#36a64f"

        else:
            available_topics_list = ", ".join([f"`{title}`" for title in self.section_titles])
            display_service_name = self._get_display_service_name()
            response_text_mrkdwn = (
                f"*Hmm, <@{user_id}>, I couldn't find info for _'{query}'_. 🤔*\n\n"
                f"Maybe try rephrasing or pick from these topics: {available_topics_list}. \n"
                f"For more or relevant word check full wiki: 📚 <{self.wiki_full_url}|{display_service_name} Wiki>\n\n"
                f"Let's try again! ✨"
            )
            fallback_text = f"No info found for '{query}'. Available topics: {available_topics_list}." 
            attachment_color = "#FFA500"

        return [
            {"type": "section", "text": {"type": "mrkdwn", "text": response_text_mrkdwn}}
        ], fallback_text, attachment_color

    def process_button_query_blocks(self, selected_query, user_id):
        """
        Processes a query initiated by a button click and returns Block Kit for the formatted response.
        """
        return self.get_answer_blocks(selected_query, user_id)
