"""! Read one page of comments or commit messages from GitHub, independent of Qt and storage."""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
from time import monotonic
from urllib.parse import urlencode


_SLUG = r"[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?/(?!\.{1,2}(?:$|:))[a-z0-9_.-]{1,100}"
_NUMBER = r"[1-9][0-9]{0,18}"
_SHA = r"[a-f0-9]{40}(?:[a-f0-9]{24})?"
_ID = re.compile(rf"github:{_SLUG}:(?:(?:conversation|review|commit_comments):{_NUMBER}|commits:{_SHA})")
_URL = re.compile(
    rf"(?:https://)?(?:www\.)?github\.com/([^/?#]+/[^/?#]+)"
    rf"(?:/(?:issues|pull)/({_NUMBER})(?:/files)?)?/?(?:[?#]\S*)?",
    re.IGNORECASE | re.ASCII,
)
_MAX_BYTES = 8 * 1024 * 1024
_INVALID = "GitHub returned an invalid response. Try fetching again."


class GitHubError(ValueError):
    """! An error safe to show in the application without tokens, server content or request headers."""


@dataclass(frozen=True)
class GitHubComment:
    """! One read-only entry with a stable repository-scoped ID and a UTC timestamp."""

    id: str
    author: str
    url: str
    created_at: str
    text: str


@dataclass(frozen=True)
class GitHubPage:
    """! Entries in GitHub's page order. Request the next page only on explicit user action."""

    comments: tuple[GitHubComment, ...]
    has_more: bool


def is_github_id(value: object) -> bool:
    """! Validate an imported GitHub reference independently of authentication or network access."""
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def parse_repository(repository: str) -> tuple[str, int | None]:
    """! Extract owner/repo and an optional issue or pull request number, ignoring URL fragments."""
    name = repository.strip() if isinstance(repository, str) else ""
    match = _URL.fullmatch(name)
    if match:
        name = match[1]
    if name.lower().endswith(".git"):
        name = name[:-4]
    if not re.fullmatch(_SLUG, name, re.IGNORECASE | re.ASCII):
        raise GitHubError("Enter owner/repository or a GitHub repository, issue or pull request URL.")
    return name, int(match[2]) if match and match[2] else None


def _path(repository, source, number, page, per_page):
    slug, inferred = parse_repository(repository)
    if number not in (None, ""):
        if type(number) not in (str, int) or not re.fullmatch(_NUMBER, str(number).strip()):
            raise GitHubError("Enter a positive issue or pull request number.")
        if inferred and inferred != int(number):
            raise GitHubError("The number differs from the one in the GitHub URL.")
        inferred = int(number)
    if type(page) is not int or not 1 <= page <= 2**31 - 1 or type(per_page) is not int or not 1 <= per_page <= 100:
        raise GitHubError("Use a positive page number and 1 to 100 entries per page.")
    query = {"per_page": per_page, "page": page}
    if source in ("conversation", "review"):
        root = "issues" if source == "conversation" else "pulls"
        endpoint = f"{root}/{inferred}/comments" if inferred else f"{root}/comments"
        # GitHub does not support sorting the discussion on a specific issue.
        if not inferred or source == "review":
            query.update(sort="created", direction="desc")
    elif source in ("commit_comments", "commits"):
        if inferred:
            raise GitHubError("Use a repository without an issue or pull request number to fetch commits.")
        endpoint = "comments" if source == "commit_comments" else "commits"
    else:
        raise GitHubError("Select a GitHub comment source.")
    return slug, f"/repos/{slug}/{endpoint}?{urlencode(query)}"


def _check_status(response):
    status = response.status
    if status == 200:
        return
    if 300 <= status < 400:
        raise GitHubError("GitHub redirected the request. Check the current repository name.")
    if status == 401:
        raise GitHubError("GitHub rejected the token. Check that it is valid and has not expired.")
    if status == 429 or (status == 403 and (
            response.getheader("Retry-After") or response.getheader("X-RateLimit-Remaining") == "0")):
        raise GitHubError("GitHub's request limit was reached. Wait before fetching again.")
    if status == 403:
        raise GitHubError("GitHub denied access. Check the token's read permissions for this repository.")
    if status in (404, 410):
        raise GitHubError("Check the repository, issue or pull request number, and access to private data.")
    if status == 409:
        raise GitHubError("GitHub could not read this repository. Check that it contains commits.")
    raise GitHubError(f"GitHub could not complete the request (HTTP {status}). Try again later.")


def _get(path, token, transport):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "FlowPilot-Desktop",
               "X-GitHub-Api-Version": "2026-03-10"}
    if token != "":
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,4096}", token):
            raise GitHubError("Enter the GitHub token without spaces or line breaks.")
        headers["Authorization"] = f"Bearer {token}"

    # HTTPSConnection verifies TLS and never follows redirects. Rebuild each page
    # from validated inputs, never using a URL supplied by Link or Location.
    deadline = monotonic() + 20
    connection = transport("api.github.com", timeout=10)
    try:
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        _check_status(response)
        more = 'rel="next"' in (response.getheader("Link") or "")
        data = bytearray()
        while chunk := response.read1(64 * 1024):
            if monotonic() > deadline:
                raise TimeoutError
            data.extend(chunk)
            if len(data) > _MAX_BYTES:
                raise GitHubError("This GitHub page exceeds 8 MiB. Try a more specific issue or pull request.")
        return json.loads(data.decode("utf-8")), more
    finally:
        connection.close()


def _entry(row, slug, source):
    url = row["html_url"]
    # Retain GitHub permalinks only, without query strings or unrelated hosts.
    if not re.fullmatch(
        rf"https://github\.com/{re.escape(slug)}/(?:(?:issues|pull)/{_NUMBER}(?:/files)?|commit/{_SHA})"
        r"(?:#[a-z0-9_-]{1,160})?", url, re.IGNORECASE | re.ASCII,
    ):
        raise GitHubError(_INVALID)
    if source == "commits":
        commit = row["commit"]
        author = commit.get("author") or commit["committer"]
        login = (row.get("author") or {}).get("login") or author.get("name")
        key, stamp, text = row["sha"], author["date"], commit["message"]
    else:
        login = (row.get("user") or {}).get("login")
        key, stamp, text = row["id"], row["created_at"], row["body"]
    identifier = f"github:{slug.lower()}:{source}:{key}"
    when = datetime.fromisoformat(stamp)
    if not is_github_id(identifier) or when.tzinfo is None:
        raise GitHubError(_INVALID)
    utc = when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    author = " ".join((login or "ghost").split()) or "ghost"
    body = text.replace("\r\n", "\n").replace("\r", "\n")
    # Reject lone surrogate escapes before passing text to a native widget or JSON writer.
    author.encode("utf-8")
    body.encode("utf-8")
    return GitHubComment(identifier, author, url, utc, body)


def fetch_comments(repository: str, source: str = "conversation", *, number: int | str | None = None,
                   token: str = "", page: int = 1, per_page: int = 30, transport=HTTPSConnection) -> GitHubPage:
    """! Fetch one bounded page from api.github.com. Call from a worker thread.

    @param repository GitHub owner/repo, HTTPS repository URL, or issue or PR URL.
    @param source One of conversation, review, commit_comments or commits.
    @param number Optional issue or PR number for conversation and review comments.
    @param token Optional bearer token. An empty string makes an anonymous public request.
    @param page One-based page number in GitHub's order.
    @param per_page Number of results to request, from 1 through 100.
    @param transport Trusted HTTPSConnection-compatible factory, injectable for offline tests.
    @throws GitHubError Invalid inputs, network or API failure, or malformed response.
    """
    slug, path = _path(repository, source, number, page, per_page)
    try:
        rows, more = _get(path, token, transport)
        if not isinstance(rows, list) or len(rows) > per_page:
            raise GitHubError(_INVALID)
        comments = (_entry(row, slug, source) for row in rows)
        return GitHubPage(tuple(comment for comment in comments if comment.text.strip()), more)
    except GitHubError:
        raise
    except TimeoutError:
        raise GitHubError("The GitHub request timed out. Try again later.") from None
    except (OSError, HTTPException):
        raise GitHubError("Could not reach GitHub. Check your connection and try again.") from None
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
        raise GitHubError(_INVALID) from None
