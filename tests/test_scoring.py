# tests/test_scoring.py
from datetime import date

from accio.config import CompanyTarget, TargetConfig
from accio.models import JobPosting
from accio.scoring import rank_postings, score_posting


def _reason(scored, name: str) -> float:
    """The signed number on the reason line starting with `name`."""
    line = next(r for r in scored.reasons if r.startswith(name))
    return float(line.split(": ")[1].split()[0])


def _targets() -> TargetConfig:
    return TargetConfig(
        companies=[CompanyTarget(name="Anthropic")],
        locations=["London"],
        titles=["Solutions Architect"],
        departments=["Solutions"],
        minimum_compensation=150000,
    )


def test_list_matched_deployment_role_outranks_unmatched_ads_role():
    targets = _targets()
    today = date(2026, 11, 27)
    matched = JobPosting(
        source="greenhouse",
        company="Anthropic",
        title="Senior Solutions Architect, Deployment",
        department="Solutions",
        location="London",
        url="https://example.com/1",
        posted_date=date(2026, 11, 26),
    )
    unmatched = JobPosting(
        source="greenhouse",
        company="Acme Ads Co",
        title="Advertising Analyst",
        department="Advertising",
        location="Remote",
        url="https://example.com/2",
        posted_date=date(2026, 11, 26),
    )

    ranked = rank_postings([unmatched, matched], targets, today)

    assert ranked[0].posting is matched
    assert ranked[0].score > ranked[1].score


def test_fresh_posting_outscores_stale_otherwise_identical_posting():
    targets = _targets()
    today = date(2026, 11, 27)
    fresh = JobPosting(
        source="lever", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/fresh", posted_date=date(2026, 11, 26),
    )
    stale = JobPosting(
        source="lever", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/stale", posted_date=date(2026, 10, 1),
    )

    fresh_score = score_posting(fresh, targets, today).score
    stale_score = score_posting(stale, targets, today).score

    assert fresh_score > stale_score


def test_compensation_above_minimum_scores_higher_than_below():
    targets = _targets()
    today = date(2026, 11, 27)
    high_paying = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/high", posted_date=date(2026, 11, 26),
        compensation_text="£180k-£210k",
    )
    low_paying = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/low", posted_date=date(2026, 11, 26),
        compensation_text="£80k-£100k",
    )

    high_score = score_posting(high_paying, targets, today).score
    low_score = score_posting(low_paying, targets, today).score

    assert high_score > low_score


def test_reasons_are_human_readable_strings():
    targets = _targets()
    posting = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/1", posted_date=date(2026, 11, 26),
    )

    scored = score_posting(posting, targets, date(2026, 11, 27))

    assert len(scored.reasons) == 6
    assert all(isinstance(reason, str) for reason in scored.reasons)


def test_keyword_matching_respects_word_boundaries():
    """Test that keywords like 'ai' and 'ads' don't match inside unrelated words."""
    targets = _targets()
    today = date(2026, 11, 27)

    # "Retail" contains "ai" but should NOT get the AI boost
    retail_role = JobPosting(
        source="greenhouse", company="Anthropic", title="Retail Sales Associate",
        department="Sales", location="London",
        url="https://example.com/retail", posted_date=today,
    )

    # Role without "ai" substring
    no_ai_role = JobPosting(
        source="greenhouse", company="Anthropic", title="Sales Associate",
        department="Sales", location="London",
        url="https://example.com/sales", posted_date=today,
    )

    retail_scored = score_posting(retail_role, targets, today)
    no_ai_scored = score_posting(no_ai_role, targets, today)

    retail_domain = _reason(retail_scored, "role keywords")
    no_ai_domain = _reason(no_ai_scored, "role keywords")

    # Both should have same domain score (0.0) since neither has real keywords
    # If this fails, it means "ai" in "Retail" is triggering a false match
    assert retail_domain == no_ai_domain, f"'Retail' should not trigger 'ai' bonus. Retail={retail_domain}, No-AI={no_ai_domain}"


def test_overlapping_keywords_take_max_not_sum():
    """Test that overlapping keywords use the max weight, not the sum."""
    targets = _targets()
    today = date(2026, 11, 27)

    # Beyond the matched title "Solutions Architect", the title still says
    # "Deployment", which both keyword tables reward (3.0 and 4.0). One idea
    # is credited once, at its largest weight: 4.0, not 7.0.
    overlapping_role = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect, Deployment",
        department="Solutions", location="London",
        url="https://example.com/overlap", posted_date=today,
    )

    scored = score_posting(overlapping_role, targets, today)

    assert _reason(scored, "role keywords") == 4.0


def test_penalty_keyword_does_not_get_cancelled_by_positive_keyword():
    """Negative/penalty keywords must not be cancelled by a positive match in
    the same text. "Senior Advertising Solutions Architect" matches both
    "advertising" (-2.0) and "solutions" (3.0) in DOMAIN_PREFERENCE_KEYWORDS;
    the penalty must still drag the score down relative to a clean
    "Solutions Architect" title with no penalty keyword."""
    targets = _targets()
    today = date(2026, 11, 27)

    penalized = JobPosting(
        source="greenhouse", company="Anthropic",
        title="Senior Advertising Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/penalized", posted_date=date(2026, 11, 26),
    )
    clean = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/clean", posted_date=date(2026, 11, 26),
    )

    penalized_scored = score_posting(penalized, targets, today)
    clean_scored = score_posting(clean, targets, today)

    assert penalized_scored.score < clean_scored.score


def test_staffing_does_not_get_false_seniority_bonus_from_staff_substring():
    """'Staffing Coordinator' must not get seniority credit from a substring
    match of 'staff' inside 'Staffing' -- no real ladder keyword is present,
    so the delta against the 'senior' baseline should be neutral (0)."""
    targets = _targets()
    today = date(2026, 11, 27)
    posting = JobPosting(
        source="greenhouse", company="Anthropic", title="Staffing Coordinator",
        department="Solutions", location="London",
        url="https://example.com/staffing", posted_date=date(2026, 11, 26),
    )

    scored = score_posting(posting, targets, today)
    assert _reason(scored, "seniority step") == 0


def test_title_without_seniority_keyword_gets_neutral_not_penalized_delta():
    """A title with no explicit seniority ladder keyword at all (e.g. a plain
    'Solutions Architect' -- exactly the kind of target title this system
    looks for) must be treated as neutral relative to the 'senior' baseline,
    not penalized as if it were an explicit associate-level role."""
    targets = _targets()
    today = date(2026, 11, 27)
    posting = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/no-keyword", posted_date=date(2026, 11, 26),
    )

    scored = score_posting(posting, targets, today)
    assert _reason(scored, "seniority step") == 0


def test_director_title_in_unrelated_function_gets_no_seniority_bonus():
    """'Director' must not be treated as the top of the seniority ladder --
    a Director-titled role in a function totally unrelated to this user's
    background (e.g. accounting) must not get a seniority bonus just for
    the word 'Director', the same way a plain 'Solutions Architect' with no
    ladder keyword gets a neutral delta rather than a bonus or penalty."""
    targets = _targets()
    today = date(2026, 11, 27)
    posting = JobPosting(
        source="greenhouse", company="Anthropic",
        title="Director, Infrastructure Lease Accounting",
        department="Finance", location="San Francisco, CA",
        url="https://example.com/director-accounting", posted_date=date(2026, 11, 26),
    )

    scored = score_posting(posting, targets, today)
    assert _reason(scored, "seniority step") == 0


def test_senior_director_still_gets_credit_for_senior_keyword():
    """Removing 'director' from the ladder must not break titles that also
    contain a real ladder keyword alongside it -- 'Senior Director' should
    still score as 'senior' (delta 0 against the senior baseline), not drop
    to neutral-via-no-match for an unrelated reason."""
    targets = _targets()
    today = date(2026, 11, 27)
    posting = JobPosting(
        source="greenhouse", company="Anthropic",
        title="Senior Director, Solutions Architecture",
        department="Solutions", location="London",
        url="https://example.com/senior-director", posted_date=date(2026, 11, 26),
    )

    scored = score_posting(posting, targets, today)
    assert _reason(scored, "seniority step") == 0


def test_short_target_list_entry_does_not_false_match_inside_longer_word():
    """A short target list entry like 'US' must not match as a substring
    inside an unrelated longer word like 'Austin'."""
    targets = TargetConfig(
        companies=[CompanyTarget(name="Anthropic")],
        locations=["US"],
        titles=["Solutions Architect"],
        departments=["Solutions"],
        minimum_compensation=150000,
    )
    today = date(2026, 11, 27)
    posting = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="Austin, TX",
        url="https://example.com/austin", posted_date=date(2026, 11, 26),
    )

    scored = score_posting(posting, targets, today)
    # Location should NOT match ("US" must not match inside "Austin"), so the
    # location-match component of the list score (+1.0) must be absent.
    # list match = company(+3.0) only; the title match has its own line.
    assert _reason(scored, "list match") == 3.0


def test_reasons_includes_compensation_factor():
    """Test that the reasons list includes the compensation factor."""
    targets = _targets()
    posting = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/1", posted_date=date(2026, 11, 26),
        compensation_text="£180k-£210k",
    )

    scored = score_posting(posting, targets, date(2026, 11, 27))

    assert len(scored.reasons) == 6
    # Should have compensation reason (last one)
    assert "compensation" in scored.reasons[-1].lower()


def test_scored_posting_relevance_tier_defaults_to_none():
    targets = _targets()
    posting = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location="London",
        url="https://example.com/1", posted_date=date(2026, 11, 26),
    )
    scored = score_posting(posting, targets, date(2026, 11, 27))

    assert scored.relevance_tier is None


def _posting_in(location: str) -> JobPosting:
    return JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect",
        department="Solutions", location=location,
        url=f"https://example.com/{location}", posted_date=date(2026, 11, 26),
    )


def _targets_with_location_rules(**sizes) -> TargetConfig:
    from dataclasses import replace

    from accio.locations import LocationRules

    return replace(
        _targets(),
        location_rules=LocationRules(
            preferred=["Springfield"], low_priority=["Gotham"],
            exclude_country="United States", **sizes,
        ),
    )


def test_location_rules_add_bonus_for_preferred_and_penalty_for_low_priority():
    plain = _targets()
    ruled = _targets_with_location_rules()
    today = date(2026, 11, 27)

    for location, delta in (("Springfield", 5.0), ("Gotham", -5.0), ("Paris, France", 0.0)):
        posting = _posting_in(location)
        before = score_posting(posting, plain, today).score
        after = score_posting(posting, ruled, today).score
        assert after - before == delta, location


def test_location_rule_sizes_come_from_config():
    ruled = _targets_with_location_rules(preferred_bonus=2.0, low_priority_penalty=1.0)
    plain = _targets()
    today = date(2026, 11, 27)

    preferred = _posting_in("Springfield")
    low = _posting_in("Gotham")
    assert score_posting(preferred, ruled, today).score - score_posting(preferred, plain, today).score == 2.0
    assert score_posting(low, ruled, today).score - score_posting(low, plain, today).score == -1.0


def test_location_rule_reason_is_recorded_but_never_last():
    """messaging's "Why" line reads reasons[-1], so the location reason must
    sit among the keyword reasons, not after them."""
    scored = score_posting(_posting_in("Springfield"), _targets_with_location_rules(), date(2026, 11, 27))

    assert "location priority (preferred): +5.0" in scored.reasons
    assert scored.reasons[-1].startswith("compensation:")


def test_no_location_rules_leaves_reasons_unchanged():
    scored = score_posting(_posting_in("Springfield"), _targets(), date(2026, 11, 27))

    assert not any(reason.startswith("location priority") for reason in scored.reasons)
    assert len(scored.reasons) == 6


# --- One idea, one credit ------------------------------------------------


def _role(title: str, department: str = "Field Engineering") -> JobPosting:
    return JobPosting(
        source="greenhouse", company="Anthropic", title=title,
        department=department, location="London",
        url=f"https://example.com/{title}/{department}", posted_date=date(2026, 11, 26),
    )


def _targets_with_titles(*titles: str) -> TargetConfig:
    from dataclasses import replace

    return replace(_targets(), titles=list(titles))


def test_solutions_is_not_credited_again_by_keywords_after_a_title_match():
    """'Solutions Architect' in a 'Solutions' department used to collect the
    title match, the 'solutions' domain keyword and the 'solutions
    architect' historical keyword. Two configured titles with no further
    idea in them now score the same."""
    targets = _targets_with_titles("Solutions Architect", "Forward Deployed Engineer")
    today = date(2026, 11, 27)

    architect = score_posting(_role("Solutions Architect", "Solutions"), targets, today)
    engineer = score_posting(_role("Forward Deployed Engineer"), targets, today)

    assert _reason(architect, "role keywords") == 0.0
    assert architect.score == engineer.score


def test_a_real_title_match_beats_the_strongest_bare_keyword():
    targets = _targets_with_titles("Technical Account Manager")
    today = date(2026, 11, 27)

    title_match = score_posting(_role("Technical Account Manager"), targets, today)
    keyword_only = score_posting(_role("Software Engineer, Deployment"), targets, today)

    assert _reason(keyword_only, "role keywords") == 4.0
    assert title_match.score > keyword_only.score


def test_title_match_outranks_department_match():
    targets = _targets()
    today = date(2026, 11, 27)

    by_title = score_posting(_role("Solutions Architect"), targets, today)
    by_department = score_posting(_role("Account Executive", "Solutions"), targets, today)

    assert _reason(by_title, "role match") > _reason(by_department, "role match") > 0


def test_department_words_do_not_earn_keyword_credit():
    """A 'Solutions' department is credited once, as a department match; it
    no longer adds the 'solutions' keyword to whatever the title is."""
    scored = score_posting(_role("Account Executive", "Solutions"), _targets(), date(2026, 11, 27))

    assert _reason(scored, "role keywords") == 0.0


def test_a_distinct_idea_beyond_the_matched_title_still_counts():
    targets = _targets()
    today = date(2026, 11, 27)

    plain = score_posting(_role("Solutions Architect"), targets, today)
    deployment = score_posting(_role("Solutions Architect, Deployment"), targets, today)

    assert deployment.score - plain.score == 4.0


def test_penalty_keywords_in_the_department_still_apply():
    targets = _targets()
    today = date(2026, 11, 27)

    ads = score_posting(_role("Account Executive", "Advertising"), targets, today)
    plain = score_posting(_role("Account Executive", "Sales"), targets, today)

    assert ads.score - plain.score == -2.0


# --- Freshness -----------------------------------------------------------


def test_freshness_rewards_the_first_days_and_decays_steeply():
    from accio.scoring import _freshness_score

    today = date(2026, 11, 27)

    def at(days_old):
        from datetime import timedelta

        return _freshness_score(today - timedelta(days=days_old), today)

    assert [at(d) for d in (0, 3)] == [3.0, 3.0]
    assert [at(d) for d in (4, 7)] == [1.5, 1.5]
    assert [at(d) for d in (8, 14)] == [0.0, 0.0]
    assert [at(d) for d in (15, 60)] == [-1.5, -1.5]
    assert _freshness_score(None, today) == 0.0


def test_freshness_never_overturns_the_default_location_order():
    """The widest freshness swing (newest against stalest) must stay below
    the default location bonus, so a stale preferred-location role still
    outranks an otherwise identical fresh role elsewhere."""
    from datetime import timedelta

    from accio.locations import DEFAULT_PREFERRED_BONUS
    from accio.scoring import _freshness_score

    today = date(2026, 11, 27)
    swing = _freshness_score(today, today) - _freshness_score(today - timedelta(days=365), today)

    assert 3.0 < swing < DEFAULT_PREFERRED_BONUS
