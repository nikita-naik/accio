# Erised

An agentic job-search pipeline. See `docs/superpowers/specs/` for design
and `docs/superpowers/plans/` for implementation plans.

## Setup

    pip install -e ".[dev]"
    pytest

## Usage

    python -m erised.pipeline --targets data/targets.yaml --log data/applications_log.csv
