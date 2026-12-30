"""Opt-in GitHub PR comment publishing using only GitHub credentials."""

from __future__ import annotations

import os
from collections.abc import Mapping
from urllib.parse import quote

import httpx

from .errors import PublishError
from .client import normalize_api_url
from .security import contains_sensitive_text


def _pr_number(env: Mapping[str, str]) -> str | None:
    for name in ("LLM_EVAL_PR_NUMBER", "PR_NUMBER", "GITHUB_PR_NUMBER"):
        value = env.get(name)
        if value:
            return value
    return None


def publish_pr_comment(
    markdown: str,
    *,
    env: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 30.0,
) -> bool:
    """Publish only when token, repository, and PR number are all present."""

    environment = os.environ if env is None else env
    token = environment.get("GITHUB_TOKEN") or environment.get("GH_TOKEN")
    repository = environment.get("GITHUB_REPOSITORY")
    pr_number = _pr_number(environment)
    if not token or not repository or not pr_number:
        return False
    if (
        not token.isascii()
        or token != token.strip()
        or any(ord(character) < 33 or ord(character) == 127 for character in token)
    ):
        raise PublishError()
    if not pr_number.isdigit() or int(pr_number) < 1:
        raise PublishError()
    if contains_sensitive_text(markdown):
        raise PublishError()
    parts = repository.split("/")
    if len(parts) != 2 or not all(parts):
        raise PublishError()

    api_url = normalize_api_url(
        environment.get("GITHUB_API_URL", "https://api.github.com"),
        check_sensitive_text=False,
    )
    # normalize_api_url accepts a /v1 suffix for the eval API; GitHub has no such suffix.
    url = (
        f"{api_url}/repos/{quote(parts[0], safe='')}/{quote(parts[1], safe='')}"
        f"/issues/{int(pr_number)}/comments"
    )
    try:
        with httpx.Client(
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "llm-eval-ci",
            },
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
        ) as client:
            response = client.post(url, json={"body": markdown})
    except httpx.HTTPError:
        raise PublishError() from None
    if not 200 <= response.status_code < 300:
        raise PublishError(response.status_code)
    return True
