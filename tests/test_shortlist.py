from datetime import date

from accio.locations import LocationRules
from accio.models import JobPosting
from accio.scoring import ScoredPosting
from accio.shortlist import drop_excluded_locations, merge_same_role, select_shortlist

RULES = LocationRules(
    preferred=["Springfield"], low_priority=["Gotham"], exclude_country="United States",
)


def _scored(
    title: str, score: float, location: str = "Paris, France", company: str = "Acme",
) -> ScoredPosting:
    posting = JobPosting(
        source="greenhouse", company=company, title=title, department="Solutions",
        location=location, url=f"https://x/{company}/{title}/{location}",
        posted_date=date(2026, 11, 26),
    )
    return ScoredPosting(posting=posting, score=score, reasons=["list match: +3.0"])


def test_drop_excluded_locations_removes_only_excluded():
    kept = _scored("A", 5, "Springfield")
    low = _scored("B", 4, "Gotham")
    dropped = _scored("C", 9, "Austin, TX")

    assert drop_excluded_locations([dropped, kept, low], RULES) == [kept, low]


def test_drop_excluded_locations_without_rules_keeps_everything():
    items = [_scored("A", 5, "Austin, TX")]

    assert drop_excluded_locations(items, None) == items


def test_merge_same_role_keeps_best_placed_and_records_other_locations():
    paris = _scored("Solutions Architect", 12, "Paris, France")
    gotham = _scored("Solutions Architect", 14, "Gotham")
    springfield = _scored("Solutions Architect", 10, "Springfield")

    merged = merge_same_role([gotham, paris, springfield], RULES)

    assert len(merged) == 1
    assert merged[0].posting.location == "Springfield"
    assert merged[0].score == 10
    # Others are listed best-placed first.
    assert merged[0].posting.other_locations == ("Paris, France", "Gotham")
    assert merged[0].posting.url == springfield.posting.url


def test_merge_same_role_breaks_location_ties_by_score():
    low = _scored("Solutions Architect", 8, "Paris, France")
    high = _scored("Solutions Architect", 11, "Dublin")

    merged = merge_same_role([low, high], RULES)

    assert merged[0].posting.location == "Dublin"
    assert merged[0].posting.other_locations == ("Paris, France",)


def test_merge_same_role_compares_titles_case_insensitively_with_whitespace_collapsed():
    a = _scored("Solutions  Architect ", 10, "Dublin")
    b = _scored("solutions architect", 9, "Munich")

    assert len(merge_same_role([a, b], RULES)) == 1


def test_merge_same_role_keeps_different_companies_and_titles_apart():
    items = [
        _scored("Solutions Architect", 10, company="Acme"),
        _scored("Solutions Architect", 9, company="Globex"),
        _scored("Deployment Strategist", 8, company="Acme"),
    ]

    assert len(merge_same_role(items, RULES)) == 3


def test_merge_same_role_does_not_repeat_identical_locations():
    a = _scored("Solutions Architect", 10, "Dublin")
    b = _scored("Solutions Architect", 9, "Dublin")
    c = _scored("Solutions Architect", 8, "Munich")

    merged = merge_same_role([a, b, c], RULES)

    assert merged[0].posting.other_locations == ("Munich",)


def test_merge_same_role_returns_score_order_and_works_without_rules():
    items = [
        _scored("Role A", 5, "Gotham"),
        _scored("Role B", 9, "Dublin"),
        _scored("Role A", 7, "Munich"),
    ]

    merged = merge_same_role(items, None)

    assert [(s.posting.title, s.score) for s in merged] == [("Role B", 9), ("Role A", 7)]
    assert merged[1].posting.other_locations == ("Gotham",)


def test_select_shortlist_caps_roles_per_company_and_returns_the_rest():
    items = [_scored(f"Acme {i}", 20 - i, company="Acme") for i in range(4)]
    items += [_scored(f"Globex {i}", 10 - i, company="Globex") for i in range(3)]

    shortlist, rest = select_shortlist(items, size=4, per_company_cap=2)

    assert [s.posting.title for s in shortlist] == ["Acme 0", "Acme 1", "Globex 0", "Globex 1"]
    assert [s.posting.title for s in rest] == ["Acme 2", "Acme 3", "Globex 2"]


def test_select_shortlist_stops_at_size():
    items = [_scored(f"Role {i}", 10 - i, company=f"Co {i}") for i in range(5)]

    shortlist, rest = select_shortlist(items, size=3, per_company_cap=10)

    assert len(shortlist) == 3
    assert [s.posting.title for s in rest] == ["Role 3", "Role 4"]
