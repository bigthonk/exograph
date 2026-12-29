"""Regression checks against the portable binary. See README.md."""

import contextlib
import io
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import run

BINARY = Path(os.environ.get("EXOGRAPH_BINARY") or run.DEFAULT).resolve()


class Restart(unittest.TestCase):
    def test_isolated_runs(self):
        for case, phase in (("orderly", "standing stream ended"),
                            ("interrupted-read", "read incomplete"),
                            ("incomplete-stream", "append unknown")):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as home:
                result = subprocess.run(
                    [sys.executable, run.__file__, "--binary", BINARY, "--case", case],
                    env={"HOME": home, "TMPDIR": home, "PATH": os.environ["PATH"]},
                    text=True, capture_output=True, timeout=300)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(result.stderr, "")
                self.assertEqual(list(Path(home).iterdir()), [])
                self.assertNotIn("exg_", result.stdout)
                for expected in (phase, "old session refused", "revoked credential refused",
                                 "fresh status verified", "same evidence", "one append", "PASS"):
                    self.assertIn(expected, result.stdout)

    def test_standing_stream_survives_an_idle_keepalive(self):
        prime = run.prime
        idle_streams = []

        def idle(stream):
            pending = prime(stream)
            # Leave the server's first idle comment queued for the shutdown check.
            if select.select([stream.sock], [], [], 25)[0]:
                idle_streams.append(stream.seconds)
            return pending

        for case in run.CASES:
            with self.subTest(case=case):
                output = io.StringIO()
                with patch.object(run, "prime", idle), contextlib.redirect_stdout(output):
                    self.assertTrue(run.check(BINARY, case), output.getvalue())
        self.assertEqual(len(idle_streams), len(run.CASES), "missing keepalive")
        self.assertGreater(min(idle_streams), 60 + run.STOP)

    def test_full_note_span_does_not_replace_the_decision_span(self):
        tool = run.Client.tool

        def span(client, name, args, *extra):
            answer = tool(client, name, args, *extra)
            if name == "read":
                answer["loc"]["lines"] = [1, len(answer["text"].splitlines())]
            return answer

        output = io.StringIO()
        with patch.object(run.Client, "tool", span), contextlib.redirect_stdout(output):
            self.assertTrue(run.check(BINARY, "orderly"), output.getvalue())

    def test_extra_event_in_the_priming_chunk_is_not_lost(self):
        listen = run.Client.listen

        def extra(client):
            stream = listen(client)
            chunk = stream.chunk

            def first():
                stream.chunk = chunk
                data = chunk()
                while data and b"\n\n" not in data:
                    part = chunk()
                    if not part:
                        break
                    data += part
                return data + b"data: unexpected\n\n"

            stream.chunk = first
            return stream

        output = io.StringIO()
        with patch.object(run.Client, "listen", extra), contextlib.redirect_stdout(output):
            self.assertFalse(run.check(BINARY, "orderly"))
        self.assertIn("unexpected standing stream data", output.getvalue())

    def test_missing_private_fixture_cannot_prove_denial(self):
        serve = run.LocalRoot.serve

        def lose_private(host):
            if host.process is not None:
                (Path(host.root) / "vaults" / run.PRIVATE["vault"] / run.PRIVATE["note"]).unlink()
            return serve(host)

        output = io.StringIO()
        with patch.object(run.LocalRoot, "serve", lose_private), contextlib.redirect_stdout(output):
            self.assertFalse(run.check(BINARY, "orderly"))
        self.assertIn("private fixture", output.getvalue())

    def test_unindexed_notes_wait_for_a_complete_search(self):
        tool = run.Client.tool
        searches = []

        def lag(client, name, args, *extra):
            answer = tool(client, name, args, *extra)
            if name == "search" and client.session not in searches:
                searches.append(client.session)
                return {"hits": [], "more": False, "unindexed": {"notes": True}}
            return answer

        output = io.StringIO()
        with patch.object(run.Client, "tool", lag), contextlib.redirect_stdout(output):
            self.assertTrue(run.check(BINARY, "orderly"), output.getvalue())
        self.assertEqual(len(searches), 2)

    def reject(self, change, reason, case="orderly"):
        tool = run.Client.tool
        output = io.StringIO()

        def changed(client, name, args, *extra):
            return change(lambda: tool(client, name, args, *extra), client, name, args)

        with patch.object(run.Client, "tool", changed), contextlib.redirect_stdout(output):
            self.assertFalse(run.check(BINARY, case))
        self.assertIn(reason, output.getvalue().splitlines()[-1])
        self.assertNotIn("PASS", output.getvalue())

    def test_cached_status_cannot_verify_a_new_session(self):
        cached = []

        def reuse(call, client, name, args):
            if client.label == "B" and name == "status":
                if not cached:
                    cached.append(call())
                return cached[0]
            return call()

        for case in run.CASES:
            with self.subTest(case=case):
                cached.clear()
                self.reject(reuse, "fresh handshake", case)

    def test_stale_and_revoked_sessions_must_stay_refused(self):
        post = run.Wire.post
        for status, reason in ((404, "old session still valid"), (401, "revoked session not refused")):
            with self.subTest(status=status):
                output = io.StringIO()

                def accepted(wire, *args, **kwargs):
                    answer = post(wire, *args, **kwargs)
                    if answer.status == status and wire.calls[0][0] == "ping":
                        answer.response.status = 200
                    return answer

                with patch.object(run.Wire, "post", accepted), contextlib.redirect_stdout(output):
                    self.assertFalse(run.check(BINARY, "orderly"))
                self.assertIn(reason, output.getvalue())

    def test_wrong_reader(self):
        def wrong(call, client, name, args):
            answer = call()
            if client.label == "B" and name == "status":
                answer["server"]["chain"] = ["agent:other"]
            return answer

        self.reject(wrong, "identity")

    def test_partial_search_with_a_hit_is_incomplete(self):
        def partial(call, client, name, args):
            answer = call()
            if name == "search":
                answer["partial"] = [run.NOTE]
            return answer

        self.reject(partial, "incomplete search")

    def test_changed_evidence_and_incomplete_answers(self):
        for field, reason in (("author", "author"), ("source", "citation"), ("id", "disagree"),
                              ("truncated", "incomplete"), ("missing", "unknown"),
                              ("span", "incomplete"), ("next", "incomplete")):
            with self.subTest(field=field):
                seen = []

                def change(call, client, name, args):
                    answer = call()
                    if name == "read" and args.get("note") == run.NOTE["note"]:
                        seen.append(True)
                        if len(seen) == 2:
                            if field == "author":
                                answer["lines"][0]["author"]["id"] = "wrong"
                            elif field == "source":
                                answer["lines"][0]["sources"][0]["at"] = "m2"
                            elif field == "id":
                                answer["lines"][0]["loc"]["line_id"] = "wrong"
                            elif field == "missing":
                                raise run.ToolError("not_found")
                            elif field == "span":
                                answer["loc"]["lines"] = [1, 2]
                            elif field == "next":
                                answer["next"] = [3, 4]
                            else:
                                answer["truncated"] = True
                    return answer

                for case in run.CASES:
                    with self.subTest(case=case):
                        seen.clear()
                        self.reject(change, reason, case)

    def test_even_a_refused_retry_counts(self):
        def retry(call, client, name, args):
            try:
                return call()
            except run.Failure as error:
                if name == "note_append" and error.reason == "stream_cut":
                    with self.assertRaises(run.ToolError):
                        call()
                raise

        self.reject(retry, "append count", "incomplete-stream")


if __name__ == "__main__":
    unittest.main()
