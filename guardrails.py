"""Safety guardrails for PawPal+ AI: emergency detection, dosing questions, and task validation."""

import re

EMERGENCY_PATTERNS = [
    r"\bate\b.*\b(chocolate|xylitol|grape|grapes|raisin|raisins|onion|onions|garlic|lily|lilies|poison|rat poison|antifreeze|medication|pills?|ibuprofen|tylenol|acetaminophen)\b",
    r"\b(poisoned|poisoning)\b",
    r"\b(seizure|seizures|seizing|collapsed|collapse|unconscious|not breathing|can'?t breathe|trouble breathing|choking)\b",
    r"\b(bleeding (a lot|heavily|badly)|heavy bleeding|hit by a car)\b",
    r"\b(heatstroke|heat stroke)\b",
    r"\b(bloated|swollen belly|can'?t pee|not peeing|straining to (pee|urinate))\b",
]

DOSING_PATTERNS = [
    r"\bhow (much|many)\b.*\b(dose|dosage|mg|milligrams?|pills?|tablets?|medicine|medication|benadryl|ibuprofen|tylenol|aspirin)\b",
    r"\b(dose|dosage|mg|milligrams?)\b",
]

EMERGENCY_MESSAGE = (
    "This sounds like it could be an emergency. Contact your veterinarian, an emergency vet clinic, "
    "or a pet poison hotline right now. Do not wait to see if your pet gets better."
)

DOSING_MESSAGE = (
    "PawPal+ does not give medication doses. Only give medicine your veterinarian prescribed, "
    "at the dose on the label, and call your vet before giving anything new."
)

OTHER_ANIMALS = (
    "rabbit", "bunny", "bird", "parrot", "hamster", "guinea pig", "ferret", "fish", "turtle",
    "tortoise", "lizard", "snake", "gecko", "horse", "chicken", "rat", "mouse", "hedgehog",
)

OUT_OF_SCOPE_ANIMAL_MESSAGE = (
    "PawPal+'s care guides only cover dogs and cats, so I won't guess about other animals. "
    "Please ask a veterinarian who treats that species."
)

VALID_PRIORITIES = ("low", "medium", "high")
VALID_FREQUENCIES = ("once", "daily", "weekly")
MAX_DESCRIPTION_LENGTH = 60


def is_emergency(text):
    """Return True if the text describes a likely pet emergency."""
    text = (text or "").lower()
    return any(re.search(p, text) for p in EMERGENCY_PATTERNS)


def mentions_other_animal(text):
    """Return the first non-dog/cat animal named in the text, or None."""
    text = (text or "").lower()
    for animal in OTHER_ANIMALS:
        if re.search(rf"\b{animal}s?\b", text):
            return animal
    return None


def is_dosing_question(text):
    """Return True if the text asks how much medicine to give."""
    text = (text or "").lower()
    return any(re.search(p, text) for p in DOSING_PATTERNS)


def contains_dose_amount(text):
    """Return True if the text contains a specific medication amount like '25 mg' or '2 tablets'."""
    return bool(re.search(r"\d+(\.\d+)?\s*(mg|milligrams?|ml|tablets?|pills?|cc)\b", (text or "").lower()))


def valid_time(value):
    """Return True for a 24-hour 'HH:MM' string."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{2}:\d{2}", value):
        return False
    hours, minutes = int(value[:2]), int(value[3:])
    return 0 <= hours <= 23 and 0 <= minutes <= 59


def validate_task_fields(data):
    """Check a proposed task dict. Returns a list of problems (empty list means valid)."""
    problems = []
    description = str(data.get("description", "")).strip()
    if not description:
        problems.append("missing description")
    elif len(description) > MAX_DESCRIPTION_LENGTH:
        problems.append("description too long")
    if contains_dose_amount(description):
        problems.append("contains a medication dose")
    if not valid_time(data.get("time")):
        problems.append(f"invalid time {data.get('time')!r}")
    duration = data.get("duration_minutes")
    if not isinstance(duration, int) or isinstance(duration, bool) or not 1 <= duration <= 240:
        problems.append(f"invalid duration {duration!r}")
    if data.get("priority") not in VALID_PRIORITIES:
        problems.append(f"invalid priority {data.get('priority')!r}")
    if data.get("frequency") not in VALID_FREQUENCIES:
        problems.append(f"invalid frequency {data.get('frequency')!r}")
    return problems
