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

    assert len(scored.reasons) == 5
    assert all(isinstance(reason, str) for reason in scored.reasons)
