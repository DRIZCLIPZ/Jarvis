"""
Time parsing for reminders and alarms (used by jarvis_extras).
  "remind me in 20 minutes to save my game"
  "remind me at 7 to publish my update"      (picks the next 7 o'clock)
  "remind me tomorrow at 9am to study"
  "set an alarm for 7:30 am" / "wake me up at 7"
"""

import datetime as dt
import re

NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
       "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
       "forty": 40, "forty five": 45, "fifty": 50, "half an": 0.5, "half": 0.5}


def _num(s):
    s = s.strip().lower()
    try:
        return float(s)
    except ValueError:
        return NUM.get(s)


def parse_clock(text, now=None):
    """'7', '7pm', '7:30 am', '19:00', 'noon' -> next matching datetime (today or tomorrow)."""
    now = now or dt.datetime.now()
    t = text.lower().strip()
    if t in ("noon", "midday"):
        h, m, ap = 12, 0, "pm"
    elif t == "midnight":
        h, m, ap = 0, 0, "am"
    else:
        mt = re.fullmatch(r"(\d{1,2})(?::|\.)?(\d{2})?\s*(am|pm|a\.m\.|p\.m\.|in the morning|in the evening|tonight)?", t)
        if not mt:
            return None
        h, m = int(mt.group(1)), int(mt.group(2) or 0)
        ap = (mt.group(3) or "").replace(".", "")
        if ap in ("in the morning",):
            ap = "am"
        if ap in ("in the evening", "tonight"):
            ap = "pm"
        if h > 23 or m > 59:
            return None
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    cand = now.replace(hour=h % 24, minute=m, second=0, microsecond=0)
    if ap or h >= 13 or h == 0:
        if cand <= now:
            cand += dt.timedelta(days=1)
        return cand
    # no am/pm: choose the next time it's h o'clock (morning or evening)
    for extra in (0, 12, 24):
        c = now.replace(hour=(h + extra) % 24, minute=m, second=0, microsecond=0) + \
            dt.timedelta(days=(h + extra) // 24)
        if c > now:
            return c
    return cand + dt.timedelta(days=1)


def parse_reminder(cmd, now=None):
    """Returns (when, text, kind) or None. kind is 'reminder' or 'alarm'."""
    now = now or dt.datetime.now()
    c = cmd.lower().strip(" .?!")
    # alarms
    m = re.match(r"(?:set (?:an |my |the )?alarm (?:for |at )?|wake me (?:up )?(?:at )?)(tomorrow (?:at )?)?(.+)", c)
    if m:
        spec = m.group(2).replace("o'clock", "").strip()
        if not re.search(r"am|pm|a\.m|p\.m|morning|evening|tonight|noon|midnight", spec):
            mh = re.match(r"(\d{1,2})", spec)
            if mh and int(mh.group(1)) < 12:
                spec += " am"                    # alarms without am/pm mean the morning
        when = parse_clock(spec, now)
        if when and m.group(1) and when.date() == now.date():
            when += dt.timedelta(days=1)
        return (when, "Wake up, sir!", "alarm") if when else None
    m = re.match(r"remind me (?:to |about )?(.*)", c)
    if not m:
        return None
    rest = m.group(1)
    when, text = None, rest
    # "in 20 minutes" / "in an hour" / "in 2 hours and 10 minutes"
    mi = re.search(r"\bin (\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|"
                   r"forty five|forty|fifty|half an|half) ?(second|sec|minute|min|hour|hr)s?\b", rest)
    if mi:
        n = _num(mi.group(1)) or 1
        unit = mi.group(2)
        secs = n * (3600 if unit.startswith(("hour", "hr")) else 60 if unit.startswith("min") else 1)
        when = now + dt.timedelta(seconds=secs)
        text = (rest[:mi.start()] + rest[mi.end():])
    else:
        clock = r"(\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)?|noon|midnight)(?: o'clock)?"
        ma = (re.search(r"\b(tomorrow )?at " + clock + r"( tomorrow)?\b", rest)                    # "at 6"
              or re.search(r"\b(tomorrow )?(\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)|noon|midnight)( tomorrow)?\b", rest)
              or re.search(r"\b(tomorrow )" + clock + r"()\b", rest))
        if ma:
            when = parse_clock(ma.group(2), now)
            if when and (ma.group(1) or ma.group(3)) and when.date() == now.date():
                when += dt.timedelta(days=1)
            text = rest[:ma.start()] + rest[ma.end():]
    if not when:
        return None
    text = re.sub(r"\s+", " ", re.sub(r"^\s*(?:to|that|about)\s+|\s+(?:to|at|on)\s*$", "", text.strip())).strip(" ,.")
    text = re.sub(r"^(?:to|that|about) ", "", text)
    return when, (text or "your reminder"), "reminder"


def say_when(when, now=None):
    now = now or dt.datetime.now()
    clock = when.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
    if when.date() == now.date():
        mins = (when - now).total_seconds() / 60
        if mins < 60:
            return f"in {max(1, round(mins))} minute{'s' if round(mins) != 1 else ''}"
        return "at " + clock
    if when.date() == now.date() + dt.timedelta(days=1):
        return "tomorrow at " + clock
    return when.strftime("%A at ") + clock
