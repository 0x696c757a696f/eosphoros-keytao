#!/usr/bin/env python3
"""Report Wanxiang skin releases newer than the pinned Yuanshu template."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PALETTES = ROOT / "mobile_themes" / "palettes.yaml"
TAG_PATTERN = re.compile(r"wanxiangskin-(\d{4})\.(\d{2})\.(\d{2})\.(\d+)$")
RELEASE_PATTERN = re.compile(
    r"^\s*yuanshu_release:\s*https://github\.com/(?P<repository>[^/\s]+/[^/\s]+)"
    r"/releases/download/(?P<tag>wanxiangskin-[0-9.]+)/WanxiangSkin\.cskin\s*$",
    re.MULTILINE,
)


def tag_key(tag: str) -> tuple[int, ...]:
    match = TAG_PATTERN.search(tag)
    if not match:
        raise ValueError(f"unexpected skin tag: {tag}")
    return tuple(int(part) for part in match.groups())


def newest_tag(tags: list[str]) -> str:
    candidates = [tag for tag in tags if TAG_PATTERN.search(tag)]
    if not candidates:
        raise RuntimeError("upstream has no wanxiangskin release tags")
    return max(candidates, key=tag_key)


def remote_tags(repository: str) -> list[str]:
    result = subprocess.run(
        ["git", "ls-remote", "--tags", "--refs", f"https://github.com/{repository}.git"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    return [
        line.split("\t", 1)[1].removeprefix("refs/tags/")
        for line in result.stdout.splitlines()
        if "\t" in line
    ]


def pinned_release() -> tuple[str, str]:
    match = RELEASE_PATTERN.search(PALETTES.read_text(encoding="utf-8"))
    if not match:
        raise RuntimeError("yuanshu_release is not a pinned wanxiangskin release URL")
    return match["repository"], match["tag"]


def build_report(tags: list[str] | None = None) -> dict[str, object]:
    repository, pinned = pinned_release()
    latest = newest_tag(tags if tags is not None else remote_tags(repository))
    return {
        "repository": repository,
        "pinned_tag": pinned,
        "latest_tag": latest,
        "update_available": tag_key(latest) > tag_key(pinned),
        "release_url": f"https://github.com/{repository}/releases/tag/{latest}",
        "compare_url": f"https://github.com/{repository}/compare/{pinned}...{latest}",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = build_report()
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError, KeyError) as exc:
        print(f"skin template check failed: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif report["update_available"]:
        print(f"{report['pinned_tag']} -> {report['latest_tag']}")
    else:
        print(f"Yuanshu skin template is current ({report['pinned_tag']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
