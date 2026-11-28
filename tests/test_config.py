from pathlib import Path
import pytest
from accio.config import load_targets, ConfigError

VALID_YAML = """
companies:
  - name: Anthropic
    greenhouse_board_token: anthropic
  - name: Mistral AI
    lever_slug: mistralai
locations:
  - London
  - New York City
titles:
  - Solutions Architect
departments:
  - Solutions
minimum_compensation: 150000
"""

def test_load_targets_parses_valid_file(tmp_path: Path):
    config_path = tmp_path / "targets.yaml"
    config_path.write_text(VALID_YAML)

    targets = load_targets(config_path)

    assert targets.companies[0].name == "Anthropic"
    assert targets.companies[0].greenhouse_board_token == "anthropic"
    assert targets.companies[0].lever_slug is None
    assert targets.companies[1].lever_slug == "mistralai"
    assert "London" in targets.locations
    assert targets.minimum_compensation == 150000

def test_load_targets_missing_required_key_raises(tmp_path: Path):
    config_path = tmp_path / "targets.yaml"
    config_path.write_text("companies: []\n")

    with pytest.raises(ConfigError):
        load_targets(config_path)

def test_load_targets_minimum_compensation_optional(tmp_path: Path):
    config_path = tmp_path / "targets.yaml"
    config_path.write_text(
        "companies: []\nlocations: []\ntitles: []\ndepartments: []\n"
    )

    targets = load_targets(config_path)

    assert targets.minimum_compensation is None


def test_load_targets_parses_ashby_slug(tmp_path: Path):
    config_path = tmp_path / "targets.yaml"
    config_path.write_text(
        """
companies:
  - name: Harvey
    ashby_slug: harvey
locations: []
titles: []
departments: []
"""
    )

    targets = load_targets(config_path)

    assert targets.companies[0].ashby_slug == "harvey"
    assert targets.companies[0].greenhouse_board_token is None
    assert targets.companies[0].lever_slug is None
