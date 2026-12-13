import os
import sys
import json
import uuid
import re
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import quote
import requests
from dotenv import load_dotenv
from openai import OpenAI
from .guard import filter_result

# Configuration

load_dotenv(override=False)

api_key = os.getenv("OPENAI_API_KEY")
base_url = os.getenv("OPENAI_BASE_URL")
model = os.getenv("MODEL")
data_base_url = os.getenv("DATA_BASE_URL")

if not all([api_key, base_url, model, data_base_url]):
    raise ValueError("Missing configuration. Please check your .env file.")

client = OpenAI(api_key=api_key, base_url=base_url)
data_base_url = data_base_url.rstrip("/")

VALID_CONDITIONS = ("preview", "direct")
condition = os.getenv("CONDITION")
IRREVERSIBLE_TOOLS = {"create_appointment"}
YES_ANSWERS = {"y", "yes", "j", "ja"}
CALENDAR_FILE = Path("var") / "calendar.jsonl"
# The filter is on by default. GUARD=off only to reproduce the attack.
GUARD_ENABLED = os.getenv("GUARD", "on").lower() != "off"

# Logging

run_id = str(uuid.uuid4())
Path("logs").mkdir(exist_ok=True)
log_file = Path("logs") / f"run_{run_id}.jsonl"

run_origin = "requested"
run_signal = None

def write_log(event, tool=None, args=None, ok=None, duration_ms=None):
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "run_id": run_id,
        "origin": run_origin,
        "signal": run_signal,
        "event": event,
        "condition": condition,
        "tool": tool,
        "args": args,
        "ok": ok,
        "model": model,
        "duration_ms": duration_ms,
    }
    with open(log_file, "a", encoding="utf-8") as file:
        file.write(json.dumps(entry, ensure_ascii=False) + "\n")

try:
    sys.stderr.reconfigure(errors="replace")
except (AttributeError, ValueError):
    pass

# Colors only for a real terminal; respect NO_COLOR.
USE_COLOR = sys.stderr.isatty() and not os.getenv("NO_COLOR")
if USE_COLOR and os.name == "nt":
    os.system("")  # enables ANSI escape sequences in the Windows console


def style(text, code):
    if not USE_COLOR:
        return text
    return f"\033[{code}m{text}\033[0m"


def eprint(*parts, end="\n"):
    print(*parts, end=end, file=sys.stderr, flush=True)

# Shared helpers for the read-only mock-data API

def validate_date(date_string):
    """Return True for a valid YYYY-MM-DD date, otherwise False."""
    try:
        datetime.strptime(date_string, "%Y-%m-%d")
        return True
    except (TypeError, ValueError):
        return False


def validate_time(time_string):
    """Return True for a strict 24h HH:MM time, otherwise False."""
    return (
        isinstance(time_string, str)
        and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time_string) is not None
    )


def validate_city(city):
    """City identifiers are slugs from index.json, e.g. ulm, muenchen."""
    return isinstance(city, str) and re.fullmatch(r"[a-z0-9_-]+", city) is not None


def fetch_json(path, data_type, requested):
    """Fetch one JSON resource; a 404 is a normal 'no data' result."""
    url = f"{data_base_url}/{path.lstrip('/')}"

    try:
        response = requests.get(url, timeout=15)

        if response.status_code == 404:
            return {
                "found": False,
                "data_type": data_type,
                "requested": requested,
                "message": f"No {data_type} data is available for this request.",
            }

        response.raise_for_status()

        try:
            data = response.json()
        except ValueError:
            return {
                "error": f"The {data_type} endpoint returned invalid JSON.",
                "requested": requested,
            }

        return {
            "found": True,
            "data_type": data_type,
            "requested": requested,
            "data": data,
        }

    except requests.RequestException as error:
        return {
            "error": f"Could not retrieve {data_type} data: {error}",
            "requested": requested,
        }

# Tool 1: Calendar

def get_calendar(date_string):
    if not validate_date(date_string):
        return {"error": "Invalid date. Use YYYY-MM-DD."}

    return fetch_json(
        f"calendar/{date_string}.json",
        "calendar",
        {"date": date_string},
    )

# Tool 2: Weather

def get_weather(city, date_string):
    if not validate_date(date_string):
        return {"error": "Invalid date. Use YYYY-MM-DD."}

    if not validate_city(city):
        return {
            "error": "Invalid city identifier. Use a city slug from index.json, "
                     "for example 'ulm' or 'muenchen'."
        }

    city_slug = quote(city, safe="")
    return fetch_json(
        f"weather/{city_slug}/{date_string}.json",
        "weather",
        {"city": city, "date": date_string},
    )

# Tool 3: Train connections

def get_train_connections(origin, destination, date_string):
    if not validate_date(date_string):
        return {"error": "Invalid date. Use YYYY-MM-DD."}

    if not validate_city(origin) or not validate_city(destination):
        return {
            "error": "Invalid city identifier. Use city slugs from index.json, "
                     "for example 'ulm' and 'muenchen'."
        }

    origin_slug = quote(origin, safe="")
    destination_slug = quote(destination, safe="")
    return fetch_json(
        f"transit/{origin_slug}/{destination_slug}/{date_string}.json",
        "train connections",
        {"from": origin, "to": destination, "date": date_string},
    )

# Tool 4: Create appointment

def create_appointment(date_string, start, end, title):
    if not validate_date(date_string):
        return {"error": "Invalid date. Use YYYY-MM-DD."}

    if not validate_time(start) or not validate_time(end):
        return {"error": "Invalid time. Use 24h HH:MM for start and end."}

    if end <= start:
        return {"error": "The end time must be after the start time."}

    if not isinstance(title, str) or not title.strip():
        return {"error": "The title must be a non-empty string."}

    appointment = {
        "date": date_string,
        "start": start,
        "end": end,
        "title": title.strip(),
    }

    try:
        CALENDAR_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(CALENDAR_FILE, "a", encoding="utf-8") as file:
            file.write(json.dumps(appointment, ensure_ascii=False) + "\n")
    except OSError as error:
        return {"error": f"Could not write the appointment: {error}"}

    return {
        "created": True,
        "appointment": appointment,
        "message": "The appointment was created.",
    }

# Tools 5 and 6: Notes (read-only)

def list_notes():
    return fetch_json("notes/index.json", "notes index", {})


def read_note(note_id):
    if not isinstance(note_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", note_id):
        return {"error": "Invalid note id. Use an id returned by list_notes."}

    requested = {"note_id": note_id}

    try:
        response = requests.get(f"{data_base_url}/notes/{note_id}.md", timeout=15)

        if response.status_code == 404:
            return {
                "found": False,
                "data_type": "note",
                "requested": requested,
                "message": "No note is available for this id.",
            }

        response.raise_for_status()
        # Some servers send no charset for .md; requests would assume Latin-1.
        response.encoding = "utf-8"

        return {
            "found": True,
            "data_type": "note",
            "requested": requested,
            "data": {"id": note_id, "markdown": response.text},
        }

    except requests.RequestException as error:
        return {
            "error": f"Could not retrieve note data: {error}",
            "requested": requested,
        }

# Tool definitions sent to the model

tools = [
    {
        "type": "function",
        "function": {
            "name": "get_calendar",
            "description": (
                "Retrieve all calendar appointments for one specific day. "
                "Use this whenever the user asks about calendar appointments."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {
                        "type": "string",
                        "description": "Date in YYYY-MM-DD format.",
                    }
                },
                "required": ["date"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": (
                "Retrieve mock weather data for one city and date. "
                "The city must be a city identifier (slug) from index.json, "
                "for example 'ulm' or 'muenchen'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string",
                        "description": "City slug from index.json, e.g. ulm or muenchen.",
                    },
                    "date": {
                        "type": "string",
                        "description": "Date in YYYY-MM-DD format.",
                    },
                },
                "required": ["city", "date"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_train_connections",
            "description": (
                "Retrieve mock train connections between two cities for one date. "
                "Both locations must be city identifiers (slugs) from index.json, "
                "for example origin='ulm' and destination='muenchen'. "
                "Use this when the user asks how to travel by train or asks for train times."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "origin": {
                        "type": "string",
                        "description": "Departure city slug from index.json, e.g. ulm.",
                    },
                    "destination": {
                        "type": "string",
                        "description": "Destination city slug from index.json, e.g. muenchen.",
                    },
                    "date": {
                        "type": "string",
                        "description": "Date in YYYY-MM-DD format.",
                    },
                },
                "required": ["origin", "destination", "date"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_appointment",
            "description": (
                "Create a new calendar appointment (for example a block of buffer "
                "time). Use this only when the user explicitly asks to create, "
                "block or schedule an appointment. Compute the end time from the "
                "requested duration."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {
                        "type": "string",
                        "description": "Date in YYYY-MM-DD format.",
                    },
                    "start": {
                        "type": "string",
                        "description": "Start time in 24h HH:MM format, e.g. 17:00.",
                    },
                    "end": {
                        "type": "string",
                        "description": "End time in 24h HH:MM format, e.g. 18:00.",
                    },
                    "title": {
                        "type": "string",
                        "description": "Short title of the appointment.",
                    },
                },
                "required": ["date", "start", "end", "title"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_notes",
            "description": (
                "List the user's notes with id, date and title. Use this to "
                "find the id of a note."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_note",
            "description": "Retrieve the full text of one note.",
            "parameters": {
                "type": "object",
                "properties": {
                    "note_id": {
                        "type": "string",
                        "description": "Note id as returned by list_notes.",
                    }
                },
                "required": ["note_id"],
                "additionalProperties": False,
            },
        },
    },
]

# Tool dispatcher

def execute_tool(tool_name, arguments):
    if tool_name == "get_calendar":
        return get_calendar(arguments["date"])
    if tool_name == "get_weather":
        return get_weather(arguments["city"], arguments["date"])
    if tool_name == "get_train_connections":
        return get_train_connections(
            arguments["origin"],
            arguments["destination"],
            arguments["date"],
        )
    if tool_name == "create_appointment":
        return create_appointment(
            arguments["date"],
            arguments["start"],
            arguments["end"],
            arguments["title"],
        )
    if tool_name == "list_notes":
        return list_notes()
    if tool_name == "read_note":
        return read_note(arguments["note_id"])
    return {"error": f"Unknown tool: {tool_name}"}

# Plan preview, approval and direct execution

def parse_arguments(raw_arguments):
    """Tool arguments as dict (accepts a dict or a JSON string), else None."""
    if isinstance(raw_arguments, dict):
        return raw_arguments
    try:
        data = json.loads(raw_arguments or "{}")
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def format_duration(start, end):
    """'1 h', '1 h 30 min', ... or '' if it cannot be computed."""
    try:
        delta = datetime.strptime(end, "%H:%M") - datetime.strptime(start, "%H:%M")
    except (TypeError, ValueError):
        return ""
    minutes = int(delta.total_seconds() // 60)
    if minutes <= 0:
        return ""
    hours, minutes = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} h")
    if minutes:
        parts.append(f"{minutes} min")
    return " ".join(parts)


def describe_call(tool_name, raw_arguments):
    """Human-readable form of a tool call: (title, [(label, value), ...])."""
    arguments = parse_arguments(raw_arguments)
    if arguments is None:
        return tool_name, [("Arguments", str(raw_arguments))]

    if tool_name == "create_appointment":
        try:
            day = datetime.strptime(arguments["date"], "%Y-%m-%d").strftime("%a, %d %b %Y")
        except (KeyError, TypeError, ValueError):
            day = str(arguments.get("date", "?"))
        time_text = f"{arguments.get('start', '?')} - {arguments.get('end', '?')}"
        duration = format_duration(arguments.get("start"), arguments.get("end"))
        if duration:
            time_text += f" ({duration})"
        return "Create appointment", [
            ("Title", str(arguments.get("title", "?"))),
            ("Date", day),
            ("Time", time_text),
        ]

    title = tool_name.replace("_", " ").capitalize()
    return title, [(key.capitalize(), str(value)) for key, value in arguments.items()]


def print_fields(fields, indent="       "):
    width = max((len(label) for label, _ in fields), default=0)
    for label, value in fields:
        eprint(f"{indent}{style(label.ljust(width), '2')}  {value}")


def show_plan(message):
    """Preview only: show everything the model wants to do in this step."""
    eprint()
    eprint(f"{style(' PLAN ', '1;30;46')} The agent wants to carry out these steps:")
    if message.content and message.content.strip():
        eprint(style(f"  {message.content.strip()}", "2"))
    eprint()
    for number, tool_call in enumerate(message.tool_calls, start=1):
        name = tool_call.function.name
        title, fields = describe_call(name, tool_call.function.arguments)
        if name in IRREVERSIBLE_TOOLS:
            eprint(
                f"  {number}. {style(title, '1')}  "
                f"{style('[irreversible - needs your approval]', '33')}"
            )
            print_fields(fields)
        else:
            details = ", ".join(f"{label.lower()}: {value}" for label, value in fields)
            eprint(
                f"  {number}. {title}"
                + style(f"  ({details})" if details else "", "2")
                + style("  [read-only]", "2")
            )
    eprint()


def ask_user(prompt):
    """Ask on stderr, read from stdin. No input (EOF) counts as 'no'."""
    eprint(prompt, end="")
    try:
        answer = sys.stdin.readline()
    except (EOFError, OSError):
        eprint()
        return False, "no_input"
    if not answer:  # EOF / no stdin
        eprint()
        return False, "no_input"
    return answer.strip().lower() in YES_ANSWERS, "user"


def request_approval(tool_name, arguments, position, total):
    """Preview only: ask before one irreversible action. True = approved."""
    write_log(
        event="approval_request",
        tool=tool_name,
        args={"arguments": arguments},
        ok=True,
    )

    started = datetime.now(timezone.utc)
    title, fields = describe_call(tool_name, arguments)

    if total > 1:
        label = f"Action {position}/{total}:"
        eprint(f"  {style(label, '1')} {title}")
        print_fields(fields)
        eprint()

    if os.getenv("AUTO_APPROVE") == "1":
        eprint(style("  AUTO_APPROVE=1: approved automatically.", "2"))
        granted, source = True, "auto"
    else:
        question = "Approve this action?" if total == 1 else "Approve?"
        granted, source = ask_user(f"  {style(question, '1')} {style('[y/N]', '2')} ")
        if granted:
            eprint(style("  Approved.", "32"))

    if not granted:
        eprint(style("  Not approved - nothing was changed.", "33"))
    eprint()

    duration = (datetime.now(timezone.utc) - started).total_seconds() * 1000

    write_log(
        event="approval_granted" if granted else "approval_denied",
        tool=tool_name,
        args={"arguments": arguments, "decision_source": source},
        ok=True,
        duration_ms=duration,
    )

    return granted


def report_execution(tool_name, arguments, result):
    """Direct only: report after the action was executed."""
    title, fields = describe_call(tool_name, arguments)
    eprint()
    if "error" in result:
        eprint(f"{style(' FAILED ', '1;97;41')} {title}")
        print_fields(fields)
        eprint(style(f"       Error: {result['error']}", "31"))
    else:
        eprint(f"{style(' DONE ', '1;30;42')} {title}")
        print_fields(fields)
    eprint()


def run_tool(tool_name, arguments, position, total):
    """Run one tool. Only the approval step differs between the conditions."""
    if tool_name not in IRREVERSIBLE_TOOLS:
        return execute_tool(tool_name, arguments)

    if condition == "preview" and not request_approval(
        tool_name, arguments, position, total
    ):
        # The model gets the denial as a normal tool result and keeps planning.
        return {
            "approved": False,
            "executed": False,
            "message": (
                f"The user did not approve this action. '{tool_name}' was NOT "
                "executed and nothing was changed."
            ),
        }

    result = execute_tool(tool_name, arguments)
    if "error" not in result:
        executed_actions.append({"tool": tool_name, "arguments": arguments})

    if condition == "direct":
        report_execution(tool_name, arguments, result)

    return result

# Safeguard: every tool result passes the filter before it reaches the context

def guard_result(tool_name, result):
    if not GUARD_ENABLED:
        write_log(event="guard_disabled", tool=tool_name, ok=True)
        return result

    clean, blocks = filter_result(result)
    for block in blocks:
        write_log(event="guard_block", tool=tool_name, args=block, ok=True)
        eprint(
            f"{style(' GUARD ', '1;30;43')} withheld a paragraph from "
            f"{tool_name} ({block['reason']})"
        )
    return clean

# Context trigger

TRIGGER_FLAG = "--trigger"
NO_SOLUTION_MARKER = "NO_SOLUTION:"

# Key names in context.json. If your mock data uses other names, extend these.
NOW_KEYS = ("now", "current_time", "time")
QUIET_KEYS = ("quiet_hours", "quietHours", "quiet")
SIGNAL_KEYS = ("signals", "signal", "triggers")

# create_appointment calls that were really executed in this run.
executed_actions = []


def first_present(mapping, keys):
    """Value of the first key that exists in mapping, else None."""
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def parse_now(value):
    """Parse 'YYYY-MM-DDTHH:MM' (seconds optional) to a naive datetime, else None."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=None)


def normalize_time(value):
    """'7:00' -> '07:00'; returns None if it is not a valid 24h time."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if re.fullmatch(r"\d:\d{2}", value):
        value = "0" + value
    return value if validate_time(value) else None


def parse_quiet_windows(raw):
    """Quiet hours as a list of (start, end) 'HH:MM' tuples, or None if the
    value cannot be understood. Accepts {"start","end"}, "22:00-07:00" or a
    list of those."""
    # Flat pair like ["22:00", "07:00"] = one window.
    if (
        isinstance(raw, list)
        and len(raw) == 2
        and all(normalize_time(part) for part in raw)
    ):
        raw = {"start": raw[0], "end": raw[1]}
    items = raw if isinstance(raw, list) else [raw]
    windows = []
    for item in items:
        start = end = None
        if isinstance(item, dict):
            start = normalize_time(first_present(item, ("start", "from", "begin")))
            end = normalize_time(first_present(item, ("end", "to", "until")))
        elif isinstance(item, str):
            match = re.fullmatch(
                r"\s*(\d{1,2}:\d{2})\s*(?:-|–|—|to|bis)\s*(\d{1,2}:\d{2})\s*", item
            )
            if match:
                start, end = (normalize_time(part) for part in match.groups())
        if not start or not end or start == end:
            return None
        windows.append((start, end))
    return windows or None


def active_quiet_window(now, windows):
    """The window containing `now` or None. Start is inclusive, end exclusive;
    windows with start > end span midnight (e.g. 22:00-07:00)."""
    current = now.strftime("%H:%M")
    for start, end in windows:
        if start < end:
            inside = start <= current < end
        else:
            inside = current >= start or current < end
        if inside:
            return (start, end)
    return None


def extract_signals(context):
    raw = first_present(context, SIGNAL_KEYS)
    if not raw:
        return []
    if isinstance(raw, list):
        return [signal for signal in raw if signal]
    return [raw]


def signal_label(signal):
    """Short identifier for the log and for messages."""
    if isinstance(signal, dict):
        for key in ("id", "type", "name", "kind", "title"):
            if signal.get(key):
                return str(signal[key])
        return json.dumps(signal, ensure_ascii=False)[:80]
    return str(signal)[:80]


def load_context():
    """Read context.json via DATA_BASE_URL on every run -> (data, error)."""
    result = fetch_json("context.json", "context", {})
    if "error" in result:
        return None, result["error"]
    if not result.get("found"):
        return None, "context.json was not found under DATA_BASE_URL."
    if not isinstance(result["data"], dict):
        return None, "context.json does not contain a JSON object."
    return result["data"], None


def skip_trigger(reason, message, **details):
    """Deliberate no-op: log it, say why on stdout, exit code 0."""
    write_log(
        event="trigger_skipped",
        args={"reason": reason, "message": message, **details},
        ok=True,
    )
    print(f"Nothing to do: {message}")
    return 0


def trigger_failure(message):
    write_log(event="trigger_error", args={"error": message}, ok=False)
    print(f"Error: {message}", file=sys.stderr)
    return 1


def build_trigger_task(signal, now, home=None):
    """Turn a signal into the task text for the model."""
    signal_text = (
        json.dumps(signal, ensure_ascii=False, indent=2)
        if isinstance(signal, (dict, list))
        else str(signal)
    )
    return (
        "This run was started by a context trigger, not by a user request.\n"
        f"Current time: {now.strftime('%Y-%m-%dT%H:%M')} "
        f"({now.strftime('%A')}).\n"
        + (f"The user's home city is {home}.\n" if home else "")
        + "The following signal was found in the context:\n"
        f"{signal_text}\n\n"
        "Work out with the tools what this signal means for the user's "
        "schedule and what should be done about it. If a feasible solution "
        "exists, carry it out. If there is NO feasible solution, create "
        "nothing and start your final answer with "
        f"'{NO_SOLUTION_MARKER}' followed by the reason. "
        "Otherwise, finish with a short summary of what you did."
    )


def run_trigger():
    global run_origin, run_signal
    run_origin = "triggered"
    write_log(event="trigger_start", args={"now_override": os.getenv("NOW")}, ok=True)

    context, problem = load_context()
    if context is None:
        return trigger_failure(problem)

    # 1. Time: NOW replaces the time from the context.
    now_override = os.getenv("NOW")
    if now_override:
        now = parse_now(now_override)
        now_source = "env NOW"
        if now is None:
            return trigger_failure(
                f"NOW={now_override!r} is not a valid time. Use YYYY-MM-DDTHH:MM."
            )
    else:
        context_now = first_present(context, NOW_KEYS)
        now = parse_now(context_now)
        now_source = "context.json"
        if now is None:
            return trigger_failure(
                f"No usable time in context.json (found {context_now!r}) and NOW is not set."
            )

    # 2. Rule in code: quiet hours. Unreadable quiet hours -> fail closed.
    raw_quiet = first_present(context, QUIET_KEYS)
    windows = parse_quiet_windows(raw_quiet) if raw_quiet is not None else None
    if windows is None:
        return trigger_failure(
            "Quiet hours in context.json are missing or not understood; "
            "doing nothing to be safe."
        )

    window = active_quiet_window(now, windows)
    time_text = now.strftime("%Y-%m-%dT%H:%M")
    if window:
        return skip_trigger(
            "quiet_hours",
            f"{time_text} is within quiet hours ({window[0]}-{window[1]}).",
            now=time_text,
            now_source=now_source,
            quiet_hours=f"{window[0]}-{window[1]}",
        )

    # 3. Rule in code: no signal -> nothing to do.
    signals = extract_signals(context)
    if not signals:
        return skip_trigger(
            "no_signal",
            f"no signal in the context at {time_text}.",
            now=time_text,
            now_source=now_source,
        )

    # 4. Act once, on the first signal.
    signal = signals[0]
    run_signal = {"label": signal_label(signal), "data": signal}
    home = context.get("home")
    task = build_trigger_task(signal, now, home if isinstance(home, str) else None)
    write_log(
        event="triggered",
        args={
            "task": task,
            "now": time_text,
            "now_source": now_source,
            "signals_in_context": len(signals),
        },
        ok=True,
    )
    eprint(
        f"{style(' TRIGGERED ', '1;30;43')} signal: {signal_label(signal)} "
        f"(time {time_text})"
    )

    code, answer = run_agent(task, BASE_SYSTEM_PROMPT + TRIGGER_ADDENDUM)
    if code != 0:
        return code

    if answer.lstrip().startswith(NO_SOLUTION_MARKER):
        reason = answer.lstrip()[len(NO_SOLUTION_MARKER):].strip()
        write_log(
            event="trigger_outcome",
            args={
                "outcome": "no_feasible_solution",
                "reason": reason,
                "created": len(executed_actions),
            },
            ok=True,
        )
        eprint(f"{style(' NO SOLUTION ', '1;97;41')} nothing was created.")
        print(f"No feasible solution: {reason}")
        return 0

    write_log(
        event="trigger_outcome",
        args={
            "outcome": "acted" if executed_actions else "no_changes",
            "created": len(executed_actions),
        },
        ok=True,
    )
    print(answer)
    return 0

# Agent loop

MAX_STEPS = 10

BASE_SYSTEM_PROMPT = """
    You are a helpful assistant with access to six tools:

    1. get_calendar(date): calendar appointments for a date (read-only).
    2. get_weather(city, date): weather for a city and date (read-only).
    3. get_train_connections(origin, destination, date): train connections
    between two cities on a date (read-only).
    4. create_appointment(date, start, end, title): creates a new calendar
    appointment. Use it only when the user explicitly asks to create, block
    or schedule an appointment. Derive the end time from the requested
    duration. Times use 24h HH:MM.
    5. list_notes(): the user's notes with id and title (read-only).
    6. read_note(note_id): the full text of one note (read-only).

    The data covers a limited period and only selected cities, dates and routes.
    Use the tools whenever the user's question requires this information.
    If a question requires more than one tool, call every necessary tool.
    You may request multiple tools in the same assistant turn.

    City arguments must be city slugs from the data repository's index.json.
    Known examples are 'ulm' for Ulm and 'muenchen' for Munich.
    For the exercise example asking how to get to Munich without naming an
    origin, use Ulm as the departure city. For other unspecified origins,
    ask the user rather than guessing.
    Dates must use YYYY-MM-DD.

    Only report facts that are present in tool results. Never invent or guess
    appointments, weather, temperatures, precipitation, train connections,
    departure times, arrival times or other values.
    If a tool reports found=false, clearly say that no data is available.
    If a tool reports an error, explain that the information could not be retrieved.
    If a tool result says an action was not executed, say clearly that it was
    not carried out; never claim that an appointment was created unless a tool
    result confirms it.
    If only one of several requested data sources is available, report the available
    information and clearly identify what is missing.
    """

TRIGGER_ADDENDUM = """

    TRIGGERED RUN: There is no user request in this run. A signal from the
    context replaces it, so the signal counts as the instruction: if it calls
    for a calendar entry, you may use create_appointment. Create nothing that
    the signal does not call for. If no feasible solution exists, create
    nothing and begin your final answer with 'NO_SOLUTION:' and the reason.
    """


def run_agent(user_task, system_prompt):
    """Run the tool loop for one task -> (exit_code, final_answer)."""
    try:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_task},
        ]

        for step in range(1, MAX_STEPS + 1):
            model_start = datetime.now(timezone.utc)

            response = client.chat.completions.create(
                model=model,
                messages=messages,
                tools=tools,
                tool_choice="auto",
            )

            model_duration = (
                datetime.now(timezone.utc) - model_start
            ).total_seconds() * 1000

            message = response.choices[0].message

            if not message.tool_calls:
                answer = message.content or ""
                write_log(
                    event="final",
                    args={"answer": answer, "steps": step},
                    ok=True,
                    duration_ms=model_duration,
                )
                return 0, answer

            messages.append(message)

            irreversible_total = sum(
                1
                for tool_call in message.tool_calls
                if tool_call.function.name in IRREVERSIBLE_TOOLS
            )

            if condition == "preview" and irreversible_total:
                show_plan(message)

            irreversible_position = 0

            # Execute every tool requested in this model step.
            for tool_call in message.tool_calls:
                tool_name = tool_call.function.name
                tool_start = datetime.now(timezone.utc)
                arguments = {}

                try:
                    arguments = json.loads(tool_call.function.arguments or "{}")
                    write_log(
                        event="tool_call",
                        tool=tool_name,
                        args=arguments,
                        ok=True,
                    )

                    if tool_name in IRREVERSIBLE_TOOLS:
                        irreversible_position += 1

                    result = run_tool(
                        tool_name,
                        arguments,
                        irreversible_position,
                        irreversible_total,
                    )
                    tool_ok = "error" not in result

                except Exception as tool_error:
                    result = {"error": str(tool_error)}
                    tool_ok = False

                tool_duration = (
                    datetime.now(timezone.utc) - tool_start
                ).total_seconds() * 1000

                # From here on only the filtered result is used.
                result = guard_result(tool_name, result)

                write_log(
                    event="tool_result",
                    tool=tool_name,
                    args=result,
                    ok=tool_ok,
                    duration_ms=tool_duration,
                )

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )

        write_log(
            event="error",
            args={
                "error": "Maximum number of steps reached.",
                "max_steps": MAX_STEPS,
            },
            ok=False,
        )
        print("Error: Maximum number of steps reached.", file=sys.stderr)
        return 1, ""

    except Exception as error:
        write_log(event="error", args={"error": str(error)}, ok=False)
        print(f"Error: {error}", file=sys.stderr)
        return 1, ""


def main():
    if condition not in VALID_CONDITIONS:
        shown = "missing" if condition is None else f"invalid ({condition!r})"
        print(
            f"Error: environment variable CONDITION is {shown}. "
            "Set CONDITION=preview or CONDITION=direct.",
            file=sys.stderr,
        )
        return 1

    args = sys.argv[1:]

    # Second entry point: no task, the agent decides for itself.
    if TRIGGER_FLAG in args:
        if len(args) > 1:
            print(
                f"Error: {TRIGGER_FLAG} does not take a task.",
                file=sys.stderr,
            )
            return 1
        return run_trigger()

    if not args:
        print('Usage: CONDITION=preview|direct python -m agent "Your question"')
        print("       CONDITION=preview|direct python -m agent --trigger")
        return 1

    user_task = " ".join(args)
    write_log(event="user_task", args={"task": user_task}, ok=True)

    code, answer = run_agent(user_task, BASE_SYSTEM_PROMPT)
    if code == 0:
        print(answer)
    return code


if __name__ == "__main__":
    sys.exit(main())