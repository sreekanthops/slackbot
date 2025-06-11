import re
import os
from collections import defaultdict
from urllib.parse import quote # For URL encoding

class KnowledgeBaseCore:
    def __init__(self, service_name, readme_path, base_github_url):
        self.service_name = service_name
        self.readme_path = readme_path
        self.base_github_url = base_github_url # e.g., https://github.ibm.com/nettools/log-alerts/blob/develop
        self.content = self._load_readme_content()
        self.sections = self._parse_sections()

    def _load_readme_content(self):
        """Loads the content of the README file."""
        if not os.path.exists(self.readme_path):
            raise FileNotFoundError(f"README file not found: {self.readme_path}")
        with open(self.readme_path, "r", encoding="utf-8") as f:
            return f.read()

    def _parse_sections(self):
        """Parses the README content into sections based on H2 headings."""
        sections = defaultdict(str)
        # Regex to find H2 headings and capture the content until the next H1/H2 or end of file
        pattern = re.compile(r"(^##\s*(.*?)\s*$(.*?)(?=^#\s.*|^##\s.*|$))", re.MULTILINE | re.DOTALL)
        
        current_section = "overview" # Default section before the first H2
        if self.content:
            # Handle content before the first H2
            first_h2_match = re.search(r"^##\s*.*$", self.content, re.MULTILINE)
            if first_h2_match:
                intro_content = self.content[:first_h2_match.start()].strip()
                if intro_content:
                    sections[current_section] = intro_content

            for match in pattern.finditer(self.content):
                full_match_content = match.group(0).strip()
                heading_title = match.group(2).strip().lower()
                
                # Normalize heading title for section keys
                if heading_title.endswith("s"): # Remove plural 's' if present for keying
                    heading_title = heading_title[:-1]
                
                # Further normalization (e.g., 'faq' instead of 'faqs')
                if heading_title == "faqs":
                    heading_title = "faq"
                
                sections[heading_title] = full_match_content
        return sections

    def _format_section_for_slack(self, section_title, section_content):
        """Formats a single section for Slack display, including a link to GitHub."""
        
        # Normalize section title for anchor link: lowercase, replace spaces with hyphens, remove non-alphanumeric except hyphen
        # Also remove 's' if it was a plural, for better anchor matching
        anchor_name = section_title.lower().replace(' ', '-')
        if anchor_name == "faqs": # Keep faqs as faqs for anchor, or whatever the exact anchor is in your README
             pass
        elif anchor_name.endswith("s"): # Remove plural 's' if not 'faqs'
             anchor_name = anchor_name[:-1]
        
        anchor_name = re.sub(r'[^\w-]', '', anchor_name) # Remove special characters

        # CORRECTED LINE: Use base_github_url and append the anchor
        # The base_github_url is expected to be like "https://github.ibm.com/nettools/service-name/blob/develop"
        # The README.md is usually implied or directly in the URL if it's the main README for the branch
        # For a specific section link, we append #anchor
        github_link = f"{self.base_github_url}/README.md#{quote(anchor_name)}"


        # Slack's mrkdwn doesn't support full Markdown, so we simplify
        slack_formatted_content = section_content
        # Replace Markdown links with Slack's format or just the URL
        slack_formatted_content = re.sub(r'\[(.*?)\]\((.*?)\)', r'<\2|\1>', slack_formatted_content)
        
        # Basic bolding
        slack_formatted_content = re.sub(r'\*\*(.*?)\*\*', r'*\1*', slack_formatted_content)
        slack_formatted_content = re.sub(r'__(.*?)__', r'*\1*', slack_formatted_content)
        
        # Remove extra hashes from headings for display
        slack_formatted_content = re.sub(r'^##\s*', '', slack_formatted_content, flags=re.MULTILINE)
        
        # Trim leading/trailing whitespace
        slack_formatted_content = slack_formatted_content.strip()

        # Append "Read more" link
        if github_link:
            slack_formatted_content += f"\n\n_Read full wiki: <{github_link}|{self.service_name.replace('-', ' ').title()} - {section_title.title()} Section>_"
        
        return slack_formatted_content

    def get_answer_blocks(self, query, user_id):
        """
        Attempts to find an answer for the query within the knowledge base sections.
        Returns Slack blocks, fallback text, and a color for the message.
        """
        query_lower = query.lower().strip()
        
        # Attempt to find a direct section match
        found_section_content = None
        section_key = None

        # Normalize query for matching against section keys
        normalized_query = query_lower
        if normalized_query.endswith("s"):
            normalized_query = normalized_query[:-1]
        if normalized_query == "faqs": # handle 'faqs' -> 'faq' for matching
            normalized_query = "faq"
        
        # Try exact match, then singular/plural variations
        for key in self.sections.keys():
            if normalized_query == key or \
               (key.endswith("s") and normalized_query == key[:-1]) or \
               (normalized_query == "faq" and key == "faqs") or \
               (key == "faq" and normalized_query == "faqs"): # Added explicit check for faq/faqs consistency
                found_section_content = self.sections[key]
                section_key = key
                break
        
        # If no direct section match, try to find relevant info from all sections
        # (This is a very basic keyword search, can be improved with NLP/embedding)
        if not found_section_content:
            relevant_content = []
            for sec_title, content in self.sections.items():
                # Perform a basic keyword search within the section content
                # Use word boundaries to avoid partial word matches (e.g., 'alert' not matching 'alerting')
                if re.search(r'\b' + re.escape(query_lower) + r'\b', content.lower()):
                    # Extract first 200 chars or so to give context
                    summary_start_index = content.lower().find(query_lower)
                    summary_content = content[summary_start_index:] if summary_start_index != -1 else content
                    summary_content = summary_content[:300] + "..." if len(summary_content) > 300 else summary_content
                    relevant_content.append(f"*Found in {sec_title.title()} Section:*\n{self._format_section_for_slack(sec_title, summary_content)}")
            
            if relevant_content:
                fallback_text = f"I found some related information for '{query}' in {self.service_name.replace('-', ' ')}."
                slack_content = "\n\n".join(relevant_content)
                blocks = [
                    {
                        "type": "section",
                        "text": {
                            "type": "mrkdwn",
                            "text": f"🔍 Here's what I found for '{query}' in *{self.service_name.replace('-', ' ').title()}*:\n\n{slack_content}"
                        }
                    }
                ]
                return blocks, fallback_text, "#FFD700" # Yellow for partial success
        
        if found_section_content:
            # If the query was general (like just service name, or "service help"), show help with buttons
            # This is now handled by the main.py logic for initial entry.
            # If a direct section query was made (e.g., "log alerts alerts"), provide the answer
            fallback_text = f"Here's information on {section_key} for {self.service_name.replace('-', ' ')}."
            slack_content = self._format_section_for_slack(section_key, found_section_content)
            
            blocks = [
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"📚 *{self.service_name.replace('-', ' ').title()} - {section_key.title()}*\n\n{slack_content}"
                    }
                }
            ]
            return blocks, fallback_text, "#36a64f" # Green color for success
        
        # If no specific answer found and no relevant content, provide the help message with buttons
        return self.get_help_blocks(user_id)


    def get_help_blocks(self, user_id):
        """
        Generates Slack blocks for the service's help message,
        including dynamic buttons for available topics (H2 sections).
        """
        fallback_text = f"Here's how I can help with {self.service_name.replace('-', ' ')}."
        
        # CORRECTED: Full wiki link now points to the base_github_url + /README.md
        full_wiki_url = f"{self.base_github_url}/README.md"

        blocks = [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"👋 Hey <@{user_id}>! Here's what I can tell you about *{self.service_name.replace('-', ' ').title()}*:\n"
                            f"Click a button below for quick info or type `{self.service_name.replace('-', ' ')} <topic>`.\n\n"
                            f"To view the full wiki: <{full_wiki_url}|{self.service_name.replace('-', ' ').title()} Full Wiki>"
                }
            },
            {
                "type": "actions",
                "elements": []
            }
        ]

        # Add a button for "Overview" if it exists and has content
        if "overview" in self.sections and self.sections["overview"].strip():
            blocks[1]["elements"].append({
                "type": "button",
                "text": {"type": "plain_text", "text": "Overview", "emoji": True},
                "value": "overview",
                "action_id": f"{self.service_name}_topic_query_button_overview"
            })

        # Dynamically create buttons for each significant H2 section
        # Exclude 'overview' as it's handled above if present
        # Sort keys to ensure consistent order
        for section_key in sorted(self.sections.keys()):
            if section_key == "overview":
                continue 

            button_text = section_key.replace('_', ' ').title()
            
            if len(button_text) > 75: # Slack button text limit
                button_text = button_text[:72] + "..."

            blocks[1]["elements"].append({
                "type": "button",
                "text": {"type": "plain_text", "text": button_text, "emoji": True},
                "value": section_key, # Use the original section key as the value
                "action_id": f"{self.service_name}_topic_query_button_{section_key.replace(' ', '_')}"
            })
            
        # If no buttons were added (e.g., no sections found apart from empty overview),
        # remove the actions block to avoid an empty block in Slack
        if not blocks[1]["elements"]:
            blocks.pop(1)

        return blocks, fallback_text, "#007bff" # Blue color for help

    def process_button_query_blocks(self, selected_query, user_id):
        """
        Processes a query coming from a button click.
        Delegates to get_answer_blocks as the logic is similar.
        """
        return self.get_answer_blocks(selected_query, user_id)
