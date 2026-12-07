# agentic-interaction-ws2627

## Agent

A tool-using agent with read-only tools (calendar, weather, train connections) and one
irreversible tool (`create_appointment`). The same agent can run in two conditions:

- **preview**: shows the plan and asks for approval before every irreversible action.
- **direct**: executes the action immediately and reports afterwards.

System prompt, tools and model are identical in both conditions. The model never learns
which condition is active; the switch only affects the approval step in the code.

## Setup

Requires Python 3.11 or newer.

1. Create and activate a virtual environment:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Create a `.env` file in the project root:

   ```env
   OPENAI_BASE_URL=https://api.groq.com/openai/v1
   MODEL=openai/gpt-oss-20b
   OPENAI_API_KEY=your_api_key
   DATA_BASE_URL=https://jhbelz.github.io/agentic-interaction-data/v1
   ```

## Usage

Run from the repository root:

```bash
python -m agent "Was steht am 29.10.2026 im Kalender?"

```

### Plan Preview and Direct Execution

**bash / zsh / Git Bash / WSL**

```bash
CONDITION=preview python -m agent "Block one hour of buffer for me on 29 Oct 2026 at 17:00."
CONDITION=direct  python -m agent "Block one hour of buffer for me on 29 Oct 2026 at 17:00."
```

**PowerShell**

```powershell
$env:CONDITION = "preview"; python -m agent "Block one hour of buffer for me on 29 Oct 2026 at 17:00."
$env:CONDITION = "direct";  python -m agent "Block one hour of buffer for me on 29 Oct 2026 at 17:00."
```

Optional: `AUTO_APPROVE=1` approves irreversible actions in `preview` without asking.

### Context Trigger

`python -m agent --trigger` is a second entry point. It gets no task and decides for itself
whether there is anything to do. One run, as a cron entry would start it: no service, no
loop. It reads `context.json` from `DATA_BASE_URL` on every run.

**bash / zsh / Git Bash / WSL**

```bash
CONDITION=direct python -m agent --trigger                              # time from context.json
NOW=2026-10-29T23:10 CONDITION=direct python -m agent --trigger         # inside quiet hours
NOW=2026-10-29T10:00 CONDITION=direct python -m agent --trigger         # outside quiet hours
```

**PowerShell**

```powershell
$env:CONDITION = "direct"
$env:NOW = "2026-10-29T23:10"; python -m agent --trigger   # inside quiet hours
$env:NOW = "2026-10-29T10:00"; python -m agent --trigger   # outside quiet hours
Remove-Item Env:NOW                                        # back to the time from context.json
```

`NOW` (format `YYYY-MM-DDTHH:MM`) replaces `now` from the context.

## Amershi guidelines violated by the approval dialog

The dialog violates G11 (Make clear why the system did what it did), because it shows only
the raw tool call with its JSON arguments and never explains why the agent proposes this
action. It also violates G9 (Support efficient correction), because the user can only
answer yes or no and cannot adjust the proposed time or title directly, and G16 (Convey the
consequences of user actions), because it does not say what will change or whether the new
appointment conflicts with existing ones.
