from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from accio.locations import LocationRules


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class CompanyTarget:
    name: str
    greenhouse_board_token: str | None = None
    lever_slug: str | None = None
    ashby_slug: str | None = None


@dataclass(frozen=True)
class TargetConfig:
    companies: list[CompanyTarget]
    locations: list[str]
    titles: list[str]
    departments: list[str]
    minimum_compensation: int | None = None
    location_rules: LocationRules | None = None


_LOCATION_RULE_KEYS = {
    "preferred", "low_priority", "exclude_country",
    "preferred_bonus", "low_priority_penalty",
}


def _load_location_rules(raw: object, path: Path) -> LocationRules | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: location_rules must be a mapping")
    unknown = sorted(set(raw) - _LOCATION_RULE_KEYS)
    if unknown:
        raise ConfigError(f"{path}: unknown location_rules keys: {unknown}")
    for key in ("preferred", "low_priority"):
        terms = raw.get(key, [])
        if not isinstance(terms, list) or not all(isinstance(t, str) for t in terms):
            raise ConfigError(f"{path}: location_rules.{key} must be a list of strings")
    country = raw.get("exclude_country")
    if country is not None and not isinstance(country, str):
        raise ConfigError(f"{path}: location_rules.exclude_country must be a string")
    sizes = {}
    for key in ("preferred_bonus", "low_priority_penalty"):
        if key in raw:
            value = raw[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ConfigError(f"{path}: location_rules.{key} must be a number")
            sizes[key] = float(value)
    try:
        return LocationRules(
            preferred=list(raw.get("preferred", [])),
            low_priority=list(raw.get("low_priority", [])),
            exclude_country=country,
            **sizes,
        )
    except ValueError as exc:
        raise ConfigError(f"{path}: {exc}") from exc


def load_targets(path: Path) -> TargetConfig:
    raw = yaml.safe_load(path.read_text())
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must contain a YAML mapping")

    required = ("companies", "locations", "titles", "departments")
    missing = [key for key in required if key not in raw]
    if missing:
        raise ConfigError(f"{path} missing required keys: {missing}")

    companies = [
        CompanyTarget(
            name=entry["name"],
            greenhouse_board_token=entry.get("greenhouse_board_token"),
            lever_slug=entry.get("lever_slug"),
            ashby_slug=entry.get("ashby_slug"),
        )
        for entry in raw["companies"]
    ]

    return TargetConfig(
        companies=companies,
        locations=list(raw["locations"]),
        titles=list(raw["titles"]),
        departments=list(raw["departments"]),
        minimum_compensation=raw.get("minimum_compensation"),
        location_rules=_load_location_rules(raw.get("location_rules"), path),
    )
