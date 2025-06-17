# 🤖 NetTools Bot ✨

## 🌟 Overview

The NetTools Helper Bot is an intelligent Slack bot designed to be your go-to source for documentation and information on various NetTools services. It centralizes knowledge from your existing Markdown README files, transforming complex wikis into easily accessible, interactive content right within Slack.

## 💡 Key Features

* 🚀 **Effortless Service Discovery:** Automatically loads and indexes documentation from Markdown (`.md`) files in your `docs/` directory.
* ✨ **Intuitive Interactive Help:** Presents available services and their core sections as clickable Slack buttons for quick navigation.
* 💬 **Smart Contextual Answers:** Responds to specific queries about a service's topics (e.g., `log alerts deployment`).
* 🎯 **Intelligent Fuzzy Matching:** Understands common variations and misspellings for service names and topics, making queries more forgiving.
* 🔗 **Seamless Wiki Integration:** Provides direct links to the relevant sections in the full GitHub wiki for deeper dives when more detail is needed.
* 💻 **Clean Code Formatting:** Renders multi-line code blocks beautifully within Slack messages, preserving readability.

## ✅ Why Use This Bot? (Advantages)

The NetTools Helper Bot brings numerous advantages to your team's workflow and knowledge management:

* ✅ **Centralized Knowledge:** Get the purpose, configurations, deployment steps, troubleshooting guides, and everything else related to any service from one single bot. This eliminates the need to jump between multiple wikis, GitHub repositories, or internal documents.
* ✅ **No More Tagging Hassle for Quick Queries:** For rapid access to information, simply type your query (e.g., `log alerts errors`) directly in the designated channel. No need to explicitly tag the bot every time!
* ✅ **Instant Information Retrieval:** Rapidly access precise information with clickable buttons or concise queries, significantly saving valuable time previously spent searching.
* ✅ **Empowerment through Self-Service:** Reduces dependency on subject matter experts for common questions, allowing team members to independently find answers and solve problems.
* ✅ **Future-Ready & Extensible:** Designed for easy expansion with new features and integrations, such as setting reminders (a potential future enhancement).

## 🚀 Setup and Installation

Follow these steps to get the NetTools Helper Bot up and running in your Slack workspace.

### 1. ⚙️ Prerequisites

* Python 3.8+
* `pip` (Python package installer)
* `python3 -m venv .`
* `source bin/activate`
* `pip install slack_bolt google-generativeai google-cloud-aiplatform requests beautifulsoup4 aiohttp pytz fuzzywuzzy dotenv`
* A Slack App:
    * Bot Token Scopes configured (e.g., `app_mentions:read`, `channels:history`, `chat:write`, `commands`).
    * An App-Level Token enabled for Socket Mode.
    * `message.channels` event subscription enabled for direct queries (if using `app.message()` in `main.py`).

### 2. ⬇️ Clone the Repository

```
bash
git clone <your-repository-url>
cd nettools-bot # Or navigate to your project directory
```

### 3. 🐍 Set up a Virtual Environment (Recommended)

```
python3 -m venv venv
source venv/bin/activate # On Windows: .\venv\Scripts\activate
```

### 4. 📦 Install Dependencies

Ensure you have a `requirements.txt` file. If not, create one with the following content and then install:

```
pip install slack_bolt google-generativeai google-cloud-aiplatform requests beautifulsoup4 aiohttp pytz fuzzywuzzy dotenv
python-Levenshtein # Optional, but recommended for faster fuzzywuzzy
```

Then install:

```
pip install -r requirements.txt
```

### 5. 🔑 Configure Environment Variables

Create a `.env` file in the root directory of your project with your Slack API tokens and secrets:

```
SLACK_BOT_TOKEN=xoxb-YOUR_BOT_TOKEN
SLACK_APP_TOKEN=xapp-YOUR_APP_TOKEN
SLACK_SIGNING_SECRET=YOUR_SIGNING_SECRET
```

- `SLACK_BOT_TOKEN`: Your bot user OAuth token (starts with `xoxb-`). Find this under "OAuth & Permissions" in your Slack App settings.
- `SLACK_APP_TOKEN`: Your App-Level Token for Socket Mode (starts with `xapp-`). Generate this under "Basic Information" -> "App-Level Tokens" in your Slack App settings.
- `SLACK_SIGNING_SECRET`: Your app's signing secret. Find this under "Basic Information" -> "App Credentials" in your Slack App settings.

### 6. 📚 Prepare Your Knowledge Base

Create a `docs/` directory in the root of your project. Place your Markdown (`.md`) README files inside this directory. Each Markdown file represents a distinct service.

Example Project Structure:
```
nettools-bot/
├── main.py
├── services/
│   └── knowledge_base.py
├── docs/
│   ├── log-alerts.md
│   ├── metrics-alerts-sm.md
│   └── vulnerability-scanner.md
├── .env
└── requirements.txt
```
The filenames (e.g., `log-alerts.md`, `metrics-alerts-sm.md`) will serve as internal service keys for the bot.

### 7. ▶️ Run the Bot

```
python3 main.py
```

The bot should connect to Slack via Socket Mode and indicate it's listening for events.

---

## ➕ Adding New Services: It's a Breeze! 

Expanding the bot's knowledge base with new services is incredibly simple and requires no code changes:

1. *Create a Markdown File:* Just add a new Markdown file (`.md`) to the docs/ directory. Name it logically after your new service (e.g., `new-service-name.md`).
2. *Add Your Content:* Populate the `new-service-name.md` file with your documentation. Use H1 (`#`) and H2 (`##`) headings for the main sections you want to appear as clickable buttons in Slack.
3. *Restart the Bot:* Stop the running bot process (`Ctrl+C`) and then run the main script again (`python3 main.py`).
Bingo! 🎉: Your new service and its defined sections will be automatically loaded, indexed, and immediately available for queries and buttons in Slack!

## ⚙️ Configuration

The bot's knowledge base behavior and content handling can be customized in `services/knowledge_base.py`:

* `DOCS_DIR`: (Default: `docs`) Specifies the directory where your Markdown files are stored.
* `GITHUB_REPO_BASE_URL_PATTERN`: Defines the base URL for generating direct links to your GitHub repositories' READMEs. Modify `{repo_name}` if your repository naming convention or base URL differs.
* `GITHUB_REPO_NAME_MAPPING`: A Python dictionary to map internal service keys (derived from your `.md` filenames) to the actual GitHub repository names if they are different.
    ```
    GITHUB_REPO_NAME_MAPPING = {
        "metrics-alerts-sm": "metrics-alerts-self-monitoring",
        # Add other mappings as needed
    }
    ```
* `SERVICE_DISPLAY_NAMES`: A dictionary to provide user-friendly display names for your services. These names will appear in bot responses and buttons.
    ```
    SERVICE_DISPLAY_NAMES = {
        "metrics-alerts-sm": "Metrics Alerts Self Monitoring",
        "log-alerts": "Log Alerts",
        # Add other display names
    }
    ```
* `_parse_sections`: Within this method, you can control which Markdown heading levels (`#` H1, `##` H2, `###` H3, etc.) are recognized as sections and thus become clickable buttons. Currently, both H1 and H2 headings are used.

## 🗣️ Usage

Interact with the NetTools Helper Bot in any channel it's invited to.

* **Get General Help (List All Services):**
    ```
    help
    ```
    *(The bot will respond with a list of all available services as clickable buttons.)*

* **Get Help for a Specific Service:**
    ```
    <service name>
    ```
    Example:
    ```
    log alerts
    ```
    *(The bot will show buttons for the main sections of the `log-alerts.md` file, like "Deployment", "Configuration", etc.)*

* **Query a Specific Topic within a Service:**
    ```
    <service name> <topic keyword(s)>
    ```
    Example:
    ```
    log alerts deployment
    metrics alerts sm environment variables
    ```
    *(The bot will search the relevant Markdown file and provide a snippet or the full section.)*

* **⚡ Direct Queries (No Tagging Required!) - Specific to #nettools_bot Channel ⚡**
    For rapid access to information, you can often just type your query directly in the designated channel, typically `#nettools_bot`. The bot is configured to intelligently pick up service names and queries without an explicit mention:
    ```
    log alerts deployment
    metrics alerts sm environment variables
    vun ticket creation process
    ```
    *(Note: This functionality is primarily set up to listen in the `#nettools_bot` channel. Tagged mentions (`@nettools_bot ...`) will work in any channel the bot is invited to.)*

* **👆 Click Buttons:**
    The bot will present clickable buttons based on the H1 and H2 headings in your Markdown files. Clicking these buttons will instantly provide the full content of that section directly in Slack.

## 📚 Knowledge Base Markdown Structure

The bot parses Markdown files (`.md`) located within the `docs/` directory. For optimal interaction:

* **Headings (`#` and `##`)**: These are recognized as sections and are used to create clickable buttons in Slack.

    * `# Introduction` (H1) -> Button: "Introduction"
    * `## Environment Variables` (H2) -> Button: "Environment Variables"
      
* **Code Blocks**: Enclose multi-line code within triple backticks (\`\`\`) to render them as properly formatted code blocks in Slack messages.
    ```
    print("Hello, NetTools!")
    ```
* **Links**: Standard Markdown links `[text](url)` will be automatically converted to Slack's `<url|text>` format.
* **Bold Text**: Use `**text**` or `__text__` for bold text, which will be converted to Slack's `*text*` format.

## 🚧 Troubleshooting

* **"No knowledge bases were loaded."**: Ensure you have Markdown `.md` files present in the `docs/` directory and that the bot has read permissions for these files.
* **Buttons Missing or Incorrect**:
    * **Initial buttons missing or inconsistent parsing**: This often indicates invisible characters (like non-breaking spaces) or subtle malformed Markdown early in your `.md` file that can prevent proper parsing. Use a text editor capable of revealing invisible characters or carefully re-type problematic lines.
    * **Only H1/H2 are buttons**: This is by current design. If you need other heading levels to generate buttons, the `_parse_sections` method in `services/knowledge_base.py` would need modification.
    * **Buttons are flattened or showing "+ X more"**: This is Slack's display limit. The bot will automatically group buttons beyond a certain number.
* **Code blocks not formatting correctly (e.g., flattened to one line)**: Ensure you are using triple backticks (\`\`\`) on their own lines to enclose multi-line code. If the issue persists, verify the `re.sub` line for code blocks in `_format_section_for_slack` is correct as per the latest script.
* **Bot not responding**:
    * Check if the bot is running (`python3 main.py` output should show it listening).
    * Verify your `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, and `SLACK_SIGNING_SECRET` in the `.env` file are correct.
    * Ensure the bot is invited to the channel you are testing in.
    * Review your Slack App's "Event Subscriptions" (for `app_mention` and `message.channels` if using direct queries) and "Socket Mode" settings in the Slack API dashboard.

## ⚠️ Restrictions
* **Only Allowed channels:** Currently, This bot is restricted to `nettools_bot` channel for securtiy reasons. 
  
## ⚠️ Limitations
* **Heading Level for Buttons:** The bot currently generates clickable buttons only for H1 (`#`) and H2 (`##`) headings within your Markdown files.

## 🤝 Contributing

[If you plan to allow contributions from other developers, describe your process here. For example: "Fork this repository, create a new branch for your feature or bug fix, commit your changes, and open a Pull Request."]
