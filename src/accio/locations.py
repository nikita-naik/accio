"""Location priority rules: which places to favour, demote, or drop.

The owner's preferences (preferred terms, low-priority terms, the country to
exclude, and the size of the bonus and penalty) are data, read from the
targets file. What this module knows in code is only geography: how to tell
that a location string names a place in the United States.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

PREFERRED = "preferred"
NEUTRAL = "neutral"
LOW_PRIORITY = "low priority"
EXCLUDED = "excluded"

# Best-placed first; used to choose which posting of a merged role to keep.
TIER_RANK = {PREFERRED: 0, NEUTRAL: 1, LOW_PRIORITY: 2, EXCLUDED: 3}

DEFAULT_PREFERRED_BONUS = 5.0
DEFAULT_LOW_PRIORITY_PENALTY = 5.0


# --- What counts as a US location -------------------------------------------

US_STATE_ABBREVIATIONS = (
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS "
    "MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV "
    "WI WY DC"
).split()

# "Georgia" is left out on purpose: it is also a country. It counts as US
# only in the "Remote - Georgia" form (see _REMOTE_GEORGIA) or next to
# another US marker, which already makes the segment US.
US_STATE_NAMES = (
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
    "connecticut", "delaware", "florida", "hawaii", "idaho", "illinois",
    "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine", "maryland",
    "massachusetts", "michigan", "minnesota", "mississippi", "missouri",
    "montana", "nebraska", "nevada", "new hampshire", "new jersey",
    "new mexico", "new york", "north carolina", "north dakota", "ohio",
    "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina",
    "south dakota", "tennessee", "texas", "utah", "vermont", "virginia",
    "washington", "west virginia", "wisconsin", "wyoming",
    "district of columbia",
)

# Common US job-market cities and regions. Names shared with well-known
# non-US places (Paris, Cambridge, Birmingham, Richmond, Durham, Stamford,
# London) are left out, so they only count as US with a state marker.
US_PLACES = (
    "united states", "united states of america", "usa",
    "seattle", "boston", "austin", "chicago", "denver", "boulder", "atlanta",
    "los angeles", "dallas", "houston", "san antonio", "fort worth", "plano",
    "phoenix", "scottsdale", "tucson", "mountain view", "palo alto",
    "menlo park", "redwood city", "san mateo", "san carlos", "sunnyvale",
    "cupertino", "santa clara", "san jose", "oakland", "berkeley",
    "san diego", "irvine", "sacramento", "bellevue", "redmond", "miami",
    "tampa", "orlando", "philadelphia", "pittsburgh", "detroit", "ann arbor",
    "minneapolis", "portland", "raleigh", "charlotte", "nashville",
    "salt lake city", "lehi", "provo", "las vegas", "baltimore", "columbus",
    "cleveland", "cincinnati", "indianapolis", "milwaukee", "st. louis",
    "st louis", "kansas city", "new orleans", "honolulu", "brooklyn",
    "manhattan", "jersey city", "hoboken", "arlington", "reston", "mclean",
    "tysons",
    "bay area", "silicon valley", "pacific northwest", "midwest",
)

# Uppercase country codes: matched case-sensitively so the word "us" in
# free text is not read as the country.
_US_CODE = re.compile(r"(?<![A-Za-z])(?:US|USA|U\.S\.(?:A\.)?)(?![A-Za-z])")
_US_STATE_ABBREVIATION = re.compile(
    r",\s*(?:" + "|".join(US_STATE_ABBREVIATIONS) + r")(?![A-Za-z])"
)
_US_WORDS = re.compile(
    r"\b(?:" + "|".join(re.escape(word) for word in US_STATE_NAMES + US_PLACES) + r")\b"
)
_REMOTE_GEORGIA = re.compile(r"\bremote\s*[-–—:,(]?\s*georgia\b")

# Two-letter codes that are also US state abbreviations ("Berlin, DE",
# "Tel Aviv, IL", "Vancouver, BC, CA"): when one of these places is in the
# same segment, a ", XX" suffix is not read as a US state.
_NON_US_HINTS = re.compile(
    r"\b(?:canada|ontario|british columbia|quebec|alberta|toronto|vancouver|"
    r"montreal|ottawa|calgary|israel|tel aviv|germany|berlin|munich|hamburg|"
    r"india|bangalore|bengaluru|mumbai|delhi|colombia|bogota|argentina|"
    r"buenos aires|indonesia|jakarta|panama|morocco|malta|albania)\b"
)
_CANADIAN_PROVINCE_CODE = re.compile(r",\s*(?:ON|BC|QC|AB|MB|NS|NB|SK|PE|NL|YT|NT|NU)(?![A-Za-z])")

# A preferred term immediately qualified by a US state or Canada names a
# different place: "Cambridge, MA", "London, KY", "London, Ontario".
_FOREIGN_QUALIFIER = re.compile(
    r"\s*,\s*(?:(?:" + "|".join(US_STATE_ABBREVIATIONS + ["US", "USA", "ON"]) + r")(?![A-Za-z])"
    r"|(?i:(?:" + "|".join(re.escape(n) for n in (*US_STATE_NAMES, "georgia", "united states", "ontario", "canada")) + r")\b))"
)

# "Remote - New York" is a remote role in the state, not a place in the city.
_REMOTE_PREFIX = re.compile(r"\bremote\s*[-–—:,(]?\s*$")

# Segments made only of these words say nothing about where the role is
# ("Remote", "N/A", "Remote-Friendly (Travel-Required)").
_VAGUE_WORDS = {
    "remote", "hybrid", "friendly", "travel", "required", "anywhere", "n", "a",
    "na", "onsite", "on", "site", "in", "office", "flexible", "first",
    "optional", "work", "from", "home", "wfh", "or", "and",
}

# " or " / " Or " separate places; uppercase "OR" is Oregon ("Salem, OR").
_SEGMENT_SEPARATORS = re.compile(r"\s*[;|/\n]\s*|\s+(?:or|Or)\s+")

_SUPPORTED_EXCLUDE_COUNTRIES = {
    "united states": "united states",
    "united states of america": "united states",
    "us": "united states",
    "usa": "united states",
    "u.s.": "united states",
    "u.s.a.": "united states",
}


def _is_us_segment(segment: str) -> bool:
    folded = segment.casefold()
    if _US_CODE.search(segment) or _US_WORDS.search(folded) or _REMOTE_GEORGIA.search(folded):
        return True
    if _US_STATE_ABBREVIATION.search(segment):
        return not (_NON_US_HINTS.search(folded) or _CANADIAN_PROVINCE_CODE.search(segment))
    return False


def _is_vague(segment: str) -> bool:
    return set(re.findall(r"[a-z]+", segment.casefold())) <= _VAGUE_WORDS


def _offers_non_us_place(segment: str) -> bool:
    """A segment that is concrete and not US, or that names a well-known
    non-US place alongside US ones in a comma list ("Chicago, Toronto")."""
    if _NON_US_HINTS.search(segment.casefold()):
        return True
    return not _is_us_segment(segment) and not _is_vague(segment)


# --- The owner's rules -------------------------------------------------------


@dataclass(frozen=True)
class LocationRules:
    preferred: list[str] = field(default_factory=list)
    low_priority: list[str] = field(default_factory=list)
    exclude_country: str | None = None
    preferred_bonus: float = DEFAULT_PREFERRED_BONUS
    low_priority_penalty: float = DEFAULT_LOW_PRIORITY_PENALTY

    def __post_init__(self) -> None:
        if self.exclude_country is not None:
            if self.exclude_country.strip().casefold() not in _SUPPORTED_EXCLUDE_COUNTRIES:
                raise ValueError(
                    f"exclude_country {self.exclude_country!r} is not supported; "
                    "only 'United States' is recognised"
                )
        if self.preferred_bonus < 0 or self.low_priority_penalty < 0:
            raise ValueError(
                "preferred_bonus and low_priority_penalty must be zero or more "
                "(the penalty is subtracted)"
            )


@lru_cache(maxsize=None)
def _term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"\b{re.escape(term.casefold())}\b")


def _names_preferred_place(segment: str, terms: list[str]) -> bool:
    folded = segment.casefold()
    for term in terms:
        for match in _term_pattern(term).finditer(folded):
            if not _FOREIGN_QUALIFIER.match(segment, match.end()):
                return True
    return False


def _names_low_priority_place(segment: str, terms: list[str]) -> bool:
    folded = segment.casefold()
    for term in terms:
        for match in _term_pattern(term).finditer(folded):
            if not _REMOTE_PREFIX.search(folded[: match.start()]):
                return True
    return False


def classify_location(location: str | None, rules: LocationRules | None) -> str:
    """Return PREFERRED, NEUTRAL, LOW_PRIORITY or EXCLUDED for a location.

    A multi-location string is split on ';', '|', '/', newlines and " or ".
    Any preferred place wins; otherwise any low-priority place named as a
    place (not "Remote - <term>"); otherwise the posting is excluded when it
    names the excluded country and offers nothing else concrete (only other
    US places or vague segments such as "Remote"). A well-known non-US city
    in a comma list ("Chicago, Toronto") counts as something else concrete.
    """
    if rules is None:
        return NEUTRAL
    segments = _SEGMENT_SEPARATORS.split(location or "")
    if any(_names_preferred_place(segment, rules.preferred) for segment in segments):
        return PREFERRED
    if any(_names_low_priority_place(segment, rules.low_priority) for segment in segments):
        return LOW_PRIORITY
    if rules.exclude_country is not None:
        if any(_is_us_segment(segment) for segment in segments) and not any(
            _offers_non_us_place(segment) for segment in segments
        ):
            return EXCLUDED
    return NEUTRAL


def location_adjustment(tier: str, rules: LocationRules | None) -> float:
    if rules is None:
        return 0.0
    if tier == PREFERRED:
        return rules.preferred_bonus
    if tier == LOW_PRIORITY:
        return -rules.low_priority_penalty
    return 0.0
