import pytest

from accio.locations import (
    EXCLUDED,
    LOW_PRIORITY,
    NEUTRAL,
    PREFERRED,
    LocationRules,
    classify_location,
    location_adjustment,
)

# Placeholder-style rules mirroring the owner's real shape: a preferred
# country, two low-priority US cities, and the rest of the US excluded.
RULES = LocationRules(
    preferred=["London", "United Kingdom", "UK", "England", "Scotland", "Cambridge"],
    low_priority=["New York City", "New York", "NYC", "San Francisco", "SF"],
    exclude_country="United States",
)


@pytest.mark.parametrize(
    "location",
    [
        "London, United Kingdom",
        "London, UK",
        "London",
        "Remote - United Kingdom",
        "Cambridge",
        "Cambridge, England",
        # Any UK location wins, even alongside US ones.
        "London; New York, NY",
        "Cambridge, MA; London",
        "London, UK, New York, NY",
    ],
)
def test_uk_locations_are_preferred(location):
    assert classify_location(location, RULES) == PREFERRED


@pytest.mark.parametrize(
    "location",
    [
        "Paris, France",
        "Dublin",
        "N/A",
        "",
        "Japan",
        "Australia",
        "Melbourne, Australia; Sydney, Australia",
        "Toronto, Canada",
        "Vancouver, BC, CA",
        "Mexico | Mexico City",
        "Munich",
        "Berlin, DE",
        "Tel Aviv, IL",
        "Remote - Sweden",
        "Sao Paulo / SP / Brazil",
        "Tbilisi, Georgia",
        "Georgia",
        "Paris",
        "Remote",
        # A non-US option keeps a posting that also lists US places.
        "Toronto, Canada; Remote - US",
        "Chicago, Toronto",
        "Toronto or Chicago",
        "Remote in the US, Chicago, Toronto",
    ],
)
def test_non_us_and_unrecognised_locations_are_neutral(location):
    assert classify_location(location, RULES) == NEUTRAL


@pytest.mark.parametrize(
    "location",
    [
        "San Francisco",
        "San Francisco, CA",
        "San Francisco, CA, Chicago, IL, New York, NY",
        "NYC, SF, Chi, Remote",
        "New Jersey; New York City, New York; Remote - New York",
        "New York, NY",
        "South San Francisco, CA",
    ],
)
def test_nyc_and_san_francisco_are_low_priority(location):
    assert classify_location(location, RULES) == LOW_PRIORITY


@pytest.mark.parametrize(
    "location",
    [
        "Remote - New York",
        "Remote - California",
        "Remote - US",
        "Remote - Texas",
        "Atlanta, Georgia; Remote - Colorado; Remote - Texas",
        "United States",
        "USA",
        "Northeast - United States",
        "Washington DC",
        "Washington, D.C.",
        "Seattle, Washington",
        "Austin, Texas; Chicago, Illinois; Dallas, Texas; Phoenix, Arizona; United States",
        "San Carlos, CA",
        "Austin, TX",
        "Paris, TX",
        "Cambridge, MA",
        "London, KY",
        "Chicago",
        "Remote - Georgia",
        "Remote (US)",
        # Seen on real boards: a remote qualifier is not a non-US option.
        "Remote-Friendly (Travel-Required) |  Washington, DC",
        "Chicago, Remote",
        "Tysons",
        # "OR" is Oregon, not a separator.
        "Salem, OR",
        "Salem, OR or Remote",
    ],
)
def test_other_us_locations_are_excluded(location):
    assert classify_location(location, RULES) == EXCLUDED


def test_no_rules_means_everything_is_neutral():
    assert classify_location("Austin, TX", None) == NEUTRAL
    assert classify_location("London", None) == NEUTRAL


def test_rules_without_exclude_country_keep_us_locations_neutral():
    rules = LocationRules(preferred=["London"], low_priority=["San Francisco"])
    assert classify_location("Austin, TX", rules) == NEUTRAL
    assert classify_location("San Francisco", rules) == LOW_PRIORITY
    assert classify_location("London", rules) == PREFERRED


def test_matching_is_case_insensitive_and_word_bounded():
    rules = LocationRules(preferred=["uk"], low_priority=[])
    assert classify_location("Remote - UK", rules) == PREFERRED
    assert classify_location("Ukraine", rules) == NEUTRAL


def test_location_adjustment_uses_configured_sizes():
    rules = LocationRules(
        preferred=["London"], low_priority=["NYC"],
        preferred_bonus=7.0, low_priority_penalty=2.5,
    )
    assert location_adjustment(PREFERRED, rules) == 7.0
    assert location_adjustment(LOW_PRIORITY, rules) == -2.5
    assert location_adjustment(NEUTRAL, rules) == 0.0


def test_location_adjustment_defaults_are_plus_and_minus_five():
    assert location_adjustment(PREFERRED, RULES) == 5.0
    assert location_adjustment(LOW_PRIORITY, RULES) == -5.0


def test_unsupported_exclude_country_is_rejected():
    with pytest.raises(ValueError):
        LocationRules(preferred=[], low_priority=[], exclude_country="Narnia")


def test_exclude_country_accepts_common_spellings():
    for spelling in ("United States", "united states", "US", "USA"):
        rules = LocationRules(preferred=[], low_priority=[], exclude_country=spelling)
        assert classify_location("Austin, TX", rules) == EXCLUDED
