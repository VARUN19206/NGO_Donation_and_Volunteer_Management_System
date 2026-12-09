"""Small input checks shared by several forms."""
import re

PHONE_RE = re.compile(r"^\+?\d{10,13}$")
CITY_RE = re.compile(r"^[A-Za-z][A-Za-z .'\-]{1,78}[A-Za-z.]$")


def clean_phone(text):
    """Return the phone number without spaces or dashes, or None if it is not valid.
    Accepts 10 digits (6-9 first for Indian mobiles when 10 digits) with an optional +91 or 91 prefix."""
    cleaned = re.sub(r"[\s\-()]", "", text or "")
    if not PHONE_RE.match(cleaned):
        return None
    digits = cleaned.lstrip("+")
    if len(digits) == 10 and digits[0] not in "6789":
        return None
    return cleaned


def clean_city(text):
    """Return the city/area name with tidy spacing, or None if it is not valid."""
    value = " ".join((text or "").split())
    return value if CITY_RE.match(value) else None


def same_place(a, b):
    """True when two city names are the same, ignoring capital letters and extra spaces."""
    return bool(a) and bool(b) and " ".join(a.lower().split()) == " ".join(b.lower().split())


def place_matches(city, *texts):
    """True when the city name appears as a whole word in any of the texts (capitals and spacing ignored).
    This is a text match, not a distance: 'Shivamogga' matches 'Gandhi Bazaar, Shivamogga'."""
    import re
    city = " ".join((city or "").lower().split())
    if not city:
        return False
    pattern = r"(?<!\w)" + re.escape(city) + r"(?!\w)"
    return any(re.search(pattern, " ".join((t or "").lower().split())) for t in texts)
