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

## Plan Preview and Direct Execution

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

## Behavior

- Irreversible tools are defined in one place: `IRREVERSIBLE_TOOLS` in `__main__.py`.
  Currently: `create_appointment`.
- `preview`: plan, question and report go to standard error. The agent asks `[y/N]`
  once per irreversible action. Only a yes executes it; a no, an empty answer or no input
  means "not approved". The model receives the denial as a tool result and keeps
  planning, and the run ends normally.
- `direct`: the action is executed without asking, followed by a report line on standard
  error.
- The final answer of the model is printed to standard output in both conditions.
- `create_appointment` appends one JSON line (`date`, `start`, `end`, `title`) to
  `var/calendar.jsonl`. The mock data are never modified; calendar lookups only read them.
- Logs are written to `logs/run_<uuid>.jsonl`. Every line has the field `condition`. In
  `preview`, the events `approval_request` and then `approval_granted` or
  `approval_denied` are added.

## Amershi guidelines violated by the approval dialog

The dialog violates G11 (Make clear why the system did what it did), because it shows only
the raw tool call with its JSON arguments and never explains why the agent proposes this
action. It also violates G9 (Support efficient correction), because the user can only
answer yes or no and cannot adjust the proposed time or title directly, and G16 (Convey the
consequences of user actions), because it does not say what will change or whether the new
appointment conflicts with existing ones.
