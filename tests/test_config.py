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


def test_load_targets_without_location_rules_has_none(tmp_path: Path):
    config_path = tmp_path / "targets.yaml"
    config_path.write_text(VALID_YAML)

    assert load_targets(config_path).location_rules is None


def test_load_targets_parses_location_rules(tmp_path: Path):
    config_path = tmp_path / "targets.yaml"
    config_path.write_text(
        VALID_YAML
        + """
location_rules:
  preferred: [Springfield, Exampleland]
  low_priority: [Gotham]
  exclude_country: United States
  preferred_bonus: 4
  low_priority_penalty: 3.5
"""
    )

    rules = load_targets(config_path).location_rules

    assert rules.preferred == ["Springfield", "Exampleland"]
    assert rules.low_priority == ["Gotham"]
    assert rules.exclude_country == "United States"
    assert rules.preferred_bonus == 4.0
    assert rules.low_priority_penalty == 3.5


def test_load_targets_location_rules_sizes_default_to_five(tmp_path: Path):
    config_path = tmp_path / "targets.yaml"
    config_path.write_text(VALID_YAML + "location_rules:\n  preferred: [Springfield]\n")

    rules = load_targets(config_path).location_rules

    assert rules.low_priority == []
    assert rules.exclude_country is None
    assert rules.preferred_bonus == 5.0
    assert rules.low_priority_penalty == 5.0


@pytest.mark.parametrize(
    "block",
    [
        "location_rules: [London]\n",
        "location_rules:\n  preferred: London\n",
        "location_rules:\n  exclude_country: Narnia\n",
        "location_rules:\n  exclude_country: [United States]\n",
        "location_rules:\n  preferred_bonus: lots\n",
        "location_rules:\n  low_priority_penalty: -5\n",
        "location_rules:\n  prefered: [London]\n",
    ],
)
def test_load_targets_rejects_malformed_location_rules(tmp_path: Path, block):
    config_path = tmp_path / "targets.yaml"
    config_path.write_text(VALID_YAML + block)

    with pytest.raises(ConfigError):
        load_targets(config_path)


def test_example_targets_file_loads_with_location_rules():
    example = Path(__file__).resolve().parent.parent / "data" / ".example" / "targets.yaml"

    rules = load_targets(example).location_rules

    assert rules is not None
    assert rules.exclude_country == "United States"
    assert rules.preferred_bonus == 5.0
