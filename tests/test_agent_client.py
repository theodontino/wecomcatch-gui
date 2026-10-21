"""Synthetic coverage for fixed-loopback evidence and confirmed local review."""

import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stdout
from http.cookiejar import Cookie
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient

from wecomcatch import __version__
from wecomcatch.agent_client import AgentClient, AgentError, capabilities, main
from wecomcatch.database import SCHEMA
from wecomcatch.evidence_browser import EvidenceService, register_evidence_routes


class AgentClientTest(unittest.TestCase):
    def identity(self):
        return {
            "service": "wecomcatch-gui",
            "apiVersion": "v1",
            "appVersion": __version__,
            "pid": 1,
        }

    def test_capabilities_offline_and_structured_parse_errors(self):
        with patch.object(AgentClient, "_get", side_effect=AssertionError("no network")):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["capabilities"]), 0)
            self.assertEqual(
                json.loads(output.getvalue()),
                {"ok": True, "data": {**capabilities(), "port": 3210}},
            )
        for args in (
            ["--url", "https://example.invalid", "status"],
            ["sync"],
            ["--port", "0", "status"],
            ["messages"],
            ["--port", "invalid", "status"],
        ):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(args), 2)
            result = json.loads(output.getvalue())
            self.assertEqual(result["error"]["code"], "agent_invalid_arguments")
            self.assertNotIn("example.invalid", output.getvalue())

    def test_identity_before_evidence_and_wrong_runtime_rejected(self):
        client = AgentClient(3211)
        packet = {"selectedContext": [], "markdown": "Synthetic review"}
        with patch.object(client, "_get", side_effect=[self.identity(), packet]) as get:
            self.assertEqual(client.request("packet", "synthetic-id", query="Synthetic"), packet)
            self.assertEqual(get.call_args_list[0].args, ("/api/v1/runtime/identity",))
            self.assertEqual(
                get.call_args_list[1].args,
                ("/api/v1/evidence/conversations/synthetic-id/packet", {"query": "Synthetic"}),
            )
        for key in ("service", "apiVersion", "appVersion"):
            identity = self.identity()
            identity[key] = "wrong"
            with patch.object(client, "_get", return_value=identity) as get:
                with self.assertRaises(AgentError) as caught:
                    client.request("status")
                self.assertEqual(caught.exception.code, "agent_wrong_runtime")
                self.assertEqual(get.call_count, 1)

    def test_fixed_origin_get_routes_and_unavailable_safe(self):
        client = AgentClient(3211)
        self.assertEqual(client.base_url, "http://127.0.0.1:3211")
        with patch.object(
            client.opener, "open", side_effect=URLError("private url/body")
        ) as opener:
            with self.assertRaises(AgentError) as caught:
                client.request("status")
            self.assertEqual(caught.exception.code, "agent_backend_unavailable")
            self.assertNotIn("private", caught.exception.message)
            request = opener.call_args.args[0]
            self.assertEqual(request.full_url, "http://127.0.0.1:3211/api/v1/runtime/identity")
            self.assertEqual(request.method, "GET")
        for route in (
            "https://example.invalid",
            "/api/v1/sync/start",
            "/api/v1/evidence/status/../../sync",
        ):
            with self.assertRaises(AgentError) as caught:
                client._get(route)
            self.assertEqual(caught.exception.code, "agent_route_not_allowed")

    def test_http_error_does_not_echo_contents_and_redirects_refused(self):
        client = AgentClient()
        for status, code in ((302, "agent_redirect_refused"), (500, "agent_backend_error")):
            error = HTTPError(
                "private url",
                status,
                "private body",
                {},
                io.BytesIO(b'{"detail":"private content"}'),
            )
            with patch.object(client.opener, "open", side_effect=error):
                with self.assertRaises(AgentError) as caught:
                    client._get("/api/v1/evidence/status")
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn("private", caught.exception.message)

    def test_workflow_fixed_routes_identity_and_dry_run(self):
        client = AgentClient(3211)
        with patch.object(client, "_get", side_effect=[self.identity(), {"candidates": []}]) as get:
            self.assertEqual(client.workflow("review-list"), {"candidates": []})
            self.assertEqual(get.call_args_list[1].args, ("/api/v1/review-workflow/candidates",))
        with (
            patch.object(client, "verify_identity") as identity,
            patch.object(client, "_post") as post,
            patch.object(
                client,
                "_get",
                return_value={
                    "sourceId": "synthetic-source",
                    "fingerprint": "synthetic-fingerprint",
                },
            ),
        ):
            client.workflow("publish", "synthetic-id")
            identity.assert_called_once()
            post.assert_called_once_with(
                "/api/v1/review-workflow/candidates/synthetic-id/publish",
                {
                    "sourceId": "synthetic-source",
                    "expectedFingerprint": "synthetic-fingerprint",
                    "dryRun": True,
                },
            )
        for path in ("/api/v1/sync/start", "/api/v1/evidence/status", "https://example.invalid"):
            with self.assertRaises(AgentError) as caught:
                client._post(path, {"dryRun": False})
            self.assertEqual(caught.exception.code, "agent_route_not_allowed")

    def test_post_requires_cookie_and_sends_exact_origin(self):
        client = AgentClient(3211)
        route = "/api/v1/review-workflow/candidates/synthetic-id/confirm"
        with patch.object(client, "_get", return_value={"token": "synthetic-token"}):
            with self.assertRaises(AgentError) as caught:
                client._post(route, {"dryRun": True})
            self.assertEqual(caught.exception.code, "agent_csrf_unavailable")
            client.cookies.set_cookie(
                Cookie(
                    0,
                    "wcc_csrf",
                    "synthetic-token",
                    None,
                    False,
                    "127.0.0.1",
                    False,
                    False,
                    "/",
                    True,
                    False,
                    None,
                    True,
                    None,
                    None,
                    {},
                    False,
                )
            )
            with patch.object(client, "_send", return_value={"dryRun": True}) as send:
                client._post(route, {"dryRun": True})
            request = send.call_args.args[0]
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.get_header("Origin"), client.base_url)
            self.assertEqual(request.get_header("X-csrf-token"), "synthetic-token")
            self.assertEqual(json.loads(request.data), {"dryRun": True})

    def test_cli_write_default_dry_run_and_explicit_stdin(self):
        client = Mock()
        client.workflow.return_value = {"dryRun": True}
        for command in ("confirm", "publish", "recover"):
            with (
                patch("wecomcatch.agent_client.AgentClient", return_value=client),
                patch("sys.stdin", side_effect=AssertionError("dry run must not read stdin")),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main([command, "synthetic-id"]), 0)
            client.workflow.assert_called_with(command, "synthetic-id", {"dryRun": True})
            for raw in (
                "",
                "{}",
                "null",
                '{"confirmation":true}',
                json.dumps(
                    {
                        "sourceId": "synthetic-source",
                        "expectedFingerprint": "synthetic-fingerprint",
                        "confirmation": f"{command.upper()}_EVIDENCE:synthetic-id",
                        "dryRun": False,
                    }
                ),
                json.dumps(
                    {
                        "sourceId": "synthetic-source",
                        "expectedFingerprint": "synthetic-fingerprint",
                        "confirmation": "CONFIRM_EVIDENCE:other-id",
                    }
                ),
            ):
                with (
                    patch("wecomcatch.agent_client.AgentClient", return_value=client),
                    patch("sys.stdin", io.StringIO(raw)),
                    redirect_stdout(io.StringIO()) as output,
                ):
                    self.assertEqual(main([command, "synthetic-id", "--apply"]), 2)
                self.assertEqual(
                    json.loads(output.getvalue())["error"]["code"], "agent_confirmation_required"
                )
            body = {
                "sourceId": "synthetic-source",
                "expectedFingerprint": "synthetic-fingerprint",
                "confirmation": f"{command.upper()}_EVIDENCE:synthetic-id",
            }
            with (
                patch("wecomcatch.agent_client.AgentClient", return_value=client),
                patch("sys.stdin", io.StringIO(json.dumps(body))),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main([command, "synthetic-id", "--apply"]), 0)
            client.workflow.assert_called_with(command, "synthetic-id", {**body, "dryRun": False})

    def test_workflow_errors_preserve_safe_codes_only(self):
        client = AgentClient()
        error = HTTPError(
            "private url",
            409,
            "private body",
            {},
            io.BytesIO(
                json.dumps(
                    {"detail": {"code": "evidence_changed", "message": "private evidence"}}
                ).encode()
            ),
        )
        with patch.object(client.opener, "open", side_effect=error):
            with self.assertRaises(AgentError) as caught:
                client._get("/api/v1/review-workflow/candidates/synthetic-id")
        self.assertEqual(caught.exception.code, "evidence_changed")
        self.assertNotIn("private", caught.exception.message)

    def test_cli_packet_uses_identical_shared_api_service_data(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.sqlite3"
            with sqlite3.connect(path) as db:
                db.executescript(SCHEMA)
                db.execute(
                    "INSERT INTO conversation_registry VALUES ('synthetic-id','synthetic','2026-01-01',0)"
                )
                db.execute(
                    "INSERT INTO conversation_observations (scan_id,registry_id,observed_title,observed_at) VALUES ('synthetic','synthetic-id','Synthetic review','2026-01-01')"
                )
                db.execute(
                    "INSERT INTO messages (id,conversation_id,content,sent_at,direction,sequence_order,message_type,created_at) VALUES ('synthetic-message','synthetic-id','Synthetic evidence','2026-01-02','incoming',1,'text','2026-01-02')"
                )
            before = path.read_bytes()
            app = FastAPI()
            app.get("/api/v1/runtime/identity")(self.identity)
            register_evidence_routes(app, lambda: path)
            with TestClient(app) as api:

                def api_get(request, timeout):
                    self.assertEqual(request.method, "GET")
                    parsed = urlsplit(request.full_url)
                    self.assertEqual(parsed.netloc, "127.0.0.1:3211")
                    response = api.get(parsed.path + ("?" + parsed.query if parsed.query else ""))
                    self.assertEqual(response.status_code, 200)
                    return io.BytesIO(response.content)

                client = AgentClient(3211)
                with patch.object(client.opener, "open", side_effect=api_get):
                    with patch("wecomcatch.agent_client.AgentClient", return_value=client):
                        output = io.StringIO()
                        with redirect_stdout(output):
                            self.assertEqual(
                                main(
                                    [
                                        "--port",
                                        "3211",
                                        "packet",
                                        "synthetic-id",
                                        "--query",
                                        "evidence",
                                    ]
                                ),
                                0,
                            )
                result = json.loads(output.getvalue())
                expected = EvidenceService(lambda: path).packet("synthetic-id", query="evidence")
                self.assertEqual(result, {"ok": True, "data": expected})
            self.assertEqual(before, path.read_bytes())

    def test_cli_matches_shared_workflow_on_isolated_synthetic_fixture(self):
        repo = Path(__file__).resolve().parents[1]
        # A fresh interpreter establishes every runtime path before importing WCG.
        script = textwrap.dedent("""\
            import io, json, sys
            from contextlib import redirect_stdout
            from email.message import Message
            from pathlib import Path
            from unittest.mock import patch
            from urllib.error import HTTPError
            from urllib.parse import urlsplit
            sys.path.insert(0, 'scripts')
            from prepare_review_demo import prepare
            root = Path(sys.argv[1])
            prepare(root)
            from fake_review_receipt import write_receipt
            from fastapi.testclient import TestClient
            from wecomcatch.agent_client import AgentClient, main
            from wecomcatch.gui_api import create_app
            from wecomcatch.review_workflow import get_review_candidate
            client = AgentClient(3210)
            app = create_app(static_directory=root / 'missing', allow_test_client=True)
            with TestClient(app) as api:
                def bridge(request, timeout):
                    parsed = urlsplit(request.full_url)
                    assert parsed.netloc == '127.0.0.1:3210'
                    client.cookies.add_cookie_header(request)
                    response = api.request(request.method, parsed.path,
                        headers=dict(request.header_items()), content=request.data)
                    headers = Message()
                    for key, value in response.headers.multi_items():
                        headers.add_header(key, value)
                    stream = io.BytesIO(response.content)
                    stream.info = lambda: headers
                    client.cookies.extract_cookies(stream, request)
                    if response.status_code >= 400:
                        raise HTTPError(request.full_url, response.status_code, 'safe', headers, stream)
                    return stream
                def run(arguments, body=None):
                    output = io.StringIO()
                    with patch('wecomcatch.agent_client.AgentClient', return_value=client), \
                         patch.object(client.opener, 'open', side_effect=bridge), \
                         patch('sys.stdin', io.StringIO(json.dumps(body) if body else '')), \
                         redirect_stdout(output):
                        code = main(arguments)
                    result = json.loads(output.getvalue())
                    assert code == 0, result
                    return result['data']
                candidate_id = 'synthetic-segment-a'
                assert len(run(['review-list'])['candidates']) == 2
                candidate = run(['review', candidate_id])
                assert candidate == get_review_candidate(candidate_id, 'synthetic-review')
                archive = root / 'runtime/archive.sqlite3'
                archive_before = archive.read_bytes()
                gui = root / 'runtime/gui.sqlite3'
                gui_before = gui.read_bytes()
                assert run(['confirm', candidate_id])['dryRun'] is True
                assert gui.read_bytes() == gui_before
                def applied(action):
                    return run([action, candidate_id, '--apply'], {
                        'sourceId': candidate['sourceId'],
                        'expectedFingerprint': candidate['fingerprint'],
                        'confirmation': action.upper() + '_EVIDENCE:' + candidate_id,
                    })
                assert applied('confirm')['status'] == 'confirmed'
                assert run(['publish', candidate_id])['dryRun'] is True
                assert not (root / 'student-track-exchange/v1/packages').exists()
                publication = applied('publish')
                assert publication['candidate']['durableState']['markerValid']
                package = root / 'student-track-exchange/v1/packages/synthetic-review/synthetic-segment-a.json'
                immutable = package.read_bytes()
                write_receipt(root, candidate_id, 'accepted', 'pending_review', None)
                assert run(['review', candidate_id])['receipt']['outcome'] == 'pending_review'
                package.with_suffix('.sha256').unlink()
                assert run(['recover', candidate_id])['dryRun'] is True
                assert not package.with_suffix('.sha256').exists()
                recovered = applied('recover')
                assert recovered['candidate']['durableState']['markerValid']
                assert recovered['candidate']['receipt']['outcome'] == 'pending_review'
                assert package.read_bytes() == immutable
                assert archive.read_bytes() == archive_before
            """)
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, "-c", script, str(Path(directory) / "synthetic")],
                cwd=repo,
                env={**os.environ, "PYTHONPATH": str(repo / "src")},
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_cli_envelope_matches_api_data(self):
        data = {"items": [{"id": "synthetic-id"}], "total": 1}
        client = Mock()
        client.request.return_value = data
        with patch("wecomcatch.agent_client.AgentClient", return_value=client):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--port", "3211", "search", "--query", "Synthetic"]), 0)
        self.assertEqual(json.loads(output.getvalue()), {"ok": True, "data": data})
        client.request.assert_called_once_with(
            "search", "", query="Synthetic", startDate="", endDate="", limit=250, offset=0
        )


if __name__ == "__main__":
    unittest.main()
