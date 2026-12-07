"""Every workflow image is pinned by tag and digest.

A tag can be moved to other bytes; a digest cannot, so CI runs the image that was reviewed. The
pin's age is held by the vendored image-age check (scripts/check-image-age.py, CI's
dependency-age). Dependabot cannot read workflow files, so these pins are refreshed by hand at
the monthly review (CONTRIBUTING.md, the dependabot.yml row).
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"

IMAGE_LINE = re.compile(r"^\s*image:\s*(\S+)\s*$", re.MULTILINE)
PINNED = re.compile(r"^(?P<name>[a-z0-9][a-z0-9._/-]*):[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}$")


def _images() -> list[str]:
    return [
        image
        for workflow in sorted(WORKFLOWS.glob("*.yml"))
        for image in IMAGE_LINE.findall(workflow.read_text())
    ]


def test_the_workflows_use_images() -> None:
    assert _images(), "no image found: the pattern no longer reads the workflows"


def test_every_workflow_image_is_pinned_by_tag_and_digest() -> None:
    for image in _images():
        assert PINNED.match(image), f"{image} is not name:tag@sha256:<digest>"
