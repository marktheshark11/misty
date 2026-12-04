"""Turning a scripted line into what Misty actually says."""
import re


def format_say(text, name="", personal=False):
    """Substitute `{name}` when `personal` and `name` is given; otherwise drop it cleanly."""
    s = str(text or "")
    if "{name}" not in s:
        return s
    n = str(name or "").strip() if personal else ""
    if n:
        return re.sub(r"\{name\}", lambda _: n, s).strip()
    s = re.sub(r"(^|[.!?]\s*)\{name\}[,:\s]*(\S)", lambda m: m.group(1) + m.group(2).upper(), s)
    s = re.sub(r"\s*,\s*\{name\}(?=[,.!?]|\s|$)", "", s)
    s = re.sub(r"\s*\{name\}\s*", lambda m: " " if m.group(0).startswith(" ") and m.group(0).endswith(" ") else "", s)
    return s.strip()
