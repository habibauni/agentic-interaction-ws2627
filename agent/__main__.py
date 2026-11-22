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

# Run logging

run_id = str(uuid.uuid4())
Path("logs").mkdir(exist_ok=True)
log_file = Path("logs") / f"run_{run_id}.jsonl"

def write_log(event, tool=None, args=None, ok=None, duration_ms=None):
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "run_id": run_id,
        "event": event,
        "tool": tool,
        "args": args,
        "ok": ok,
        "model": model,
        "duration_ms": duration_ms,
    }
    with open(log_file, "a", encoding="utf-8") as file:
        file.write(json.dumps(entry, ensure_ascii=False) + "\n")

# Shared helpers for the read-only mock-data API

def validate_date(date_string):
    """Return True for a valid YYYY-MM-DD date, otherwise False."""
    try:
        datetime.strptime(date_string, "%Y-%m-%d")
        return True
    except (TypeError, ValueError):
        return False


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
    return {"error": f"Unknown tool: {tool_name}"}

# Agent loop

MAX_STEPS = 10

def main():
    if len(sys.argv) < 2:
        print('Usage: python -m agent "Your question"')
        return 1

    user_task = " ".join(sys.argv[1:])
    write_log(event="user_task", args={"task": user_task}, ok=True)

    system_prompt = """
    You are a helpful assistant with access to three read-only mock-data tools:

    1. get_calendar(date): calendar appointments for a date.
    2. get_weather(city, date): weather for a city and date.
    3. get_train_connections(origin, destination, date): train connections
    between two cities on a date.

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
    If only one of several requested data sources is available, report the available
    information and clearly identify what is missing.
    """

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
                print(answer)
                return 0

            # Keep the assistant tool-call message in the conversation.
            messages.append(message)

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

                    result = execute_tool(tool_name, arguments)
                    tool_ok = "error" not in result

                except Exception as tool_error:
                    result = {"error": str(tool_error)}
                    tool_ok = False

                tool_duration = (
                    datetime.now(timezone.utc) - tool_start
                ).total_seconds() * 1000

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
        return 1

    except Exception as error:
        write_log(event="error", args={"error": str(error)}, ok=False)
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
