#!/usr/bin/env python3

import json
import logging
from argparse import ArgumentParser
from dataclasses import dataclass
from http import HTTPMethod
from http import HTTPStatus
from http.client import HTTPException
from typing import Self
from urllib.error import HTTPError
from urllib.error import URLError
from urllib.parse import urljoin
from urllib.request import HTTPRedirectHandler
from urllib.request import Request
from urllib.request import build_opener

DEFAULT_TIMEOUT = 5.0

logging.basicConfig()
logger = logging.getLogger(__name__)

parser = ArgumentParser(description="Run the IPKISS interview challenge test suite against a local or remote API.")
parser.add_argument(
    "base_url",
    help="Base URL of the application under test (e.g. http://localhost:8080)",
)
parser.add_argument(
    "--timeout",
    type=float,
    default=DEFAULT_TIMEOUT,
    help=f"Per-request timeout in seconds (default: {DEFAULT_TIMEOUT})",
)


@dataclass()
class Args:
    """
    Parsed command-line arguments.

    Attributes:
        base_url: Base URL of the application under test.
        timeout: Per-request timeout in seconds.

    """

    base_url: str = ""
    timeout: float = DEFAULT_TIMEOUT


@dataclass(frozen=True)
class TestCase:
    """
    A single request to send and the response it is expected to produce.

    Attributes:
        description: Human-readable name of the case.
        method: HTTP method of the request.
        path: Request path and query, resolved against the base URL.
        body: Request body (sent only for POST, PUT and PATCH).
        expected_status: Expected HTTP status of the response.
        expected_body: Expected response body (compared as JSON when both sides parse).

    """

    # NOTE: stops pytest from trying to collect this dataclass as a test class.
    __test__ = False

    description: str
    method: HTTPMethod
    path: str
    body: str
    expected_status: HTTPStatus
    expected_body: str


@dataclass(frozen=True)
class TestResult:
    """
    The outcome of running one ``TestCase``.

    Attributes:
        description: Human-readable name of the case.
        request: Summary of the request that was sent.
        expected: Summary of the expected status and body.
        got: Summary of the status and body received, or ``err <reason>`` on a network failure.
        success: Whether the response matched the expectation.

    """

    # NOTE: stops pytest from trying to collect this dataclass as a test class.
    __test__ = False

    description: str
    request: str
    expected: str
    got: str
    success: bool


class _NoRedirectHandler(HTTPRedirectHandler):
    """
    urllib redirect handler that never follows redirects.

    """

    def redirect_request(self: Self, req, fp, code, msg, headers, newurl) -> None:  # noqa: ANN001, ARG002
        """
        Refuse to follow redirects so the 3xx response itself is what gets validated.

        Args:
            req: Original request.
            fp: Response body file object.
            code: HTTP status code of the redirect.
            msg: HTTP status message.
            headers: Response headers.
            newurl: Redirect target.

        Returns:
            Always ``None``, which makes urllib raise ``HTTPError`` for the 3xx response.

        """
        return


_OPENER = build_opener(_NoRedirectHandler())


TEST_CASES: list[TestCase] = [
    TestCase(
        description="Reset state before starting tests",
        method=HTTPMethod.POST,
        path="/reset",
        body="",
        expected_status=HTTPStatus.OK,
        expected_body="OK",
    ),
    TestCase(
        description="Get balance for non-existing account",
        method=HTTPMethod.GET,
        path="/balance?account_id=1234",
        body="",
        expected_status=HTTPStatus.NOT_FOUND,
        expected_body="0",
    ),
    TestCase(
        description="Create account with initial balance",
        method=HTTPMethod.POST,
        path="/event",
        body='{"type":"deposit", "destination":"100", "amount":10}',
        expected_status=HTTPStatus.CREATED,
        expected_body='{"destination": {"id":"100", "balance":10}}',
    ),
    TestCase(
        description="Deposit into existing account",
        method=HTTPMethod.POST,
        path="/event",
        body='{"type":"deposit", "destination":"100", "amount":10}',
        expected_status=HTTPStatus.CREATED,
        expected_body='{"destination": {"id":"100", "balance":20}}',
    ),
    TestCase(
        description="Get balance for existing account",
        method=HTTPMethod.GET,
        path="/balance?account_id=100",
        body="",
        expected_status=HTTPStatus.OK,
        expected_body="20",
    ),
    TestCase(
        description="Withdraw from non-existing account",
        method=HTTPMethod.POST,
        path="/event",
        body='{"type":"withdraw", "origin":"200", "amount":10}',
        expected_status=HTTPStatus.NOT_FOUND,
        expected_body="0",
    ),
    TestCase(
        description="Withdraw from existing account",
        method=HTTPMethod.POST,
        path="/event",
        body='{"type":"withdraw", "origin":"100", "amount":5}',
        expected_status=HTTPStatus.CREATED,
        expected_body='{"origin": {"id":"100", "balance":15}}',
    ),
    TestCase(
        description="Transfer from existing account",
        method=HTTPMethod.POST,
        path="/event",
        body='{"type":"transfer", "origin":"100", "amount":15, "destination":"300"}',
        expected_status=HTTPStatus.CREATED,
        expected_body='{"origin": {"id":"100", "balance":0}, "destination": {"id":"300", "balance":15}}',
    ),
    TestCase(
        description="Transfer from non-existing account",
        method=HTTPMethod.POST,
        path="/event",
        body='{"type":"transfer", "origin":"200", "amount":15, "destination":"300"}',
        expected_status=HTTPStatus.NOT_FOUND,
        expected_body="0",
    ),
]


def main() -> None:
    """
    Parse CLI arguments, run the suite, print the results and exit.

    Exit codes: 0 when every case passes, 1 when any case fails, 2 on an unexpected error.

    Raises:
        SystemExit: Always, with the exit code described above.

    """
    args = parser.parse_args(namespace=Args())
    try:
        results = run_suite(args.base_url, timeout=args.timeout)
    except Exception as exc:
        logger.exception("Error running test suite")
        raise SystemExit(2) from exc
    for r in results:
        print(_fmt_result(r))  # noqa: T201
    passed = sum(1 for r in results if r.success)
    print(f"\nSummary: {passed}/{len(results)} passed")  # noqa: T201
    status = 0 if all(r.success for r in results) else 1
    raise SystemExit(status)


def run_suite(base_url: str, timeout: float = DEFAULT_TIMEOUT) -> list[TestResult]:
    """
    Run every test case, in order, against the application under test.

    Args:
        base_url: Base URL of the application under test.
        timeout: Per-request timeout in seconds.

    Returns:
        One result per entry in ``TEST_CASES``, in the same order.

    """
    return [run_test_case(base_url, case, timeout=timeout) for case in TEST_CASES]


def run_test_case(base_url: str, case: TestCase, timeout: float = DEFAULT_TIMEOUT) -> TestResult:
    """
    Send one request and compare the response with the expected status and body.

    Network failures (timeouts, refused connections, truncated responses) are recorded as
    failed results instead of being raised, so one bad case does not abort the whole run.

    Args:
        base_url: Base URL of the application under test.
        case: Test case to run.
        timeout: Per-request timeout in seconds.

    Returns:
        The outcome of the case.

    """
    url = urljoin(base_url, case.path)
    data = None
    if case.method in (HTTPMethod.POST, HTTPMethod.PUT, HTTPMethod.PATCH):
        data = case.body.encode("utf-8")
    headers = {
        "Accept": "application/json, text/plain",
        "Content-Type": "application/json",
    }
    req = Request(url=url, data=data, method=case.method, headers=headers)  # noqa: S310
    request_summary = f"{case.method} {case.path} {case.body}".strip()
    expected_summary = f"{case.expected_status} {case.expected_body}"
    try:
        try:
            with _OPENER.open(req, timeout=timeout) as r:
                status = r.status
                body = r.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            status = exc.code
            try:
                body = exc.read().decode("utf-8", errors="replace")
            finally:
                exc.close()
    except TimeoutError:
        return _error_result(case, request_summary, expected_summary, f"timed out after {timeout}s")
    except URLError as exc:
        return _error_result(case, request_summary, expected_summary, f"{type(exc.reason).__name__}: {exc.reason}")
    except (HTTPException, OSError) as exc:
        return _error_result(case, request_summary, expected_summary, f"{type(exc).__name__}: {exc}")
    success = (status == case.expected_status) and _cmp_body(body, case.expected_body)
    return TestResult(
        description=case.description,
        request=request_summary,
        expected=expected_summary,
        got=f"{status} {body}",
        success=success,
    )


def _error_result(case: TestCase, request_summary: str, expected_summary: str, reason: str) -> TestResult:
    """
    Build a failed result for a request that never produced an HTTP response.

    Args:
        case: Test case that was being run.
        request_summary: Human-readable summary of the request.
        expected_summary: Human-readable summary of the expected response.
        reason: Short description of the network error.

    Returns:
        A failed ``TestResult`` whose ``got`` field is prefixed with ``err``.

    """
    return TestResult(
        description=case.description,
        request=request_summary,
        expected=expected_summary,
        got=f"err {reason}",
        success=False,
    )


def _cmp_body(a: str, b: str) -> bool:
    """
    Compare two response bodies, ignoring JSON formatting and key order.

    Bodies that are not valid JSON are compared as plain strings.

    Args:
        a: First body.
        b: Second body.

    Returns:
        ``True`` if the bodies are equivalent.

    """
    try:
        a_value = json.loads(a)
        b_value = json.loads(b)
    except json.JSONDecodeError:
        return a == b
    return json.dumps(a_value, sort_keys=True) == json.dumps(b_value, sort_keys=True)


def _fmt_result(result: TestResult) -> str:
    """
    Format a result as a multi-line, human-readable block.

    Args:
        result: Result to format.

    Returns:
        The formatted text, with the received response sanitized for the terminal.

    """
    icon = "PASS" if result.success else "FAIL"
    return (
        f"[{icon}] {result.description}\n"
        f"  Request:  {result.request}\n"
        f"  Expected: {result.expected}\n"
        f"  Got:      {_sanitize_for_terminal(result.got)}"
    )


def _sanitize_for_terminal(text: str) -> str:
    """
    Escape non-printable characters so a response body cannot spoof or corrupt terminal output.

    Args:
        text: Raw text received from the application under test.

    Returns:
        The text with every non-printable character replaced by a visible escape sequence.

    """
    # NOTE: 0x100 is the first code point that does not fit in two hex digits (Latin-1 is 0x00-0xFF).
    # Below it we emit a uniform ``\xNN`` (so "\r" becomes ``\x0d``, not ``\r``, and ESC becomes ``\x1b``).
    # At or above it ``\xNN`` would be ambiguous, so we defer to ``unicode_escape`` (``\uNNNN``/``\UNNNNNNNN``).
    return "".join(
        ch
        if ch.isprintable()
        else (f"\\x{ord(ch):02x}" if ord(ch) < 0x100 else ch.encode("unicode_escape").decode("ascii"))
        for ch in text
    )


if __name__ == "__main__":
    main()
