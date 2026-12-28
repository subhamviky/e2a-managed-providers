"""The SDKs of this package's extras without their version limits, for pip (EMP-030):

    pip install --upgrade $(python .github/newest_sdks.py)
"""
import re
import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).parent.parent / "pyproject.toml"


def sdk_requirements() -> dict:
    """{name with its extras: version limits}; the extras that only name other extras, and dev, are left out."""
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    found = [re.fullmatch(r"([\w.-]+(?:\[[\w,.-]+\])?)\s*(.*)", requirement).groups()
             for extra, requirements in project["optional-dependencies"].items() if extra != "dev"
             for requirement in requirements]
    return {name: limits for name, limits in found if not name.startswith(project["name"])}


if __name__ == "__main__":
    print(" ".join(sorted(sdk_requirements())))
