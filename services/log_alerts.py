import markdown
from bs4 import BeautifulSoup
from fuzzywuzzy import fuzz
import re
import os # Import os for path handling

class LogAlertsKnowledgeBase:
    def __init__(self, readme_file_path): # Constructor now takes the path
        self.readme_file_path = readme_file_path
        self.readme_content = self._load_readme_content()
        if self.readme_content:
            self.sections = self._parse_readme_into_sections()
            self.section_titles = list(self.sections.keys())
        else:
            self.sections = {}
            self.section_titles = []
            # Print to stderr for errors, stdout for warnings
            print(f"Warning: Could not load README content from {readme_file_path}. Log-alerts knowledge base will be empty.", file=os.sys.stderr)


    def _load_readme_content(self):
        """Loads the content of the README.md file."""
        try:
            with open(self.readme_file_path, 'r', encoding='utf-8') as f:
                return f.read()
        except FileNotFoundError:
            print(f"Error: README file not found at {self.readme_file_path}", file=os.sys.stderr)
            return None
        except Exception as e:
            print(f"Error reading README file at {self.readme_file_path}: {e}", file=os.sys.stderr)
            return None

    def _parse_readme_into_sections(self):
        """
        Parses the Markdown README content into a dictionary where keys are
        section titles and values are their content. Handles both '#' and '=====' headings.
        """
        sections = {}
        # Start with a default section for content before the first heading
        current_section_title = "Introduction"
        current_section_content = []

        html = markdown.markdown(self.readme_content)
        soup = BeautifulSoup(html, 'html.parser')

        elements = list(soup.children)
        i = 0
        while i < len(elements):
            element = elements[i]

            if element.name in ['h1', 'h2']:
                if current_section_content:
                    sections[current_section_title.strip()] = "\n".join(current_section_content).strip()

                current_section_title = element.get_text().strip()
                current_section_content = []
            else:
                content_text = str(element)

                if element.name == 'pre' and element.code:
                    current_section_content.append(f"```\n{element.code.get_text().strip()}\n```")
                else:
                    cleaned_text = BeautifulSoup(content_text, 'html.parser').get_text().strip()
                    if cleaned_text:
                        current_section_content.append(cleaned_text)
            i += 1

        if current_section_content:
            sections[current_section_title.strip()] = "\n".join(current_section_content).strip()

        cleaned_sections = {}
        for title, content in sections.items():
            content = re.sub(r'^-+\s*$', '', content, flags=re.MULTILINE).strip()
            content = re.sub(r'\n{3,}', '\n\n', content).strip()
            cleaned_sections[title] = content

        return cleaned_sections

    def get_answer_for_query(self, query, threshold=70):
        """
        Finds the most relevant section in the README based on the query using fuzzy matching.
        Returns the section content if a good match is found, otherwise None.
        """
        if not self.sections:
            return "The log-alerts documentation could not be loaded. Please check the README file path and content."

        best_match_score = 0
        best_match_title = None

        for title in self.section_titles:
            if query.lower() == title.lower():
                return self.sections[title]

        for title in self.section_titles:
            score = fuzz.ratio(query.lower(), title.lower())
            if score > best_match_score:
                best_match_score = score
                best_match_title = title

        if best_match_score >= threshold and best_match_title:
            return self.sections[best_match_title]
        else:
            if "docker" in query.lower() or "container" in query.lower():
                if "Running docker container" in self.sections:
                    return self.sections["Running docker container"]
            if "alert configuration" in query.lower() or "kapacitor.conf" in query.lower():
                if "Important Configuration Information" in self.sections:
                    return self.sections["Important Configuration Information"]

            return None

# Do NOT initialize log_alerts_kb_instance here. It's done in main.py now.
# This file defines the class, main.py creates an instance of it.
