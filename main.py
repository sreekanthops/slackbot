import os
import re
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Import your knowledge base manager
from services.knowledge_base_core import KnowledgeBaseCore

# Import the reminder module from its new location
from services.reminders import reminder # <--- UPDATED IMPORT PATH

# Initializes your app with your bot token and socket mode handler
app = App(token=os.environ.get("SLACK_BOT_TOKEN"))

# --- Initialize Knowledge Base Manager ---
# You'll need to define where your READMEs are and your wiki base URL
# For example:
DOCS_DIRECTORY = "docs"
WIKI_BASE_URL = "https://your.company.wiki/display/PROJECT/Service+READMES"

# In a real application, you might dynamically load these or have a config.
# For demonstration, we'll assume a few services based on previous context.
# You can extend this dictionary for all your services.
SERVICE_README_MAPPING = {
    "log-alerts": "log-alerts.md",
    "metrics-alerts-sm": "metrics-alerts-sm.md",
    # Add more services as needed, e.g., "vun-ticket": "vun-ticket.md" if you create such a file
    "vun-ticket": "vun-ticket.md" # Assuming a new markdown file for vun tickets
}

# Dictionary to hold initialized KnowledgeBaseCore instances
service_knowledge_bases = {}
for service_name, readme_file in SERVICE_README_MAPPING.items():
    readme_path = os.path.join(DOCS_DIRECTORY, readme_file)
    wiki_full_url = f"{WIKI_BASE_URL}/{readme_file.replace('.md', '').replace('-', '+')}" # Example wiki URL formatting
    service_knowledge_bases[service_name] = KnowledgeBaseCore(service_name, readme_path, wiki_full_url)


# --- Initialize Reminder System ---
reminder.initialize_reminder_system(app)

# --- Slack Event Handlers ---

# Handler for direct mentions of the bot or messages starting with 'remind'
@app.message(re.compile(r"^(remind|@nettools_bot remind)", re.IGNORECASE))
def handle_reminder_message(message, say):
    user_id = message["user"]
    channel_id = message["channel"]
    text = message["text"]

    # Extract text after bot mention or 'remind' keyword
    # This also handles cases where 'remind' is the first word without a direct mention
    text_after_mention = re.sub(r"^(remind|@nettools_bot remind)\s*", "", text, flags=re.IGNORECASE).strip()
    
    # Call the reminder handler from the reminder module
    reminder.handle_reminder_command(text_after_mention, user_id, channel_id, say)


# Handler for general help command
@app.message(re.compile(r"^(help)$", re.IGNORECASE))
def show_general_help(message, say):
    user_id = message["user"]
    say(f"Hi <@{user_id}>! I'm your NetTools bot. I can help with:\n"
        f"• *Service Information*: Type `help <service-name>` (e.g., `help log-alerts`)\n"
        f"• *Reminders*: Type `remind help` for all reminder commands.\n"
        f"• *Direct questions*: Just ask me directly about a service if you're in its dedicated channel, or mention me.")

# Handler for specific service help (e.g., "help log-alerts")
@app.message(re.compile(r"^(help)\s+([\w-]+)$", re.IGNORECASE))
def show_service_help(message, say):
    user_id = message["user"]
    match = re.match(r"^(help)\s+([\w-]+)$", message["text"], re.IGNORECASE)
    if match:
        service_name_query = match.group(2).lower()
        
        kb_core = service_knowledge_bases.get(service_name_query)
        if kb_core:
            blocks, fallback_text, attachment_color = kb_core.get_help_blocks(user_id)
            say(blocks=blocks, text=fallback_text) # Fallback text for notifications
        else:
            available_services = ", ".join([f"`{s}`" for s in service_knowledge_bases.keys()])
            say(f"Sorry <@{user_id}>, I don't have information for service `{service_name_query}`. "
                f"Available services are: {available_services}.")

# Handler for button clicks from service help blocks
@app.action(re.compile(r"^[\w-]+_topic_query_button_.*$"))
def handle_service_topic_button(ack, body, say):
    ack()
    user_id = body["user"]["id"]
    button_value = body["actions"][0]["value"]
    action_id = body["actions"][0]["action_id"]

    # Extract service name from action_id prefix (e.g., "log-alerts_topic_query_button_...")
    service_name_from_action_id = action_id.split('_topic_query_button_')[0]

    kb_core = service_knowledge_bases.get(service_name_from_action_id)

    if kb_core and button_value != "more_topics": # Handle actual topic queries
        blocks, fallback_text, attachment_color = kb_core.process_button_query_blocks(button_value, user_id)
        say(blocks=blocks, text=fallback_text)
    elif button_value == "more_topics":
        say(f"Please visit the full wiki for more topics: <{kb_core.wiki_full_url}|{kb_core._get_display_service_name()} Wiki>")
    else:
        say("An error occurred or the service was not found for this button action.")


# --- Main execution ---
if __name__ == "__main__":
    # Ensure the 'docs' directory exists
    if not os.path.exists(DOCS_DIRECTORY):
        os.makedirs(DOCS_DIRECTORY)
        print(f"Created '{DOCS_DIRECTORY}' directory.")
    
    # Create dummy READMEs if they don't exist for initial setup
    for service_name, readme_file in SERVICE_README_MAPPING.items():
        readme_path = os.path.join(DOCS_DIRECTORY, readme_file)
        if not os.path.exists(readme_path):
            with open(readme_path, "w") as f:
                f.write(f"# {service_name.replace('-', ' ').title()} Overview\n\nThis is a dummy README for {service_name}.\n\n## Alerts\nDetails about alerts for {service_name}.\n\n## Metrics\nDetails about metrics for {service_name}.\n\n## Troubleshooting\nCommon troubleshooting steps for {service_name}.\n\n## FAQs\nFrequently asked questions about {service_name}.")
            print(f"Created dummy README for: {service_name}")

    print("⚡️ Bolt app is running!")
    SocketModeHandler(app, os.environ.get("SLACK_APP_TOKEN")).start()
