# tests/test_scoring.py
from datetime import date

from accio.config import CompanyTarget, TargetConfig
from accio.models import JobPosting
from accio.scoring import rank_postings, score_posting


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

    # Extract domain preference scores
    retail_domain_str = retail_scored.reasons[2].split(": ")[1]
    no_ai_domain_str = no_ai_scored.reasons[2].split(": ")[1]

    retail_domain = float(retail_domain_str)
    no_ai_domain = float(no_ai_domain_str)

    # Both should have same domain score (0.0) since neither has real keywords
    # If this fails, it means "ai" in "Retail" is triggering a false match
    assert retail_domain == no_ai_domain, f"'Retail' should not trigger 'ai' bonus. Retail={retail_domain}, No-AI={no_ai_domain}"


def test_overlapping_keywords_take_max_not_sum():
    """Test that overlapping keywords use the max weight, not the sum."""
    targets = _targets()
    today = date(2026, 11, 27)

    # This title matches multiple overlapping keywords in HISTORICAL_BOOTSTRAP_KEYWORDS:
    # "solutions architect" (4.0), "solutions" (2.0), "deployment" (4.0)
    # Should take max (4.0), not sum (10.0)
    overlapping_role = JobPosting(
        source="greenhouse", company="Anthropic", title="Solutions Architect, Deployment",
        department="Solutions", location="London",
        url="https://example.com/overlap", posted_date=today,
    )

    scored = score_posting(overlapping_role, targets, today)

    # Extract the bootstrap score from reasons
    bootstrap_reason = scored.reasons[3]  # "historical conversion signal: ..."
    bootstrap_str = bootstrap_reason.split(": ")[1]
    bootstrap_score = float(bootstrap_str)

    # Should be max (4.0), not sum (10.0)
    assert bootstrap_score == 4.0, f"Expected bootstrap score 4.0 (max), got {bootstrap_score}"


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
    assert "compensation" in scored.reasons[5].lower()
