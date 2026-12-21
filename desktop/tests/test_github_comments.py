"""! Offline checks of GitHub read access, input boundaries and importable comment data."""

import json
import unittest
from io import BytesIO
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from flowpilot_desktop.github_comments import (
    GitHubComment, GitHubError, GitHubPage, fetch_comments, is_github_id, parse_repository,
)


_BASE = "https://github.com/Acme/Site"
_SHA = "ab" * 20
_COMMENT = {
    "id": 35, "user": {"login": "tester"}, "created_at": "2026-12-17T14:30:00+05:30",
    "body": "Plan\r\n- [ ] Test", "html_url": f"{_BASE}/issues/82#issuecomment-35",
}


def _transport(rows=(), *, status=200, headers=None):
    """! Build a fresh HTTPS connection factory with no access to a live account."""
    response = Mock(status=status)
    response.getheader.side_effect = (headers or {}).get
    response.read1.side_effect = BytesIO(rows if isinstance(rows, bytes) else json.dumps(rows).encode()).read1
    factory = Mock()
    factory.return_value.getresponse.return_value = response
    return factory


class GitHubCommentsTests(unittest.TestCase):
    def test_repository_formats(self):
        for value, number in (
            (" Acme/Site ", None), (f"{_BASE}.git", None), ("github.com/Acme/Site/", None),
            (f"{_BASE}/issues/82?view=all#issuecomment-35", 82), (f"{_BASE}/pull/91", 91),
            (f"{_BASE}/pull/91/files#discussion_r4", 91),
        ):
            with self.subTest(value=value):
                self.assertEqual(parse_repository(value), ("Acme/Site", number))

    def test_unsafe_addresses_and_invalid_requests_stop_before_connecting(self):
        transport = _transport()
        for value in ("", None, "acme", "acme/.", "acme/..", "acme/../site", "acme/%2f", "acme/project\r\nabc",
                      "acme/site?token=abc", "https://user@github.com/acme/site", "http://github.com/acme/site",
                      "https://github.com.attacker.invalid/acme/site", "https://github.com@elsewhere.invalid/acme/site",
                      f"{_BASE}/issues/0", f"{_BASE}/issues/82/comments", f"{_BASE}/pull/1?x=\r\ninjected"):
            with self.subTest(value=value), self.assertRaises(GitHubError):
                fetch_comments(value, transport=transport)
        for options in ({"source": "other"}, {"page": 0}, {"page": True}, {"per_page": 0}, {"per_page": 101},
                        {"number": "2?x=3"}, {"number": 0}, {"number": True}, {"number": -2},
                        {"number": 1, "source": "commits"}, {"token": "do-not-show\r\nNew: header"},
                        {"token": "x" * 4097}):
            with self.subTest(keys=options.keys()), self.assertRaises(GitHubError) as failure:
                fetch_comments("acme/site", transport=transport, **options)
            self.assertNotIn("do-not-show", str(failure.exception))
        with self.assertRaises(GitHubError):
            fetch_comments(f"{_BASE}/issues/82", number=19, transport=transport)
        transport.assert_not_called()

    def test_public_read_normalizes_comment_and_discards_untrusted_pagination_urls(self):
        headers = {"Link": '<https://elsewhere.invalid/>; rel="next"'}
        transport = _transport([_COMMENT], headers=headers)
        result = fetch_comments("acme/site", page=2, per_page=12, transport=transport)
        self.assertEqual(result, GitHubPage((GitHubComment(
            "github:acme/site:conversation:35", "tester", _COMMENT["html_url"],
            "2026-12-17T09:00:00Z", "Plan\n- [ ] Test",
        ),), True))
        transport.assert_called_once_with("api.github.com", timeout=10)
        connection = transport.return_value
        method, path = connection.request.call_args.args
        self.assertEqual(method, "GET")
        endpoint, query = path.split("?")
        self.assertEqual(endpoint, "/repos/acme/site/issues/comments")
        self.assertEqual(parse_qs(query), {
            "per_page": ["12"], "page": ["2"], "sort": ["created"], "direction": ["desc"],
        })
        self.assertNotIn("Authorization", connection.request.call_args.kwargs["headers"])
        connection.close.assert_called_once_with()

    def test_specific_issue_pr_reviews_and_commit_endpoints(self):
        for repo, source, number, expected, sorted_by_date in (
            (f"{_BASE}/issues/82", "conversation", None, "issues/82/comments", False),
            (f"{_BASE}/pull/82", "conversation", 82, "issues/82/comments", False),
            (_BASE, "review", None, "pulls/comments", True),
            (_BASE, "review", "82", "pulls/82/comments", True),
            (f"{_BASE}/pull/82/files#discussion_r22", "review", None, "pulls/82/comments", True),
            (_BASE, "commit_comments", None, "comments", False),
            (_BASE, "commits", None, "commits", False),
        ):
            with self.subTest(repo=repo, source=source):
                transport = _transport(headers={"Link": '<https://api.github.com/>; rel="prev"'})
                page = fetch_comments(repo, source, number=number, token="sample", transport=transport)
                self.assertEqual(page, GitHubPage((), False))
                request = transport.return_value.request.call_args
                endpoint, query = request.args[1].split("?")
                self.assertEqual(endpoint, f"/repos/Acme/Site/{expected}")
                self.assertEqual("sort=created&direction=desc" in query, sorted_by_date)
                self.assertNotIn("sample", request.args[1])
                self.assertEqual(request.kwargs["headers"]["Authorization"], "Bearer sample")

    def test_stable_source_ids_and_deleted_user_fallback(self):
        for source, location in (("conversation", "pull/82#issuecomment-35"), ("review", "pull/82#discussion_r35"),
                                 ("commit_comments", f"commit/{_SHA}#commitcomment-35")):
            with self.subTest(source=source):
                row = dict(_COMMENT, user=None, html_url=f"{_BASE}/{location}")
                transport = _transport([row, dict(row, id=2, body="\n ")])
                entry, = fetch_comments(_BASE, source, transport=transport).comments
                self.assertEqual(entry.author, "ghost")
                self.assertEqual(entry.id, f"github:acme/site:{source}:35")
                self.assertTrue(is_github_id(entry.id))
        for bad in (None, 42, "35", "github:a/..:review:23", "github:a/b:review:0",
                    "github:Acme/Site:conversation:35", "github:acme/site:commits:bad-sha"):
            self.assertFalse(is_github_id(bad))

    def test_commit_uses_author_when_not_linked_to_a_github_account(self):
        row = {
            "author": None, "sha": _SHA, "html_url": f"{_BASE}/commit/{_SHA}",
            "commit": {
                "message": "Done\n\nFull details.", "author": {"name": "A. Developer", "date": "2026-12-17T11:00:00Z"},
            },
        }
        comment, = fetch_comments(_BASE, "commits", transport=_transport([row])).comments
        self.assertEqual(comment, GitHubComment(f"github:acme/site:commits:{_SHA}", "A. Developer",
                                                row["html_url"], "2026-12-17T11:00:00Z", "Done\n\nFull details."))

    def test_redirects_forbidden_rate_limits_and_network_errors_do_not_echo_credentials(self):
        for status, headers, hint in (
            (301, {"Location": "https://elsewhere.invalid/secret"}, "redirect"),
            (401, {}, "token"), (403, {}, "permissions"), (403, {"X-RateLimit-Remaining": "0"}, "limit"),
            (404, {}, "repository"), (409, {}, "commits"), (429, {}, "limit"), (500, {}, "500"),
        ):
            with self.subTest(status=status):
                transport = _transport(b"secret", status=status, headers=headers)
                with self.assertRaisesRegex(GitHubError, hint) as failure:
                    fetch_comments(_BASE, token="secret", transport=transport)
                self.assertNotIn("secret", str(failure.exception))
                transport.assert_called_once_with("api.github.com", timeout=10)
                transport.return_value.request.assert_called_once()
                transport.return_value.close.assert_called_once()
        for error in (TimeoutError("secret"), OSError("secret")):
            transport = _transport()
            transport.return_value.request.side_effect = error
            with self.assertRaises(GitHubError) as failure:
                fetch_comments(_BASE, token="secret", transport=transport)
            self.assertNotIn("secret", str(failure.exception))
            transport.return_value.close.assert_called_once()

    def test_response_bounds_and_invalid_data(self):
        for data in (b"bad json", {}, [None], [_COMMENT] * 2, [dict(_COMMENT, id=-1)], [dict(_COMMENT, body=None)],
                     [dict(_COMMENT, created_at="2026-12-17")], [dict(_COMMENT, body="\udfff")],
                     [dict(_COMMENT, html_url="file:///C:/secret")], [dict(_COMMENT, html_url=f"{_BASE}2/issues/82")],
                     [dict(_COMMENT, html_url=f"{_BASE}/issues/82#" + "x" * 4096)]):
            with self.subTest(kind=type(data)), self.assertRaises(GitHubError):
                fetch_comments(_BASE, per_page=1, transport=_transport(data))
        with patch("flowpilot_desktop.github_comments._MAX_BYTES", 64), self.assertRaisesRegex(GitHubError, "exceeds"):
            fetch_comments(_BASE, transport=_transport([_COMMENT]))
        with patch("flowpilot_desktop.github_comments.monotonic", side_effect=[10, 31]), self.assertRaisesRegex(
            GitHubError, "timed out",
        ):
            fetch_comments(_BASE, transport=_transport([_COMMENT]))
