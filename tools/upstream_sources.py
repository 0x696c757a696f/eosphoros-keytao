#!/usr/bin/env python3
"""Read pinned upstream source files from GitHub or a local checkout."""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


USER_AGENT = "eosphoros-sync/1"


def raw_url(source: dict[str, Any], relative_path: str) -> str:
    return (
        f"https://raw.githubusercontent.com/{source['repository']}/"
        f"{source['commit']}/{urllib.parse.quote(relative_path)}"
    )


RETRY_DELAYS = (2.0, 8.0, 20.0)
TRANSIENT_STATUS = frozenset({408, 425, 500, 502, 503, 504})


class _KeepTokenOnGitHub(urllib.request.HTTPRedirectHandler):
    """Drop the API token when a download redirects to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and (
            urllib.parse.urlsplit(newurl).hostname
            != urllib.parse.urlsplit(req.full_url).hostname
        ):
            for name in list(redirected.headers):
                if name.lower() == "authorization":
                    del redirected.headers[name]
        return redirected


OPENER = urllib.request.build_opener(_KeepTokenOnGitHub)


def github_api_headers(accept: str = "application/vnd.github+json") -> dict[str, str]:
    headers = {
        "Accept": accept,
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def read_url(request: urllib.request.Request, timeout: float = 90) -> bytes:
    """Read a URL, retrying only failures that a later attempt can fix."""
    for delay in (*RETRY_DELAYS, None):
        try:
            with OPENER.open(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if delay is None or error.code not in TRANSIENT_STATUS:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if delay is None:
                raise
        time.sleep(delay)
    raise AssertionError("unreachable")


def fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return read_url(request).decode("utf-8-sig")


def _resolve_ref_with_git(repository: str, branch: str) -> str:
    result = subprocess.run(
        [
            "git",
            "ls-remote",
            "--exit-code",
            f"https://github.com/{repository}.git",
            f"refs/heads/{branch}",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return result.stdout.split()[0]


def resolve_ref(repository: str, branch: str) -> str:
    """Return the commit a branch points at.

    Shared CI runners regularly exhaust the anonymous API quota, so the
    request carries a token when one is available and falls back to the Git
    protocol, which has no such quota, when the API still refuses.
    """
    url = f"https://api.github.com/repos/{repository}/commits/{branch}"
    request = urllib.request.Request(url, headers=github_api_headers())
    try:
        return str(json.loads(read_url(request))["sha"])
    except urllib.error.HTTPError as error:
        if error.code not in (401, 403, 429):
            raise
    return _resolve_ref_with_git(repository, branch)


def source_file_exists(
    source: dict[str, Any], relative_path: str, local_root: Path | None
) -> bool:
    if local_root is not None:
        return (local_root / relative_path).is_file()
    request = urllib.request.Request(
        raw_url(source, relative_path),
        headers={"User-Agent": USER_AGENT},
        method="HEAD",
    )
    try:
        read_url(request)
        return True
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return False
        raise


def read_source(
    source: dict[str, Any], relative_path: str, local_root: Path | None
) -> str:
    if local_root is not None:
        return (local_root / relative_path).read_text(encoding="utf-8-sig")
    return fetch_text(raw_url(source, relative_path))
