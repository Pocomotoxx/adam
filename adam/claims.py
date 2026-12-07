"""Deterministic check of the numbers, dates and identifiers in model text.

A number that matters (a percentage, a decimal, a value of 100 or more, a year) must
appear in the context the model was given, exactly or rounded the way the text rounds
it. Hex identifiers in the text must be known identifiers. The check uses only regular
expressions and exact decimal arithmetic. It never calls a model.

Small whole numbers are ignored: they are usually counts or days that the model derived
itself. Derived values such as sums or differences are not recognised, so they are
reported as unsupported. The default mode only reports; it never rejects.
"""
import re
from decimal import Decimal

from .core import stable_json

HEX_ID = re.compile(r"\b[0-9a-f]{32}\b")
ISO_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
SEPARATORS = "   "
NUMBER = re.compile(
    r"(?<![\w.,])(?P<int>\d{1,3}(?:[   ]\d{3})+|\d+)(?:(?P<sep>[.,])(?P<frac>\d+))?"
    r"(?P<scale>\s?(?:ezer|millió|milliárd|thousand|million|billion))?(?P<percent>\s?(?:%|százalék))?",
    re.IGNORECASE,
)
SCALES = {"ezer": 10 ** 3, "thousand": 10 ** 3, "millió": 10 ** 6, "million": 10 ** 6,
          "milliárd": 10 ** 9, "billion": 10 ** 9}
MAX_REPORTED = 10
# Text the model wrote itself. It is part of the context but cannot support a number, otherwise a
# number invented once would count as supported the next day.
MODEL_WRITTEN = ("prior_analyses", "analysis")


def readings(match):
    """Every plausible value of a matched number, with the size of one unit in its last digit."""
    whole = re.sub(f"[{SEPARATORS}]", "", match["int"])
    scale = Decimal(SCALES.get((match["scale"] or "").strip().lower(), 1))
    percent = bool(match["percent"])
    options = []
    if match["frac"] is None:
        value = Decimal(whole)
        unit = Decimal(1)
        trailing = len(whole) - len(whole.rstrip("0"))
        if scale == 1 and not percent and value >= 1000 and trailing >= 2:
            unit = Decimal(10) ** trailing
        options.append((value, unit))
    else:
        frac = match["frac"]
        options.append((Decimal(f"{whole}.{frac}"), Decimal(1).scaleb(-len(frac))))
        if len(frac) == 3 and match["sep"] in ".,":  # 1,000 or 3.500 may be a thousands separator
            options.append((Decimal(whole + frac), Decimal(1)))
    return [(value * scale, unit * scale, percent) for value, unit in options]


def significant(value, unit, percent, decimals_given):
    return percent or decimals_given or value >= 100 or unit > 1


def strip_noise(text):
    return ISO_DATE.sub(" ", HEX_ID.sub(" ", text))


def numbers(text):
    return [(match, readings(match)) for match in NUMBER.finditer(strip_noise(text))]


def supported(options, percent, corpus):
    for value, unit, _ in options:
        tolerance = unit / 2
        for candidate in corpus:
            if abs(candidate - value) <= tolerance or (percent and abs(candidate * 100 - value) <= tolerance):
                return True
    return False


def check(texts, context, known_ids=None):
    """Return how many significant claims were checked and which were not found in the context."""
    if isinstance(context, dict):
        context = {key: value for key, value in context.items() if key not in MODEL_WRITTEN}
    serialized = stable_json(context)
    corpus = {value for _, options in numbers(serialized) for value, _, _ in options}
    dates = set(ISO_DATE.findall(serialized))
    corpus |= {Decimal(date[:4]) for date in dates}
    checked, unsupported, unknown_ids = 0, [], 0
    for text in texts:
        for identifier in HEX_ID.findall(text):
            if known_ids is not None and identifier not in known_ids:
                unknown_ids += 1
        for date in ISO_DATE.findall(text):
            checked += 1
            if date not in dates:
                unsupported.append(date)
        for match, options in numbers(text):
            decimals_given = match["frac"] is not None and len(match["frac"]) != 3
            value, unit, percent = options[0]
            if not significant(value, unit, percent, decimals_given):
                continue
            checked += 1
            if not supported(options, percent, corpus):
                unsupported.append(match.group(0).strip())
    unique = list(dict.fromkeys(unsupported))
    return {"checked": checked, "unsupported": unique[:MAX_REPORTED], "unsupported_count": len(unique),
            "unknown_ids": unknown_ids}
