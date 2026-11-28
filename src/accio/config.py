from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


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
    )
