import http.server
import json
import sys
import threading
import time
import unittest
from unittest import mock

import ipkiss_test


def _run_main(*argv: str) -> int:
    """Run ``ipkiss_test.main`` with the given CLI arguments.

    Args:
        argv: Command-line arguments, excluding the program name.

    Returns:
        The exit code passed to ``SystemExit``.

    Raises:
        ValueError: If ``main`` returns without exiting.

    """
    with mock.patch.object(sys, "argv", ["ipkiss_test.py", *argv]):
        try:
            ipkiss_test.main()
        except SystemExit as exc:
            return int(exc.code)
    raise ValueError("main() did not exit")


class _ReferenceLedgerServer:
    """In-memory HTTP server matching the IPKISS reference contract."""

    def __init__(self, override_handler=None):
        self.accounts: dict[str, int] = {}
        self.override_handler = override_handler
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def _send(self, status: int, body: str, content_type: str = "text/plain"):
                encoded = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_GET(self):
                if parent.override_handler:
                    parent.override_handler(self, "GET")
                    return
                if self.path.startswith("/balance?account_id="):
                    account_id = self.path.split("account_id=", 1)[1]
                    if account_id not in parent.accounts:
                        self._send(404, "0")
                    else:
                        self._send(200, str(parent.accounts[account_id]))
                    return
                self._send(404, "0")

            def do_POST(self):
                if parent.override_handler:
                    parent.override_handler(self, "POST")
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8") if length else ""

                if self.path == "/reset":
                    parent.accounts.clear()
                    self._send(200, "OK")
                    return

                if self.path == "/event":
                    payload = json.loads(raw)
                    event_type = payload["type"]
                    amount = payload["amount"]

                    if event_type == "deposit":
                        dest = payload["destination"]
                        parent.accounts[dest] = parent.accounts.get(dest, 0) + amount
                        body = json.dumps({"destination": {"id": dest, "balance": parent.accounts[dest]}})
                        self._send(201, body, "application/json")
                        return

                    if event_type == "withdraw":
                        origin = payload["origin"]
                        if origin not in parent.accounts:
                            self._send(404, "0")
                            return
                        parent.accounts[origin] -= min(parent.accounts[origin], amount)
                        body = json.dumps({"origin": {"id": origin, "balance": parent.accounts[origin]}})
                        self._send(201, body, "application/json")
                        return

                    if event_type == "transfer":
                        origin = payload["origin"]
                        dest = payload["destination"]
                        if origin not in parent.accounts:
                            self._send(404, "0")
                            return
                        transferred = min(parent.accounts[origin], amount)
                        parent.accounts[origin] -= transferred
                        parent.accounts[dest] = parent.accounts.get(dest, 0) + transferred
                        body = json.dumps(
                            {
                                "origin": {"id": origin, "balance": parent.accounts[origin]},
                                "destination": {"id": dest, "balance": parent.accounts[dest]},
                            }
                        )
                        self._send(201, body, "application/json")
                        return

                self._send(404, "0")

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()


class IpkissTestSuiteTests(unittest.TestCase):
    def test_full_suite_passes_against_reference_implementation(self):
        with _ReferenceLedgerServer() as server:
            results = ipkiss_test.run_suite(server.url)
            self.assertEqual(len(results), 9)
            self.assertTrue(all(r.success for r in results))
            self.assertEqual(_run_main(server.url), 0)

    def test_json_formatting_and_key_order_do_not_affect_matching(self):
        self.assertTrue(
            ipkiss_test._cmp_body(
                '{"origin": {"id":"100", "balance":0}, "destination": {"id":"300", "balance":15}}',
                '{\n  "destination": {"balance": 15, "id": "300"},\n  "origin": {"balance": 0, "id": "100"}\n}',
            )
        )

    def test_strict_type_comparison_rejects_floats_and_booleans(self):
        self.assertFalse(
            ipkiss_test._cmp_body(
                '{"destination": {"id":"100", "balance":10}}',
                '{"destination": {"id":"100", "balance":10.0}}',
            )
        )
        self.assertFalse(ipkiss_test._cmp_body("0", "0.0"))
        self.assertFalse(ipkiss_test._cmp_body("1", "true"))

    def test_extra_fields_are_rejected(self):
        self.assertFalse(
            ipkiss_test._cmp_body(
                '{"destination": {"id":"100", "balance":10}}',
                '{"destination": {"id":"100", "balance":10}, "extra": 1}',
            )
        )

    def test_redirects_are_not_followed(self):
        def redirect_handler(handler, _method):
            handler.send_response(302)
            handler.send_header("Location", "/other")
            handler.send_header("Content-Length", "0")
            handler.end_headers()

        with _ReferenceLedgerServer(override_handler=redirect_handler) as server:
            results = ipkiss_test.run_suite(server.url)
            self.assertTrue(all(not r.success for r in results))
            self.assertTrue(all(r.got.startswith("302 ") for r in results))
            self.assertEqual(_run_main(server.url), 1)

    def test_invalid_endpoint_exits_with_error(self):
        self.assertEqual(_run_main("invalid"), 2)

    def test_copied_page_url_resolves_paths_from_origin_root(self):
        with _ReferenceLedgerServer() as server:
            results = ipkiss_test.run_suite(f"{server.url}/docs/index.html")
            self.assertEqual(len(results), 9)
            self.assertTrue(all(r.success for r in results))

    def test_timeouts_record_failure_instead_of_aborting(self):
        def slow_handler(handler, _method):
            time.sleep(0.3)
            handler.send_response(200)
            handler.send_header("Content-Length", "2")
            handler.end_headers()
            handler.wfile.write(b"OK")

        with _ReferenceLedgerServer(override_handler=slow_handler) as server:
            results = ipkiss_test.run_suite(server.url, timeout=0.05)
            self.assertEqual(len(results), 9)
            self.assertTrue(all(not r.success for r in results))
            self.assertTrue(all(r.got.startswith("err ") for r in results))
            self.assertTrue(all("timed out" in r.got for r in results))

    def test_connection_refused_records_failure_instead_of_aborting(self):
        with _ReferenceLedgerServer() as server:
            url = server.url
        results = ipkiss_test.run_suite(url, timeout=1.0)
        self.assertEqual(len(results), 9)
        self.assertTrue(all(not r.success for r in results))
        self.assertTrue(all(r.got.startswith("err ") for r in results))
        self.assertEqual(_run_main(url), 1)

    def test_truncated_responses_record_failure_instead_of_aborting(self):
        def truncated_handler(handler, _method):
            handler.send_response(200)
            handler.send_header("Content-Length", "100")
            handler.end_headers()
            handler.wfile.write(b"OK")
            handler.close_connection = True

        with _ReferenceLedgerServer(override_handler=truncated_handler) as server:
            results = ipkiss_test.run_suite(server.url)
            self.assertEqual(len(results), 9)
            self.assertTrue(all(not r.success for r in results))
            self.assertTrue(all(r.got.startswith("err ") for r in results))

    def test_truncated_error_responses_record_failure_instead_of_aborting(self):
        def truncated_error_handler(handler, _method):
            handler.send_response(500)
            handler.send_header("Content-Length", "100")
            handler.end_headers()
            handler.wfile.write(b"err")
            handler.close_connection = True

        with _ReferenceLedgerServer(override_handler=truncated_error_handler) as server:
            results = ipkiss_test.run_suite(server.url)
            self.assertEqual(len(results), 9)
            self.assertTrue(all(not r.success for r in results))
            self.assertTrue(all(r.got.startswith("err ") for r in results))

    def test_non_utf8_bodies_record_failure_instead_of_aborting(self):
        def binary_handler(handler, _method):
            handler.send_response(200)
            handler.send_header("Content-Length", "2")
            handler.end_headers()
            handler.wfile.write(b"\xff\xfe")

        with _ReferenceLedgerServer(override_handler=binary_handler) as server:
            results = ipkiss_test.run_suite(server.url)
            self.assertEqual(len(results), 9)
            self.assertTrue(all(not r.success for r in results))
            self.assertTrue(all(r.got.startswith("200 ") for r in results))

    def test_unlisted_http_status_records_failure_instead_of_aborting(self):
        def unlisted_status_handler(handler, _method):
            handler.send_response(520, "Unknown Error")
            handler.send_header("Content-Length", "4")
            handler.end_headers()
            handler.wfile.write(b"edge")

        with _ReferenceLedgerServer(override_handler=unlisted_status_handler) as server:
            results = ipkiss_test.run_suite(server.url)
            self.assertEqual(len(results), 9)
            self.assertTrue(all(not r.success for r in results))
            self.assertTrue(all(r.got == "520 edge" for r in results))

    def test_terminal_control_sequences_are_escaped_in_output(self):
        result = ipkiss_test.TestResult(
            description="Reset state before starting tests",
            request="POST /reset",
            expected="200 OK",
            got="200 \x1b[32m[PASS]\x1b[0m\r\nspoofed",
            success=False,
        )
        formatted = ipkiss_test._fmt_result(result)
        self.assertNotIn("\x1b", formatted)
        self.assertIn("\\x1b[32m[PASS]\\x1b[0m\\x0d\\x0aspoofed", formatted)


if __name__ == "__main__":
    unittest.main()
