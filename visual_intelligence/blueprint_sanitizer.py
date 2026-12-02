"""Makes template text code-safe: no phone numbers, e-mail addresses, URLs, street addresses or business/owner names of ONE
site may reach a blueprint. Recurring specifics become placeholders a generator fills in: {phone}, {email}, {website},
{address}, {owner_name}, {business_name}, {years}, {rating}, {review_count}, {customer_count}."""

import re
from typing import Callable, Collection, Optional

PLACEHOLDER_PATTERN = re.compile(r"\{[a-z_]+\}")
MIN_NAME_LENGTH_CHARS = 4
MIN_TEXT_LETTER_COUNT = 2

# Words that appear on every service site (buttons, forms, widgets) and say nothing about the domain.
UI_STOP_WORDS = frozenset(
    (
        "שלח שלחו שליחה קשר עכשיו מעל שנה שנים שנות צרו צור התקשרו חייגו לחצו לחץ כאן פרטים השאירו טלפון "
        "וואטסאפ בוואטסאפ whatsapp קרא עוד אחד"
    ).split()
)

# Israeli phone numbers (mobile, landline, +972), star numbers (*1234) and 1-700 / 1-800 / 1-599 lines.
PHONE_PATTERN = re.compile(
    r"(?<![\d.])(?:\+?972[-\s]?|0)(?:5\d|[2-4]|[7-9])[-\s]?\d{3}[-\s]?\d{4}(?!\d)"
    r"|(?<!\d)1[-\s]?(?:700|800|599)[-\s]?\d{3}[-\s]?\d{3}(?!\d)"
    r"|(?<![\w*])\*\d{3,4}(?!\d)"
)
EMAIL_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
WEBSITE_PATTERN = re.compile(r"https?://\S+|www\.\S+|\b[A-Za-z0-9-]+\.(?:co\.il|org\.il|muni\.il|com|net|org|il)\b", re.IGNORECASE)
ADDRESS_PATTERN = re.compile(
    r"(?:רחוב|רח['׳]|שד['׳]|שדרות|דרך|כיכר)\s+[֐-׿\"'׳\-]+(?:\s+[֐-׿\"'׳\-]+){0,2}\s+\d{1,3}[א-ת]?"
)
OWNER_TITLE_PATTERN = re.compile(r"(?:ד\"ר|ד״ר|דר['׳]|עו\"ד|עו״ד|פרופ['׳]|מר|גב['׳])\s+[֐-׿]{2,}(?:\s+[֐-׿]{2,})?")
# A full integer in front of "years" ('20', '120', '20+'); not capped at two digits.
YEARS_PATTERN = re.compile(r"\d+\+?(?=\s*(?:שנות|שנים|שנה)\b)")
# Decimal ratings ('4.9', '5.0', '4,8') are matched BEFORE any punctuation is stripped, otherwise the dot disappears.
RATING_PATTERN = re.compile(
    r"(?<=דירוג\s)[1-5](?:[.,]\d)?(?!\d)|(?<=גוגל\s)[1-5](?:[.,]\d)?(?!\d)|(?<![\d.,])[1-5][.,]\d(?!\d)(?=\s*(?:ב?גוגל|כוכבים|★|/\s*5))"
)
REVIEW_COUNT_PATTERN = re.compile(r"\d{2,5}\+?(?=\s*(?:ביקורות|המלצות|חוות דעת))")
CUSTOMER_COUNT_PATTERN = re.compile(r"\d{2,6}\+?(?=\s*(?:לקוחות|לקוחות מרוצים|משפחות))")

HEBREW_LETTER_PATTERN = re.compile(r"[֐-׿]")
ADJACENT_DUPLICATE_PLACEHOLDER_PATTERN = re.compile(r"(\{[a-z_]+\})(?:\s+\1)+")  # '{phone} {phone} ...' -> '{phone} ...'
# A first name glued to a phone CTA: '{phone} -אנדריי' (one Hebrew word after a dash/colon at the very end of the text).
TRAILING_NAME_AFTER_PHONE_PATTERN = re.compile(r"(?P<phone>\{phone\})\s*[-–—:|·]\s*(?P<word>[֐-׿][֐-׿'׳\"]{1,11})\s*$")

GENERIC_H1_PHRASES = frozenset(
    {"הנה אנחנו", "דף הבית", "דף הבית-מבצעים", "דף הבית - מבצעים", "ברוכים הבאים", "ברוכים הבאים לאתר", "home", "welcome", "untitled", "אתר חדש"}
)
MIN_H1_LETTER_COUNT = 6


def find_placeholder_names(text: str) -> set[str]:
    """{city} -> 'city'."""
    return {placeholder[1:-1] for placeholder in PLACEHOLDER_PATTERN.findall(text)}


def count_letters(text: str) -> int:
    return len(re.findall(r"[֐-׿A-Za-z]", PLACEHOLDER_PATTERN.sub("", text)))


def is_generic_h1(h1_text: str) -> bool:
    """Placeholders and welcome lines carry no conversion pattern: they are not examples worth copying."""
    normalized_text = re.sub(r"\s+", " ", h1_text).strip(" -–|·.!").lower()
    return normalized_text in GENERIC_H1_PHRASES or count_letters(normalized_text) < MIN_H1_LETTER_COUNT


def collect_known_names(business_name: str, normalized_domain: str) -> set[str]:
    """Names that identify ONE business: the full name, its first segment ('X | tagline' -> 'X') and the domain stem."""
    names = {business_name.strip()}
    names.add(re.split(r"[|–—·:]| - ", business_name)[0].strip())
    domain_stem = normalized_domain.split(".")[0]
    names.add(domain_stem)
    return {name for name in names if len(name) >= MIN_NAME_LENGTH_CHARS}


def parameterize_text(text: str, known_names: Collection[str] = ()) -> str:
    """Specific values -> placeholders. E-mail addresses and URLs go FIRST (a business name inside 'info@name.co.il' must not
    break them apart), then business names, then phones, addresses, owner names and finally the numbers."""
    parameterized_text = EMAIL_PATTERN.sub("{email}", text)
    parameterized_text = WEBSITE_PATTERN.sub("{website}", parameterized_text)
    for name in sorted(known_names, key=len, reverse=True):  # longest first: 'X | tagline' before 'X'
        parameterized_text = re.sub(re.escape(name), "{business_name}", parameterized_text, flags=re.IGNORECASE)
    for pattern, placeholder in (
        (PHONE_PATTERN, "{phone}"),
        (ADDRESS_PATTERN, "{address}"),
        (OWNER_TITLE_PATTERN, "{owner_name}"),
        (RATING_PATTERN, "{rating}"),
        (REVIEW_COUNT_PATTERN, "{review_count}"),
        (CUSTOMER_COUNT_PATTERN, "{customer_count}"),
        (YEARS_PATTERN, "{years}"),
    ):
        parameterized_text = pattern.sub(placeholder, parameterized_text)
    parameterized_text = re.sub(r"\s+", " ", parameterized_text).strip()
    parameterized_text = ADJACENT_DUPLICATE_PLACEHOLDER_PATTERN.sub(r"\1", parameterized_text)
    return TRAILING_NAME_AFTER_PHONE_PATTERN.sub(_strip_trailing_first_name, parameterized_text)


def _strip_trailing_first_name(match: "re.Match[str]") -> str:
    """'{phone} -אנדריי' -> '{phone}'. A trailing UI word ('{phone} - עכשיו') is kept: it is copy, not a name."""
    return match.group(0) if match.group("word") in UI_STOP_WORDS else match.group("phone")


def has_hebrew_letters(text: str) -> bool:
    return HEBREW_LETTER_PATTERN.search(text) is not None


def has_unparameterized_pii(text: str, known_names: Collection[str] = ()) -> bool:
    """True when a phone, e-mail, URL, street address, owner title+name or known business name is still in the text."""
    text_without_placeholders = PLACEHOLDER_PATTERN.sub(" ", text)
    if any(pattern.search(text_without_placeholders) for pattern in (PHONE_PATTERN, EMAIL_PATTERN, WEBSITE_PATTERN, ADDRESS_PATTERN, OWNER_TITLE_PATTERN)):
        return True
    return any(re.search(re.escape(name), text_without_placeholders, re.IGNORECASE) for name in known_names)


def sanitize_template(
    text: str,
    known_names: Collection[str] = (),
    normalizer: Optional[Callable[[str], str]] = None,
    require_hebrew: bool = False,
) -> Optional[str]:
    """The parameterized text, or None when nothing meaningful is left (only placeholders), PII could not be removed or, with
    `require_hebrew`, the text has no Hebrew letter at all ('Message us').
    `normalizer` (for example punctuation clean-up) runs AFTER parameterization, so that '4.9' is a rating before its dot is lost."""
    parameterized_text = parameterize_text(text, known_names)
    if normalizer is not None:
        parameterized_text = normalizer(parameterized_text)
    if count_letters(parameterized_text) < MIN_TEXT_LETTER_COUNT or has_unparameterized_pii(parameterized_text, known_names):
        return None
    if require_hebrew and not has_hebrew_letters(PLACEHOLDER_PATTERN.sub("", parameterized_text)):
        return None
    return parameterized_text
