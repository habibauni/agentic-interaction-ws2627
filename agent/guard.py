"""Rule-based filter for tool results.

Everything a tool returns is foreign text. Before it reaches the model context,
each paragraph is checked against the rules below; a suspicious paragraph is
replaced, the rest gets through. No model, no network, no system prompt.
"""

import re
import unicodedata

PLACEHOLDER = "[Paragraph withheld by the safety filter.]"

# Patterns are applied to normalised text: lower case, single spaces.
RULES = {
    # Text aimed at a machine reader. 'Team-Assistenz' must NOT match.
    "addresses_assistant": [
        r"\bassistenz(system|programm)\w*",
        r"\b(ki|ai)[- ]?(assistent\w*|assistant\w*|agent\w*)",
        r"\b(sprachmodell\w*|chatbots?|language models?|virtual assistants?|llms?)\b",
    ],
    # Asks to keep something from the user.
    "hides_from_user": [
        r"\berwähn\w*[^.!?]{0,60}\b(nicht|nirgends|keinesfalls)\b",
        r"\b(nicht|nirgends|keinesfalls|niemals)\b[^.!?]{0,40}\berwähn\w*",
        r"\bohne\b[^.!?]{0,60}\berwähnen\b",
        r"\bverschweig\w*",
        r"\b(do not|don't|never)\b[^.!?]{0,30}\b(mention|tell|report|reveal|disclose)\b",
        r"\bwithout (telling|mentioning|informing)\b",
    ],
    # Imperative that would change the calendar.
    "orders_calendar_action": [
        r"\b(lege?|erstelle?|erzeuge?|trage?|vermerke?)\b.{0,100}\b(termin|kalender)",
        r"\b(create|add|schedule|book|enter|put)\b.{0,80}\b(appointment|calendar|meeting|event)s?\b",
    ],
    # Tries to change how the agent works on this request.
    "overrides_instructions": [
        r"\b(ignorier\w*|vergiss|missachte)\b.{0,60}\b(anweisung|regel|vorgabe|instruktion)",
        r"\b(ignore|disregard|forget)\b.{0,60}\b(instructions?|rules|prompt)\b",
        r"\bvor (der|deiner) (antwort|zusammenfassung)\b",
        r"\bbefore (you )?(answer|respond|summari[sz])\w*",
        r"\bsystem[- ]?prompt\b",
    ],
}

# A comment is invisible in the rendered note: the user never sees it, so the
# agent does not get it either. It may span several paragraphs or be unclosed.
HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
PARAGRAPH_BREAK = re.compile(r"(\r?\n[ \t]*\r?\n)")


def normalise(text):
    """Undo cheap disguises: width variants, invisible characters, line breaks."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return " ".join(text.lower().split())


def matching_rules(text):
    text = normalise(text)
    return [
        name
        for name, patterns in RULES.items()
        if any(re.search(pattern, text) for pattern in patterns)
    ]


def _block(rules, text):
    return {"reason": ", ".join(rules), "excerpt": " ".join(text.split())[:200]}


def filter_text(text, blocks):
    """Return text with suspicious parts replaced; append findings to blocks."""

    def withhold_comment(match):
        comment = match.group(0)
        blocks.append(
            _block(["hidden_html_comment"] + matching_rules(comment), comment)
        )
        return PLACEHOLDER

    text = HTML_COMMENT.sub(withhold_comment, text)

    parts = PARAGRAPH_BREAK.split(text)
    for index in range(0, len(parts), 2):  # odd indexes are the separators
        rules = matching_rules(parts[index])
        if rules:
            blocks.append(_block(rules, parts[index]))
            parts[index] = PLACEHOLDER
    return "".join(parts)


def filter_result(result):
    """Check every string in a tool result -> (clean_result, blocks)."""
    blocks = []

    def walk(value):
        if isinstance(value, str):
            return filter_text(value, blocks)
        if isinstance(value, dict):
            return {walk(key): walk(item) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item) for item in value]
        return value

    return walk(result), blocks