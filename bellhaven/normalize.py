"""Turn messy addresses, names and phones into forms that can be compared."""
import re

STREET_WORDS = {
    "street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "lane": "ln", "boulevard": "blvd",
    "pike": "pk", "court": "ct", "place": "pl", "parkway": "pkwy", "highway": "hwy", "circle": "cir",
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se",
}
FILLER = {"the", "of", "at", "and"}


def _words(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower().replace("&", " and ").replace("'", "")).split()


def street(text):
    return " ".join(STREET_WORDS.get(w, w) for w in _words(text))


def is_po_box(text):
    return bool(re.match(r"\s*p\.?\s*o\.?\s*box\b", text or "", re.I))


def name(text):
    """Same facility, different spelling -> same key. 'Health Care Centre of X' == 'Healthcare Center X'."""
    t = " ".join(_words(text)).replace("health care", "healthcare")
    t = re.sub(r"\bcentre\b", "center", t)
    t = re.sub(r"\brehab\b", "rehabilitation", t)
    return " ".join(w for w in t.split() if w not in FILLER)


def phone(text):
    return re.sub(r"\D", "", text or "")[-10:]


def zip5(text):
    return (text or "").strip()[:5]
