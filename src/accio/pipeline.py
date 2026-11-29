from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date
from pathlib import Path
from typing import Callable

from accio.applications_log import read_application_log
from accio.config import ConfigError, TargetConfig, load_targets
from accio.dedup import filter_already_applied
from accio.models import JobPosting
from accio.relevance import score_relevance_in_batches
from accio.scoring import ScoredPosting, rank_postings
from accio.shortlist import drop_excluded_locations, merge_same_role, select_shortlist
from accio.sourcing.ashby import fetch_ashby_jobs
from accio.sourcing.greenhouse import fetch_greenhouse_jobs
from accio.sourcing.lever import fetch_lever_jobs
from accio.tailoring import tailor_top_pick

logger = logging.getLogger(__name__)


def fetch_all_postings(targets: TargetConfig) -> list[JobPosting]:
    postings: list[JobPosting] = []
    for company in targets.companies:
        if company.greenhouse_board_token:
            try:
                postings.extend(
                    fetch_greenhouse_jobs(
                        company.name, company.greenhouse_board_token
                    )
                )
            except Exception:
                # Sourcing failures should not abort the whole run -- skip
                # this source, log it, and continue with the rest.
                logger.warning(
                    "Skipping Greenhouse source for %s (board token %s) "
                    "after fetch failure",
                    company.name,
                    company.greenhouse_board_token,
                    exc_info=True,
                )
        if company.lever_slug:
            try:
                postings.extend(fetch_lever_jobs(company.name, company.lever_slug))
            except Exception:
                logger.warning(
                    "Skipping Lever source for %s (slug %s) after fetch failure",
                    company.name,
                    company.lever_slug,
                    exc_info=True,
                )
        if company.ashby_slug:
            try:
                postings.extend(fetch_ashby_jobs(company.name, company.ashby_slug))
            except Exception:
                logger.warning(
                    "Skipping Ashby source for %s (slug %s) after fetch failure",
                    company.name,
                    company.ashby_slug,
                    exc_info=True,
                )
    return postings


def run_pipeline(
    targets_path: Path,
    log_path: Path,
    profile_path: Path = Path("data/relevance_profile.md"),
    today: date | None = None,
    relevance_api_call: Callable[[str, str], object] | None = None,
    shortlist_size: int = 40,
    per_company_cap: int = 10,
    relevance_batch_size: int = 20,
) -> list[ScoredPosting]:
    """Source, rank and judge today's roles.

    Postings in excluded locations are dropped, the same role posted in
    several cities is merged into one, and the top shortlist_size roles (at
    most per_company_cap per company) are judged for relevance in batches.
    Returns the judged shortlist ordered by tier then score, followed by the
    unjudged rest in score order.
    """
    today = today or date.today()
    targets = load_targets(targets_path)
    postings = fetch_all_postings(targets)
    log = read_application_log(log_path)
    fresh_postings = filter_already_applied(postings, log)
    ranked = rank_postings(fresh_postings, targets, today)

    eligible = drop_excluded_locations(ranked, targets.location_rules)
    roles = merge_same_role(eligible, targets.location_rules)
    shortlist, tail = select_shortlist(roles, shortlist_size, per_company_cap)
    rescored_shortlist = score_relevance_in_batches(
        shortlist, profile_path, api_call=relevance_api_call, batch_size=relevance_batch_size,
    )
    return rescored_shortlist + tail


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def main() -> None:
    _load_dotenv()
    parser = argparse.ArgumentParser(description="Rank today's candidate roles")
    parser.add_argument("--targets", type=Path, default=Path("data/targets.yaml"))
    parser.add_argument(
        "--log", type=Path, default=Path("data/applications_log.csv")
    )
    parser.add_argument("--profile", type=Path, default=Path("data/relevance_profile.md"))
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--resume-archive", type=Path, default=Path("data/repository-resume.md"))
    parser.add_argument("--baseline", type=Path, default=Path("data/baseline-resume.json"))
    parser.add_argument("--voice-samples", type=Path, default=Path("data/voice-samples"))
    parser.add_argument("--answers-archive", type=Path, default=Path("data/repository-application-answers.md"))
    args = parser.parse_args()

    try:
        ranked = run_pipeline(args.targets, args.log, args.profile)
    except (ConfigError, OSError, ValueError) as exc:
        print(
            f"Could not run the pipeline: {exc}\n"
            f"If {args.targets} doesn't exist yet, copy "
            "data/.example/targets.yaml to data/targets.yaml and fill in "
            "your real targets (and similarly for the applications log).",
            file=sys.stderr,
        )
        raise SystemExit(1)

    for scored in ranked[: args.top]:
        print(
            f"{scored.score:+.1f}  {scored.posting.company} — "
            f"{scored.posting.title}  ({scored.posting.location})"
        )
        for reason in scored.reasons:
            print(f"    {reason}")

    if ranked:
        try:
            materials = tailor_top_pick(
                ranked[0], args.resume_archive, args.answers_archive, args.baseline, args.voice_samples,
            )
        except Exception as exc:
            print(f"Tailoring failed: {exc}", file=sys.stderr)
        else:
            print("\n--- Tailored Resume ---\n")
            print(materials.resume_text)
            print("\n--- Tailored Cover Letter ---\n")
            print(materials.cover_letter_text)
            print("\n--- Application Question Answers ---\n")
            for label, answer in materials.question_answers:
                print(f"{label}\n{answer}\n")


if __name__ == "__main__":
    main()
