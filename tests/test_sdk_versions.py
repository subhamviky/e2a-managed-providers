"""EMP-030: a new major version of an SDK is not installed without a change here, and is tried every week."""
import importlib.util
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("newest_sdks", ROOT / ".github/newest_sdks.py")
newest_sdks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(newest_sdks)
SDKS = newest_sdks.sdk_requirements()


def test_the_extras_are_read():
    assert {"anthropic[bedrock,aws]", "openai", "google-genai", "boto3", "azure-identity", "opentelemetry-sdk"} <= set(SDKS)


@pytest.mark.parametrize("name", SDKS)
def test_every_sdk_stops_before_its_next_major_version(name):
    lower, upper = re.fullmatch(r">=(\d+)[\d.]*,<(\d+)", SDKS[name]).groups()
    assert int(upper) == int(lower) + 1


def test_a_weekly_workflow_tries_the_newest_versions_and_can_change_nothing():
    workflow = yaml.safe_load((ROOT / ".github/workflows/newest-sdks.yml").read_text(encoding="utf-8"))
    triggers = workflow[True]                          # YAML reads the key `on` as true
    assert re.fullmatch(r"\d+ \d+ \* \* \d", triggers["schedule"][0]["cron"])
    assert not {"push", "pull_request"} & set(triggers)            # so it blocks no change
    assert workflow["permissions"] == {"contents": "read"}
    assert "secrets." not in str(workflow) and "newest_sdks.py" in str(workflow)
