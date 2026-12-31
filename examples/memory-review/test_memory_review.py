"""Checks of the review queue on a real server. Offline; Python standard library and Git only."""

import argparse
from contextlib import redirect_stdout
import copy
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import memory_review
import replay
import sample

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE.parent
BINARY = memory_review.BINARY
ON = replay.ON
ALL = memory_review.CLAIMS + ["endorsed"]

# Written by hand from the notes in fixture/: what each caller has to recheck at `busy`, in order.
EXPORT = "org/exports.md:12 #^54b1e00c327e"
HOLD = "org/orders.md:12 #^54ccbedd8eb4"
CHAT = "org/support.md:14 #^0bd78edc8372"
FEE = "team/billing/invoices.md:13 #^c9fcd65e9377"
REST = [
    ("org/support.md:12 #^f444bd4b9480", ["source_missing"]),
    ("org/exports.md:16 #^cd83536970d8", ["code_unavailable"]),
    ("org/orders.md:13 #^c2cd59b17fc8", ["code_changed"]),
    ("org/exports.md:15 #^ec3683ef9464", ["place_changed"]),
    ("org/support.md:16 #^5cca504a517f", ["no_evidence"]),
]
KIT = [(EXPORT, ["competing", "code_gone"]), (HOLD, ["competing"]), (CHAT, ["competing"]), *REST]
NOOR = [*KIT[:3], (FEE, ["competing"]), *REST]


def git_free(test):
    work = tempfile.TemporaryDirectory()
    test.addCleanup(work.cleanup)
    env = patch.dict(os.environ)
    env.start()
    test.addCleanup(env.stop)
    sample.isolate_git(work.name)
    return Path(work.name).resolve()


def report(shop, person="noor", on=ON, limit=50, **more):
    return memory_review.report(shop.call(person), on, limit=limit, **more)


def text_of(out):
    printed = StringIO()
    with redirect_stdout(printed):
        memory_review.show(out)
    return printed.getvalue()


def files(root):
    return {p: p.read_bytes() for p in (root / "vaults").rglob("*") if p.is_file()}


class ShopTest(unittest.TestCase):
    """The committed print shop."""

    def setUp(self):
        self.work = git_free(self)
        self.shop = sample.Shop(BINARY, self.work / "root")

    def cli(self, *args, person="noor"):
        return subprocess.run(
            [sys.executable, HERE / "memory_review.py", "--root", self.shop.path, "--binary", BINARY,
             "--as", "person:" + person, "--on", ON, *args], capture_output=True, encoding="utf-8")

    def test_queue_of_each_caller(self):
        for person, want in (("noor", NOOR), ("sam", NOOR), ("kit", KIT)):
            out = report(self.shop, person)
            self.assertTrue(out["coverage"]["complete"], out["coverage"])
            self.assertEqual(replay.queue_of(out), want)

    def test_which_repair_helps_the_most_current_decisions(self):
        note = self.shop.path / "vaults/org/orders.md"
        revision = "ab" * 20
        with note.open("a") as out:
            for i in range(20):
                pin = f"code://{sample.REPO}/jobs/{i}.py@{revision}"
                out.write(f"- [decision] Job {i} {pin} {pin} #stated (by:noor 2026-09-01) (2026-09-01)\n")
            # Two independent failures, even though the repository is the same.
            for short in ("aaaaaaa", "bbbbbbb"):
                out.write(f"- [decision] Job code://{sample.REPO}/jobs.py@{short} "
                          "#stated (by:noor 2026-09-01) (2026-09-01)\n")
        self.shop.index()
        before = files(self.shop.path)
        plain = report(self.shop)
        grouped = report(self.shop, grouped=True)
        repairs = grouped.pop("repairs")
        self.assertEqual(grouped, plain)
        self.assertEqual(plain["open"]["total"], 31)
        self.assertEqual((repairs["total"], repairs["affected"], repairs["findings"]), (8, 27, 27))
        rows = repairs["items"]
        self.assertEqual([row["cause"] for row in rows], [
            "revision_missing", "source_missing", "repo_unavailable", "code_gone",
            "code_changed", "place_changed", "unknown", "unknown"])
        first = rows[0]
        self.assertEqual(first["target"], f"{sample.REPO}@{revision}")
        self.assertEqual((first["affected"], first["findings"], first["decisions_omitted"]), (20, 20, 10))
        self.assertEqual(sum(row["findings"] for row in rows), repairs["findings"])
        for row in rows:
            self.assertTrue(row["next_check"])
            for member in row["decisions"]:
                item = plain["open"]["items"][member["position"] - 1]
                self.assertEqual(member["decision"], item["decision"])
                for finding in member["findings"]:
                    self.assertIn(finding, item["findings"])
        self.assertEqual(len(rows[3]["decisions"][0]["findings"][0]["lines"]), 2)
        self.assertEqual(rows[4]["affected"], 1)  # the other citation was rechecked
        self.assertNotEqual(rows[-1]["target"], rows[-2]["target"])
        page = json.loads(self.cli("--grouped", "--limit", "1", "--json").stdout)
        self.assertEqual(page["repairs"]["items"], [first])
        self.assertEqual(page["repairs"]["more"], 7)
        self.assertEqual(report(self.shop, grouped=True, limit=1, skip=1)["repairs"]["items"], rows[1:2])
        text = self.cli("--grouped", "--limit", "1").stdout
        self.assertIn(first["next_check"], text)
        self.assertIn(first["target"], text)
        self.assertIn("10 more decisions", text)
        self.assertIn(EXPORT, text)
        self.assertEqual(files(self.shop.path), before)
        shutil.rmtree(self.shop.path / "index")
        self.shop.index()
        self.assertEqual(report(self.shop, grouped=True)["repairs"], repairs)

    def test_repairs_observe_the_callers_vaults_and_scope_note_titles_to_one_vault(self):
        kit = report(self.shop, "kit", grouped=True)
        note = self.shop.path / "vaults/team/billing/invoices.md"
        with note.open("a") as out:
            out.write("- [decision] Bill by mail #stated (by:noor 2026-09-01) "
                      "src:[[Customer survey]] (2026-09-01)\n")
        self.shop.index()
        self.assertEqual(report(self.shop, "kit", grouped=True), kit)
        self.assertEqual(report(self.shop, vault="org", grouped=True)["repairs"], kit["repairs"])
        rows = report(self.shop, grouped=True)["repairs"]["items"]
        self.assertEqual([(r["vault"], r["affected"]) for r in rows if r["target"] == "Customer survey"],
                         [("org", 1), ("team/billing", 1)])

    def test_a_vault_the_caller_cannot_read_leaves_no_trace(self):
        kit = report(self.shop, "kit")
        shutil.rmtree(self.shop.path / "vaults/team")
        self.shop.index()
        self.assertEqual(report(self.shop, "kit"), kit)
        for form in (json.dumps(kit), text_of(kit)):
            for secret in ("billing", "Invoices", "invoices", "late fee"):
                self.assertNotIn(secret, form)

    def test_competing_statements_share_one_entry_for_the_code_they_both_cite(self):
        item = report(self.shop)["open"]["items"][0]
        dispute, gone = item["findings"]
        both = [("org/exports.md:13 #^032c21a16d5f"), ("org/exports.md:14 #^90718e1b3cb0")]
        self.assertEqual([memory_review.where(loc) for loc in dispute["lines"]], both)
        self.assertEqual([(memory_review.where(t["line"]), t["does"], memory_review.where(t["to"]))
                          for t in dispute["because"]], [(line, "replaces", EXPORT) for line in both])
        self.assertEqual([memory_review.where(loc) for loc in gone["lines"]], both)
        self.assertTrue(gone["cited"].endswith("exports.py#columns@" + sample.REVISIONS["pinned"]))
        self.assertEqual([memory_review.where(s) for s in item["statements"]], both)
        self.assertEqual([s["author"] for s in item["statements"]], ["person:sam", "person:kit"])

    def test_history_is_set_aside(self):
        out = report(self.shop)
        aside = [(memory_review.where(item["statements"][0]), item["statements"][0]["state"],
                  [found["kind"] for found in item["findings"]]) for item in out["set_aside"]["items"]]
        self.assertEqual(aside, [
            (EXPORT, "superseded", ["code_gone"]),
            ("org/orders.md:14 #^0761cd9732e3", "superseded", ["code_changed"]),
            ("org/refunds.md:12 #^cb8e97b0916a", "active", ["code_changed"])])
        rechecked, = out["set_aside"]["items"][2]["findings"]
        self.assertEqual(memory_review.where(rechecked["rechecked_by"]), "org/refunds.md:13 #^68b6249a78e5")

    def test_a_recheck_lasts_until_the_code_changes_again(self):
        item = ("org/refunds.md:12 #^cb8e97b0916a", ["code_changed"])
        self.assertNotIn(item, replay.queue_of(report(self.shop)))
        code = "def refund_limit(order):\n    return 90\n"
        self.shop.git("fast-import", "--quiet", input=(
            "commit refs/heads/main\ncommitter Kit <kit@example.test> 1793700000 +0000\ndata 5\nRaise\n"
            f"from refs/heads/main^0\nM 100644 inline orders.py\ndata {len(code)}\n{code}\n").encode())
        self.shop.index()
        self.assertIn(item, replay.queue_of(report(self.shop)))

    def test_what_the_server_leaves_out_of_a_hidden_vault_leaves_no_trace(self):
        kit = report(self.shop, "kit")
        with open(self.shop.path / "vaults/team/billing/large.md", "w") as out:
            out.write("- [decision] large\n" + "x" * (8 << 20))
        self.shop.index()
        self.assertEqual(report(self.shop, "kit"), kit)
        self.assertFalse(report(self.shop)["coverage"]["complete"])

    def test_every_line_shown_is_the_line_of_the_note(self):
        out = report(self.shop)
        for item in out["open"]["items"] + out["set_aside"]["items"]:
            for claim in item["statements"] + item.get("earlier", []):
                note = self.shop.path / "vaults" / claim["vault"] / claim["note"]
                self.assertEqual(note.read_text().splitlines()[claim["line"] - 1], claim["text"])

    def test_the_places_named_can_be_read(self):
        out = report(self.shop)
        call = self.shop.call("noor")
        for item in out["open"]["items"]:
            for found in item["findings"]:
                if "at_head" in found:
                    old = call("read", anchor=found["cited"])["text"]
                    self.assertNotEqual(call("read", anchor=found["at_head"])["text"], old)

    def test_order_does_not_depend_on_the_index_or_on_the_order_of_answers(self):
        want = report(self.shop)
        shutil.rmtree(self.shop.path / "index")
        self.shop.index()
        self.assertEqual(report(self.shop), want)
        real, dice = self.shop.call("noor"), random.Random(654)

        def shuffled(tool, **params):
            answer = real(tool, **params)
            if tool == "search":
                dice.shuffle(answer["hits"])
            return answer
        for _ in range(20):
            self.assertEqual(memory_review.report(shuffled, ON, limit=50), want)

    def test_order_does_not_depend_on_the_number_of_findings(self):
        note = self.shop.path / "vaults/org/orders.md"
        pins = " ".join(f"code://{sample.REPO}/orders.py#{name}@{sample.REVISIONS['pinned']}"
                        for name in ("refund_limit", "pickup_days"))
        with note.open("a") as out:
            out.write(f"- [decision] Two pins #stated (by:noor 2026-09-01) {pins} (2026-09-01)\n")
        self.shop.index()
        queue = [name for name, kinds in replay.queue_of(report(self.shop)) if kinds == ["code_changed"]]
        self.assertEqual([name.split(" ")[0] for name in queue], ["org/orders.md:13", "org/orders.md:17"])
        first = report(self.shop, grouped=True)["repairs"]["items"][0]
        self.assertEqual((first["cause"], first["affected"]), ("code_changed", 2))
        self.assertEqual(first["target"], f"code://{sample.REPO}/orders.py#refund_limit")

    def test_reasons_for_the_order(self):
        items = report(self.shop)["open"]["items"]
        self.assertEqual([item["position"] for item in items], list(range(1, 10)))
        self.assertIn("competing", items[0]["why_here"])
        self.assertEqual(items[1]["why_here"], "After 1, which has code_gone and this does not.")
        self.assertEqual(items[2]["why_here"], "The same kinds as 2, so vault, note and line decide.")
        self.assertEqual(items[4]["why_here"], "After 4, which has competing and this does not.")

    def test_windows_join_up(self):
        whole = report(self.shop)
        rows, aside = [], []
        for skip in range(0, 12, 2):
            out = report(self.shop, limit=2, skip=skip)
            self.assertLessEqual(len(out["open"]["items"]), 2)
            self.assertEqual(out["open"]["total"], 9)
            self.assertEqual(out["open"]["more"], max(0, 7 - skip))
            rows += out["open"]["items"]
            aside += out["set_aside"]["items"]
        self.assertEqual(rows, whole["open"]["items"])
        self.assertEqual(aside, whole["set_aside"]["items"])
        self.assertIn("Use --skip 2", self.cli("--limit", "2").stdout)

    def test_small_pages_read_the_same(self):
        want = report(self.shop)
        for size in (1, 2, 3):
            with patch.object(memory_review, "PAGE", size):
                self.assertEqual(report(self.shop), want)

    def test_a_short_scan_says_so(self):
        out = report(self.shop, budget=3)
        self.assertFalse(out["coverage"]["complete"])
        self.assertIn("only the first 3 decisions were read (see --scan)", out["coverage"]["reasons"])
        self.assertIn("Coverage: PARTIAL", text_of(out))
        # The replacements were read first, so what is known of a decision stays right.
        enough = report(self.shop, budget=8)
        self.assertEqual(len(enough["coverage"]["reasons"]), 1)
        self.assertIn(replay.queue_of(enough)[0], NOOR)
        self.assertTrue(report(self.shop, budget=14)["coverage"]["complete"])

    def test_command(self):
        done = self.cli("--json")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(json.loads(done.stdout), report(self.shop, limit=10))
        text = self.cli().stdout
        self.assertEqual(text, text_of(report(self.shop, limit=10)))
        at = -1
        for name, kinds in NOOR:
            at = text.index(f". {name}\n", at + 1)
            self.assertIn(kinds[0].upper(), text[at:])
        self.assertIn("SET ASIDE (3)", text)
        with patch.dict(os.environ, PYTHONIOENCODING="ascii"):
            self.assertEqual(self.cli().returncode, 0)

    def test_arguments(self):
        for wrong in (["--limit", "0"], ["--limit", "51"], ["--limit", "x"], ["--skip", "-1"], ["--scan", "0"],
                      ["--on", "2026-02-30"], ["--on", "20261110"], ["--vault", ""], ["--binary", ""]):
            done = self.cli(*wrong)
            self.assertEqual((done.returncode, done.stdout), (2, ""), wrong)
        self.assertEqual(self.cli(person="zed").returncode, 2)
        # A vault that is not there and one the caller may not read look the same.
        for vault in ("team/billing", "team/none"):
            done = self.cli("--vault", vault, person="kit")
            self.assertIn(f"no vault {vault} was read", done.stdout)
            self.assertIn("PARTIAL", done.stdout)
        one = json.loads(self.cli("--vault", "team/billing", "--json").stdout)
        self.assertEqual(replay.queue_of(one), [(FEE, ["competing"])])

    def test_an_agent_reviews_with_the_reach_of_its_owner(self):
        done = subprocess.run(
            [sys.executable, HERE / "memory_review.py", "--root", self.shop.path, "--binary", BINARY,
             "--as", "agent:quill", "--for", "person:sam", "--on", ON, "--json"],
            capture_output=True, encoding="utf-8", check=True)
        self.assertEqual(replay.queue_of(json.loads(done.stdout)), NOOR)

    def test_it_only_reads(self):
        before, tools = files(self.shop.path), set()
        real = self.shop.call("noor")

        def noted(tool, **params):
            tools.add(tool)
            return real(tool, **params)
        memory_review.report(noted, ON)
        memory_review.report(noted, ON, grouped=True)
        self.cli()
        self.assertLessEqual(tools, {"search", "links", "status"})
        self.assertEqual(files(self.shop.path), before)

    def test_drift_review_alone_leaves_this_open(self):
        """The unmet question: the list of drift has no dispute, and mixes in what was replaced."""
        done = subprocess.run(
            [sys.executable, EXAMPLES / "drift-review/review.py", "--root", self.shop.path, "--binary", BINARY,
             "--as", "person:noor", "--json"], capture_output=True, encoding="utf-8", check=True)
        rows = [row for group in json.loads(done.stdout)["groups"].values() for row in group]
        found = {row["decision"]["line_id"] for row in rows}
        self.assertFalse(found & {name[-12:] for name in (HOLD, CHAT, FEE)})
        self.assertLessEqual({EXPORT[-12:], "0761cd9732e3"}, found)   # both were replaced
        self.assertFalse(found & {"032c21a16d5f", "90718e1b3cb0"})   # and what replaced it is not there

    def test_replay(self):
        said = []
        replay.replay(BINARY, self.work / "replay", said.append)
        self.assertEqual("\n".join(said) + "\n", (HERE / "replay.txt").read_text())

    def commit(self, message, files_map):
        """Adds one commit on refs/heads/main in the print shop mirror, indexes it, and returns its sha."""
        chunks = [f"commit refs/heads/main\ncommitter Kit <kit@example.test> 1793800000 +0000\n"
                  f"data {len(message.encode())}\n{message}\nfrom refs/heads/main^0\n"]
        for path, body in files_map.items():
            if body is None:
                chunks.append(f"D {path}\n")
            else:
                raw = body.encode()
                chunks.append(f"M 100644 inline {path}\ndata {len(raw)}\n{body}\n")
        self.shop.git("fast-import", "--quiet", input="".join(chunks).encode())
        sha = subprocess.run(["git", "-C", self.shop.mirror, "rev-parse", "refs/heads/main"],
                             check=True, capture_output=True, encoding="utf-8").stdout.strip()
        self.shop.index()
        return sha

    def append_line(self, vault, note, body):
        """Appends one hand-written observation line to a note, indexes, and returns its line id."""
        with (self.shop.path / "vaults" / vault / note).open("a", encoding="utf-8") as out:
            out.write("- " + body + "\n")
        self.shop.index()
        return hashlib.sha256(body.encode()).hexdigest()[:12]

    def test_print_shop_endorsed_move_copy_second_edit_and_reader_scope(self):
        """Print shop scenario: approved move, unapproved identical copy, second edit, and two readers."""
        orders_v1 = (
            '"""Orders for the print shop."""\n\n\n'
            'def hold_hours(order):\n    return 24\n\n\n'
            'def refund_limit(order):\n    return 80\n\n\n'
            'def reminder_days(invoice):\n    return 14\n\n\n'
            'def pickup_days(order):\n    return 7\n\n\n'
            'def label_size(job):\n    return "A4"\n\n\n'
            'def greeting(name):\n    return "Hello " + name\n'
        )
        setup_rev = self.commit("Add label_size", {"orders.py": orders_v1})
        export_old = f"code://{sample.REPO}/exports.py#columns@{sample.REVISIONS['pinned']}"
        copy_old = f"code://{sample.REPO}/orders.py#label_size@{setup_rev}"
        reminder_old = f"code://{sample.REPO}/orders.py#reminder_days@{sample.REVISIONS['pinned']}"

        export_id = self.append_line(
            "org", "exports.md",
            f"[decision] Export lists order and total {export_old} #stated (by:noor 2026-09-01) "
            "src:[[Planning]] (2026-09-01)")
        copy_id = self.append_line(
            "org", "orders.md",
            f"[decision] Default label size is A4 {copy_old} #stated (by:noor 2026-09-02) "
            "src:[[Planning]] (2026-09-02)")

        # Move reminder_days to billing.py (restricted billing decision) and move/copy label_size
        # verbatim into copies.py without endorsing it.
        orders_v2 = orders_v1.replace(
            'def reminder_days(invoice):\n    return 14\n\n\n', ''
        ).replace(
            'def label_size(job):\n    return "A4"\n\n\n', ''
        )
        moved_rev = self.commit("Move reminder_days and copy label_size", {
            "orders.py": orders_v2,
            "billing.py": '"""Billing schedules."""\n\n\ndef reminder_days(invoice):\n    return 14\n',
            "copies.py": '"""Copied helpers."""\n\n\ndef label_size(job):\n    return "A4"\n',
        })
        export_new = f"code://{sample.REPO}/exports.py#fields@{moved_rev}"
        reminder_new = f"code://{sample.REPO}/billing.py#reminder_days@{moved_rev}"

        def repair_decision_ids(out):
            return {member["decision"]["line_id"]
                    for row in out["repairs"]["items"] for member in row["decisions"]}

        # Before endorsements: all three moved/copied decisions are open (reminder_days only for noor).
        noor_before = report(self.shop, "noor", grouped=True)
        kit_before = report(self.shop, "kit", grouped=True)
        self.assertIn((f"org/exports.md:17 #^{export_id}", ["code_gone"]), replay.queue_of(noor_before))
        self.assertIn((f"org/orders.md:17 #^{copy_id}", ["code_gone"]), replay.queue_of(noor_before))
        self.assertIn(("team/billing/invoices.md:12 #^0859313a2915", ["code_gone"]), replay.queue_of(noor_before))
        self.assertIn((f"org/exports.md:17 #^{export_id}", ["code_gone"]), replay.queue_of(kit_before))
        self.assertIn((f"org/orders.md:17 #^{copy_id}", ["code_gone"]), replay.queue_of(kit_before))
        self.assertNotIn(("team/billing/invoices.md:12 #^0859313a2915", ["code_gone"]), replay.queue_of(kit_before))
        self.assertTrue({export_id, copy_id, "0859313a2915"} <= repair_decision_ids(noor_before))
        self.assertTrue({export_id, copy_id} <= repair_decision_ids(kit_before))
        self.assertNotIn("0859313a2915", repair_decision_ids(kit_before))

        # Approve the export rename in org and the reminder move in team/billing; leave label_size unapproved.
        export_review_id = self.append_line(
            "org", "exports.md",
            f"[endorsed] Columns became fields [[Exports#^{export_id}]] {export_old} {export_new} "
            "#stated (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        reminder_review_id = self.append_line(
            "team/billing", "invoices.md",
            f"[endorsed] Moved into billing.py [[Invoices#^0859313a2915]] {reminder_new} "
            "#stated (by:noor 2026-10-09) src:[[Billing call]] (2026-10-09)")

        before_files = files(self.shop.path)
        noor_after = report(self.shop, "noor", grouped=True)
        kit_after = report(self.shop, "kit", grouped=True)
        self.assertTrue(noor_after["coverage"]["complete"], noor_after["coverage"])
        self.assertTrue(kit_after["coverage"]["complete"], kit_after["coverage"])

        # Approved moves leave the open queue and repair groups; the unapproved identical copy stays open.
        for out in (noor_after, kit_after):
            open_ids = {item["decision"]["line_id"] for item in out["open"]["items"]}
            self.assertNotIn(export_id, open_ids)
            self.assertIn(copy_id, open_ids)
            self.assertNotIn(export_id, repair_decision_ids(out))
            self.assertIn(copy_id, repair_decision_ids(out))
            aside = {item["decision"]["line_id"]: item for item in out["set_aside"]["items"]}
            self.assertIn(export_id, aside)
            found, = aside[export_id]["findings"]
            self.assertEqual(found["kind"], "code_gone")
            self.assertEqual(found["cited"], export_old)
            self.assertEqual(found["moved_to"], export_new)
            self.assertEqual(memory_review.where(found["rechecked_by"]),
                             f"org/exports.md:18 #^{export_review_id}")
            text = text_of(out)
            self.assertIn(f"cited: {export_old}", text)
            self.assertIn(f"moved: {export_new}", text)
            self.assertIn(f"rechecked by org/exports.md:18 #^{export_review_id}", text)
            repair_targets = [row["target"] for row in out["repairs"]["items"]]
            self.assertIn(f"code://{sample.REPO}/orders.py#label_size", repair_targets)

        # Noor sees the reconciled billing move; Kit sees zero trace of team/billing or billing.py.
        noor_open_ids = {item["decision"]["line_id"] for item in noor_after["open"]["items"]}
        self.assertNotIn("0859313a2915", noor_open_ids)
        self.assertNotIn("0859313a2915", repair_decision_ids(noor_after))
        noor_aside = {item["decision"]["line_id"]: item for item in noor_after["set_aside"]["items"]}
        billing_found, = noor_aside["0859313a2915"]["findings"]
        self.assertEqual(billing_found["kind"], "code_gone")
        self.assertEqual(billing_found["cited"], reminder_old)
        self.assertEqual(billing_found["moved_to"], reminder_new)
        self.assertEqual(memory_review.where(billing_found["rechecked_by"]),
                         f"team/billing/invoices.md:15 #^{reminder_review_id}")
        self.assertGreater(noor_after["coverage"]["decisions_with_nothing_to_recheck"],
                           kit_after["coverage"]["decisions_with_nothing_to_recheck"])
        for form in (json.dumps(kit_after), text_of(kit_after)):
            for secret in ("team/billing", "invoices.md", "billing.py", "reminder_days", reminder_review_id):
                self.assertNotIn(secret, form)

        # Both old and replacement anchors are readable via the existing read tool.
        call = self.shop.call("noor")
        self.assertIn("def columns", call("read", anchor=export_old)["text"])
        self.assertIn("def fields", call("read", anchor=export_new)["text"])
        self.assertIn("def reminder_days", call("read", anchor=reminder_old)["text"])
        self.assertIn("def reminder_days", call("read", anchor=reminder_new)["text"])

        # Read-only and rebuild-deterministic.
        self.assertEqual(files(self.shop.path), before_files)
        shutil.rmtree(self.shop.path / "index")
        self.shop.index()
        self.assertEqual(report(self.shop, "noor", grouped=True), noor_after)
        self.assertEqual(report(self.shop, "kit", grouped=True), kit_after)

        # Second edit to the moved symbols reopens both decisions in open and grouped repairs.
        exports_v3 = (
            '"""Exports for the bookkeeper."""\n\n'
            'ENCODING = "utf-8"\n\n\n'
            'def fields():\n    return ["order", "total", "currency", "tax"]\n\n\n'
            'def separator():\n    return ","\n'
        )
        second_rev = self.commit("Edit moved fields and reminder_days", {
            "exports.py": exports_v3,
            "billing.py": '"""Billing schedules."""\n\n\ndef reminder_days(invoice):\n    return 21\n',
        })
        noor_second = report(self.shop, "noor", grouped=True)
        kit_second = report(self.shop, "kit", grouped=True)
        self.assertIn((f"org/exports.md:17 #^{export_id}", ["code_gone"]), replay.queue_of(noor_second))
        self.assertIn((f"org/orders.md:17 #^{copy_id}", ["code_gone"]), replay.queue_of(noor_second))
        self.assertIn(("team/billing/invoices.md:12 #^0859313a2915", ["code_gone"]), replay.queue_of(noor_second))
        self.assertIn((f"org/exports.md:17 #^{export_id}", ["code_gone"]), replay.queue_of(kit_second))
        self.assertIn((f"org/orders.md:17 #^{copy_id}", ["code_gone"]), replay.queue_of(kit_second))
        self.assertTrue({export_id, copy_id, "0859313a2915"} <= repair_decision_ids(noor_second))
        self.assertTrue({export_id, copy_id} <= repair_decision_ids(kit_second))
        self.assertNotIn("0859313a2915", repair_decision_ids(kit_second))
        for form in (json.dumps(kit_second), text_of(kit_second)):
            for secret in ("team/billing", "invoices.md", "billing.py", "reminder_days"):
                self.assertNotIn(secret, form)
        reopened = {item["decision"]["line_id"]: item for item in noor_second["open"]["items"]}[export_id]
        self.assertNotIn("moved_to", reopened["findings"][0])
        self.assertNotIn("rechecked_by", reopened["findings"][0])

        # Re-endorsing the same moved symbol after the second edit reconciles it again.
        export_new_v3 = f"code://{sample.REPO}/exports.py#fields@{second_rev}"
        re_review_id = self.append_line(
            "org", "exports.md",
            f"[endorsed] Checked tax column [[Exports#^{export_id}]] {export_old} {export_new_v3} "
            "#stated (by:kit 2026-10-10) src:[[Planning]] (2026-10-10)")
        kit_rechecked = report(self.shop, "kit")
        self.assertNotIn(export_id, {item["decision"]["line_id"] for item in kit_rechecked["open"]["items"]})
        found, = {item["decision"]["line_id"]: item for item in kit_rechecked["set_aside"]["items"]}[export_id]["findings"]
        self.assertEqual(found["moved_to"], export_new_v3)
        self.assertEqual(memory_review.where(found["rechecked_by"]), f"org/exports.md:19 #^{re_review_id}")

    def test_move_endorsement_ambiguity_provenance_basis_copies_and_boundaries(self):
        """Ambiguous moves, inferred/agent approvals, copied symbols, wrong basis and cross-vault links stay open."""
        base_rev = self.commit("Add symbols and text file for move edge cases", {
            "extra.py": "def alpha():\n    return 1\n\n\ndef beta():\n    return 2\n",
            "doc.txt": "original text\n",
        })
        gone_alpha = f"code://{sample.REPO}/extra.py#alpha@{base_rev}"
        gone_beta = f"code://{sample.REPO}/extra.py#beta@{base_rev}"
        gone_doc = f"code://{sample.REPO}/doc.txt@{base_rev}"
        gone_columns = f"code://{sample.REPO}/exports.py#columns@{sample.REVISIONS['pinned']}"
        changed_refund = f"code://{sample.REPO}/orders.py#refund_limit@{sample.REVISIONS['pinned']}"
        unavail_archive = "code://example.test/copperplate/archive/store.py#keep@" + "5e" * 20

        moved_rev = self.commit("Move symbols and file", {
            "extra.py": "def gamma():\n    return 1\n\n\ndef delta():\n    return 2\n",
            "copies.py": "def refund_limit_copy(order):\n    return 50\n",
            "doc.txt": None,
            "doc_moved.txt": "original text\n",
        })
        new_gamma = f"code://{sample.REPO}/extra.py#gamma@{moved_rev}"
        new_delta = f"code://{sample.REPO}/extra.py#delta@{moved_rev}"
        new_fields = f"code://{sample.REPO}/exports.py#fields@{moved_rev}"
        new_sep = f"code://{sample.REPO}/exports.py#separator@{moved_rev}"
        new_copy = f"code://{sample.REPO}/copies.py#refund_limit_copy@{moved_rev}"
        new_doc = f"code://{sample.REPO}/doc_moved.txt@{moved_rev}"
        whole_file = f"code://{sample.REPO}/exports.py@{moved_rev}"
        whole_commit = f"code://{sample.REPO}@{moved_rev}"
        line_span = f"code://{sample.REPO}/exports.py#L6-L7@{moved_rev}"
        missing_rev = f"code://{sample.REPO}/exports.py#fields@{'ab' * 20}"

        def open_findings(line_id, person="noor"):
            out = report(self.shop, person)
            self.assertTrue(out["coverage"]["complete"], out["coverage"])
            for item in out["open"]["items"]:
                if item["decision"]["line_id"] == line_id:
                    return item["findings"]
            return []

        # 1. Each invalid provenance/status/basis/cross-vault rule gets its own isolated decision so
        # no rule can hide behind ambiguity from another endorsement on the same decision.
        isolated_cases = [
            ("inferred", "org", "exports.md",
             lambda d: f"[endorsed] Inferred [[Exports#^{d}]] {new_gamma} #inferred (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)"),
            ("hunch", "org", "exports.md",
             lambda d: f"[endorsed] Hunch [[Exports#^{d}]] {new_gamma} #hunch (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)"),
            ("agent", "org", "exports.md",
             lambda d: f"[endorsed] Agent [[Exports#^{d}]] {new_gamma} #stated (by:quill 2026-10-09) src:[[Planning]] (2026-10-09)"),
            ("undated", "org", "exports.md",
             lambda d: f"[endorsed] Undated [[Exports#^{d}]] {new_gamma} #stated (by:noor 2026-10-09) src:[[Planning]]"),
            ("future", "org", "exports.md",
             lambda d: f"[endorsed] Future [[Exports#^{d}]] {new_gamma} #stated (by:noor 2026-12-01) src:[[Planning]] (2026-12-01)"),
            ("ended", "org", "exports.md",
             lambda d: f"[endorsed] @effective[2026-10-01,2026-10-05) Ended [[Exports#^{d}]] {new_gamma} #stated (by:noor 2026-10-01) src:[[Planning]] (2026-10-01)"),
            ("unresolved_rev", "org", "exports.md",
             lambda d: f"[endorsed] Unresolved rev [[Exports#^{d}]] {missing_rev} #stated (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)"),
            ("file_basis", "org", "exports.md",
             lambda d: f"[endorsed] Wrong file basis [[Exports#^{d}]] {whole_file} #stated (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)"),
            ("commit_basis", "org", "exports.md",
             lambda d: f"[endorsed] Wrong commit basis [[Exports#^{d}]] {whole_commit} #stated (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)"),
            ("line_basis", "org", "exports.md",
             lambda d: f"[endorsed] Wrong line basis [[Exports#^{d}]] {line_span} #stated (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)"),
            ("no_anchor", "org", "exports.md",
             lambda d: f"[endorsed] No anchor [[Exports#^{d}]] #stated (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)"),
            ("cross_vault", "team/billing", "invoices.md",
             lambda d: f"[endorsed] Cross vault [[Exports#^{d}]] {new_gamma} #stated (by:noor 2026-10-09) src:[[Billing call]] (2026-10-09)"),
        ]
        isolated_ids = {}
        for label, vault, note, make_end in isolated_cases:
            did = self.append_line(
                "org", "exports.md",
                f"[decision] Isolated {label} {gone_alpha} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)")
            self.append_line(vault, note, make_end(did))
            isolated_ids[label] = did
        # Superseded endorsement gets its own isolated decision too.
        d_sup = self.append_line(
            "org", "exports.md",
            f"[decision] Isolated superseded {gone_alpha} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)")
        sup_end = self.append_line(
            "org", "exports.md",
            f"[endorsed] Withdrawn move [[Exports#^{d_sup}]] {new_gamma} #stated (by:noor 2026-10-08) "
            "src:[[Planning]] (2026-10-08)")
        self.append_line(
            "org", "exports.md",
            f"[supersedes] Take back [[Exports#^{sup_end}]] #stated (by:noor 2026-10-09) "
            "src:[[Planning]] (2026-10-09)")
        isolated_ids["superseded"] = d_sup
        for label, did in isolated_ids.items():
            self.assertEqual([f["kind"] for f in open_findings(did)], ["code_gone"], label)
        unavailable, = open_findings(isolated_ids["unresolved_rev"])
        self.assertEqual(unavailable["replacement_unavailable_at"]["note"], "exports.md")
        self.assertIn("replacement unavailable at org/exports.md:", text_of(report(self.shop)))
        self.assertNotIn("replacement_unavailable_at", open_findings(isolated_ids["no_anchor"])[0])

        # 2. Ambiguous moves: each ambiguity pattern on its own isolated decision.
        for label, body_fn in (
            ("two_targets", lambda d: f"[endorsed] Two targets [[Exports#^{d}]] {new_gamma} {new_delta} "
                                      "#stated (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)"),
            ("explicit_two_targets", lambda d: f"[endorsed] Explicit with two targets [[Exports#^{d}]] "
                                               f"{gone_alpha} {new_gamma} {new_delta} #stated "
                                               "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)"),
            ("stale_and_current", lambda d: f"[endorsed] Stale and current [[Exports#^{d}]] "
                                            f"{changed_refund} {new_gamma} #stated "
                                            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)"),
        ):
            did = self.append_line(
                "org", "exports.md",
                f"[decision] Ambiguous {label} {gone_alpha} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)")
            self.append_line("org", "exports.md", body_fn(did))
            self.assertEqual([f["kind"] for f in open_findings(did)], ["code_gone"], label)

        # Decision with one gone pin and one unchanged pin: single-pin form is rejected so it can never
        # silently transfer to the other pin if drift flips in a later commit.
        unchanged_hold = f"code://{sample.REPO}/orders.py#hold_hours@{sample.REVISIONS['pinned']}"
        d_two_pins = self.append_line(
            "org", "exports.md",
            f"[decision] Gone and unchanged {gone_alpha} {unchanged_hold} #stated (by:noor 2026-09-01) "
            "src:[[Planning]] (2026-09-01)")
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Single pin on multi-pin [[Exports#^{d_two_pins}]] {new_gamma} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.assertEqual([f["kind"] for f in open_findings(d_two_pins)], ["code_gone"])

        d_conflict = self.append_line(
            "org", "exports.md",
            f"[decision] Conflicting moves {gone_alpha} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)")
        c1 = self.append_line(
            "org", "exports.md",
            f"[endorsed] Says gamma [[Exports#^{d_conflict}]] {new_gamma} #stated (by:noor 2026-10-08) "
            "src:[[Planning]] (2026-10-08)")
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Says delta [[Exports#^{d_conflict}]] {new_delta} #stated (by:sam 2026-10-09) "
            "src:[[Planning]] (2026-10-09)")
        self.assertEqual([f["kind"] for f in open_findings(d_conflict)], ["code_gone"])
        # Superseding the conflicting endorsement resolves the ambiguity.
        self.append_line(
            "org", "exports.md",
            f"[supersedes] Drop gamma [[Exports#^{c1}]] #stated (by:noor 2026-10-10) src:[[Planning]] (2026-10-10)")
        self.assertEqual(open_findings(d_conflict), [])

        # 3. Multi-pin decision: single replacement pin without old pin is ambiguous; explicit old+new reconciles only that pin.
        d_multi = self.append_line(
            "org", "exports.md",
            f"[decision] Two gone pins {gone_alpha} {gone_beta} #stated (by:noor 2026-09-01) "
            "src:[[Planning]] (2026-09-01)")
        unpaired = self.append_line(
            "org", "exports.md",
            f"[endorsed] Unpaired [[Exports#^{d_multi}]] {new_gamma} #stated (by:noor 2026-10-08) "
            "src:[[Planning]] (2026-10-08)")
        ambiguous = self.append_line(
            "org", "exports.md",
            f"[endorsed] Paired both on one line [[Exports#^{d_multi}]] {gone_alpha} {gone_beta} {new_gamma} {new_delta} "
            "#stated (by:noor 2026-10-08) src:[[Planning]] (2026-10-08)")
        self.assertEqual(len(open_findings(d_multi)), 2)
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Explicit alpha [[Exports#^{d_multi}]] {gone_alpha} {new_gamma} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.assertEqual(len(open_findings(d_multi)), 2)
        self.append_line(
            "org", "exports.md",
            f"[supersedes] Drop ambiguous pairs [[Exports#^{ambiguous}]] #stated (by:noor 2026-10-10) "
            "src:[[Planning]] (2026-10-10)")
        self.assertEqual([f["cited"] for f in open_findings(d_multi)], [gone_beta])
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Explicit beta [[Exports#^{d_multi}]] {gone_beta} {new_delta} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        # The unpaired gamma review could still conflict with beta, but the explicit alpha pair cannot.
        self.assertEqual([f["cited"] for f in open_findings(d_multi)], [gone_beta])
        self.append_line(
            "org", "exports.md",
            f"[supersedes] Drop unpaired [[Exports#^{unpaired}]] #stated (by:noor 2026-10-10) "
            "src:[[Planning]] (2026-10-10)")
        self.assertEqual(open_findings(d_multi), [])

        # 4. Gone + unavailable pin on one decision: unpaired endorsement stays open; explicit pair reconciles gone only.
        d_unavail = self.append_line(
            "org", "exports.md",
            f"[decision] Gone and unavailable {gone_alpha} {unavail_archive} #stated (by:noor 2026-09-01) "
            "src:[[Planning]] (2026-09-01)")
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Unpaired with unavailable [[Exports#^{d_unavail}]] {new_gamma} #stated "
            "(by:noor 2026-10-08) src:[[Planning]] (2026-10-08)")
        self.assertEqual([f["kind"] for f in open_findings(d_unavail)], ["code_unavailable", "code_gone"])
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Explicit with unavailable [[Exports#^{d_unavail}]] {gone_alpha} {new_gamma} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.assertEqual([f["kind"] for f in open_findings(d_unavail)], ["code_unavailable"])

        # 5. Copied symbol while original still exists (changed, not gone) stays open; same-place recheck does not clear gone.
        d_copy_changed = self.append_line(
            "org", "orders.md",
            f"[decision] Refund still exists {changed_refund} #stated (by:noor 2026-09-01) "
            "src:[[Planning]] (2026-09-01)")
        self.append_line(
            "org", "orders.md",
            f"[endorsed] Points at copy [[Orders#^{d_copy_changed}]] {changed_refund} {new_copy} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.assertEqual([f["kind"] for f in open_findings(d_copy_changed)], ["code_changed"])

        d_mixed = self.append_line(
            "org", "orders.md",
            f"[decision] Mixed {gone_columns} {changed_refund} #stated (by:noor 2026-09-01) "
            "src:[[Planning]] (2026-09-01)")
        self.append_line(
            "org", "orders.md",
            f"[endorsed] Same place only [[Orders#^{d_mixed}]] "
            f"code://{sample.REPO}/orders.py#refund_limit@{moved_rev} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.assertEqual([f["cited"] for f in open_findings(d_mixed)], [gone_columns])

        # 6. Whole-file move, line-span move, symbol-shaped blob fallback, direction-reversal guard,
        # and inactive (superseded) statement guard.
        d_blob = self.append_line(
            "org", "exports.md",
            f"[decision] Doc file {gone_doc} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)")
        commit_review = self.append_line(
            "org", "exports.md",
            f"[endorsed] Commit only [[Exports#^{d_blob}]] {whole_commit} #stated "
            "(by:noor 2026-10-08) src:[[Planning]] (2026-10-08)")
        self.assertEqual([f["kind"] for f in open_findings(d_blob)], ["code_gone"])
        # Symbol-shaped anchor in an unparsed file (falls back to basis=blob) is rejected for both
        # a symbol move and a blob file move.
        unparsed_sym = f"code://{sample.REPO}/doc_moved.txt#alpha@{moved_rev}"
        d_sym_fallback = self.append_line(
            "org", "exports.md",
            f"[decision] Fallback sym {gone_alpha} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)")
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Unparsed sym fallback [[Exports#^{d_sym_fallback}]] {unparsed_sym} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.assertEqual([f["kind"] for f in open_findings(d_sym_fallback)], ["code_gone"])
        fallback_review = self.append_line(
            "org", "exports.md",
            f"[endorsed] Unparsed sym on blob [[Exports#^{d_blob}]] {unparsed_sym} #stated "
            "(by:noor 2026-10-08) src:[[Planning]] (2026-10-08)")
        self.assertEqual([f["kind"] for f in open_findings(d_blob)], ["code_gone"])
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Moved file [[Exports#^{d_blob}]] {new_doc} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.assertEqual([f["kind"] for f in open_findings(d_blob)], ["code_gone"])
        self.append_line(
            "org", "exports.md",
            f"[supersedes] Drop other reviews [[Exports#^{commit_review}]] [[Exports#^{fallback_review}]] "
            "#stated (by:noor 2026-10-10) src:[[Planning]] (2026-10-10)")
        self.assertEqual(open_findings(d_blob), [])

        # Positive line-span move (basis=lines) reconciles and reopens on subsequent line edit.
        lines_rev1 = self.commit("Add line-span source", {
            "span_old.txt": "header\nrule one\nrule two\nfooter\n",
        })
        gone_span = f"code://{sample.REPO}/span_old.txt#L2-L3@{lines_rev1}"
        d_lines = self.append_line(
            "org", "exports.md",
            f"[decision] Span rule {gone_span} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)")
        lines_rev2 = self.commit("Move line-span file", {
            "span_old.txt": None,
            "span_new.txt": "top\nextra\nrule one\nrule two\nfooter\n",
        })
        new_span = f"code://{sample.REPO}/span_new.txt#L3-L4@{lines_rev2}"
        self.assertEqual([f["kind"] for f in open_findings(d_lines)], ["code_gone"])
        span_end = self.append_line(
            "org", "exports.md",
            f"[endorsed] Moved span [[Exports#^{d_lines}]] {new_span} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.assertEqual(open_findings(d_lines), [])
        aside_lines = {item["decision"]["line_id"]: item for item in report(self.shop)["set_aside"]["items"]}
        span_found, = aside_lines[d_lines]["findings"]
        self.assertEqual((span_found["basis"], span_found["moved_to"], span_found["rechecked_by"]["line_id"]),
                         ("lines", new_span, span_end))
        self.commit("Edit moved line span", {
            "span_new.txt": "top\nextra\nrule one changed\nrule two\nfooter\n",
        })
        self.assertEqual([f["kind"] for f in open_findings(d_lines)], ["code_gone"])

        # Explicit pair cannot point to another pin already on the same decision (prevents reversal when
        # drift flips later).
        flip_rev1 = self.commit("Add pair flip symbols", {
            "flip.py": "def left():\n    return 1\n\n\ndef right():\n    return 2\n",
        })
        pin_left = f"code://{sample.REPO}/flip.py#left@{flip_rev1}"
        pin_right = f"code://{sample.REPO}/flip.py#right@{flip_rev1}"
        d_flip = self.append_line(
            "org", "exports.md",
            f"[decision] Pair flip {pin_left} {pin_right} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)")
        self.commit("Remove left while right stays", {"flip.py": "def right():\n    return 2\n"})
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Merged left into right [[Exports#^{d_flip}]] {pin_left} {pin_right} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.assertEqual([f["cited"] for f in open_findings(d_flip)], [pin_left])
        self.commit("Restore left and remove right", {"flip.py": "def left():\n    return 1\n"})
        self.assertEqual([f["cited"] for f in open_findings(d_flip)], [pin_right])

        # Historical (superseded) statement does not receive move reconciliation metadata.
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Historical export [[Exports#^54b1e00c327e]] {gone_columns} {new_fields} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        out_hist = report(self.shop)
        hist_item = [item for item in out_hist["set_aside"]["items"]
                     if item["decision"]["line_id"] == "54b1e00c327e"][0]
        sup_findings = [f for f in hist_item["findings"]
                        if any(loc["line_id"] == "54b1e00c327e" for loc in f["lines"])]
        self.assertEqual(len(sup_findings), 1)
        self.assertNotIn("moved_to", sup_findings[0])
        self.assertNotIn("rechecked_by", sup_findings[0])

        # 7. Unpaired endorsement pointing to two decisions with different gone pins, or to a fact, stays open;
        # endorsing both competing statements of exports.md clears code_gone while keeping competing open.
        d_one = self.append_line(
            "org", "exports.md",
            f"[decision] First {gone_alpha} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)")
        d_two = self.append_line(
            "org", "exports.md",
            f"[decision] Second {gone_beta} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)")
        fact_id = self.append_line(
            "org", "exports.md",
            "[fact] Unrelated fact #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)")
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Mixed targets [[Exports#^{d_one}]] [[Exports#^{d_two}]] {new_gamma} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.append_line(
            "org", "exports.md",
            f"[endorsed] With fact [[Exports#^{d_one}]] [[Exports#^{fact_id}]] {new_gamma} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.assertEqual([f["kind"] for f in open_findings(d_one)], ["code_gone"])
        self.assertEqual([f["kind"] for f in open_findings(d_two)], ["code_gone"])

        self.shop.append("noor", "exports.md", category="endorsed", date="2026-10-09",
                         text=f"Columns became fields [[Exports#^032c21a16d5f]] [[Exports#^90718e1b3cb0]] "
                              f"{gone_columns} {new_fields}")
        self.assertEqual([f["kind"] for f in open_findings("54b1e00c327e")], ["competing"])
        # Confirming an unavailable pin cannot be reconciled as a move or by same-place endorsement.
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Try archive [[Exports#^cd83536970d8]] {unavail_archive} {new_sep} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.assertEqual([f["kind"] for f in open_findings("cd83536970d8")], ["code_unavailable"])
        d_unres_same = self.append_line(
            "org", "exports.md",
            f"[decision] Missing rev same place {missing_rev} #stated (by:noor 2026-09-01) "
            "src:[[Planning]] (2026-09-01)")
        self.append_line(
            "org", "exports.md",
            f"[endorsed] Same place at head [[Exports#^{d_unres_same}]] {new_fields} #stated "
            "(by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        self.assertEqual([f["kind"] for f in open_findings(d_unres_same)], ["code_unavailable"])

    def test_readme_move_uses_the_decisions_vault(self):
        example = (HERE / "README.md").read_text(encoding="utf-8").split("```json\n", 1)[1].split("\n```", 1)[0]
        params = json.loads(example)
        self.assertEqual((params["vault"], params["note"]), ("org", "exports.md"))
        written = self.shop.call("noor")("note_append", **params)
        self.shop.index()
        out = report(self.shop)
        self.assertIn((EXPORT, ["competing"]), replay.queue_of(out))
        moved, = [finding for item in out["set_aside"]["items"] for finding in item["findings"]
                  if "moved_to" in finding]
        self.assertEqual(moved["rechecked_by"]["line_id"], written["written"][0]["line_id"])
        self.assertEqual({loc["line_id"] for loc in moved["lines"]}, {"032c21a16d5f", "90718e1b3cb0"})

    def test_ambiguous_reviews_still_count_alongside_a_valid_move(self):
        old = f"code://{sample.REPO}/exports.py#columns@{sample.REVISIONS['pinned']}"

        def pin(fragment):
            return f"code://{sample.REPO}/exports.py{fragment}@{sample.REVISIONS['busy']}"

        for label, other in (("two symbols", pin("#fields") + " " + pin("#separator")),
                             ("file", pin("")), ("lines", pin("#L6-L7"))):
            with self.subTest(other=label):
                decision = self.shop.append("noor", "exports.md", category="decision", date="2026-09-01",
                                            text=f"Export layout {old} case {label}")
                pointer = f"[[Exports#^{decision}]]"
                self.shop.append("noor", "exports.md", category="endorsed", date="2026-10-09",
                                 text=f"Use fields {pointer} {pin('#fields')}")
                self.assertNotIn(decision, {i["decision"]["line_id"] for i in report(self.shop)["open"]["items"]})
                self.shop.append("sam", "exports.md", category="endorsed", date="2026-10-10",
                                 text=f"Also review {pointer} {other}")
                out = report(self.shop, grouped=True)
                self.assertTrue(out["coverage"]["complete"])
                self.assertIn(decision, {i["decision"]["line_id"] for i in out["open"]["items"]})
                self.assertIn(decision, {m["decision"]["line_id"]
                                         for row in out["repairs"]["items"] for m in row["decisions"]})

    def test_one_pair_cannot_reverse_between_two_decisions(self):
        left = "def left():\n    return 1\n"
        right = "def right():\n    return 2\n"
        revision = self.commit("Both sides", {"pair.py": left + "\n\n" + right})
        pins = [f"code://{sample.REPO}/pair.py#{name}@{revision}" for name in ("left", "right")]
        ids = [self.append_line("org", "exports.md", f"[decision] Keep {pin} #stated "
                                "(by:noor 2026-09-01) src:[[Planning]] (2026-09-01)") for pin in pins]
        self.append_line("org", "exports.md",
                         f"[endorsed] Pair [[Exports#^{ids[0]}]] [[Exports#^{ids[1]}]] {pins[0]} {pins[1]} "
                         "#stated (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        for remaining, missing in ((right, 0), (left, 1)):
            with self.subTest(missing=pins[missing]):
                self.commit("Keep one side", {"pair.py": remaining})
                out = report(self.shop)
                self.assertTrue(out["coverage"]["complete"])
                self.assertIn(ids[missing], {i["decision"]["line_id"] for i in out["open"]["items"]})


class RulesTest(unittest.TestCase):
    """Small vaults written line by line, each read by the real server."""

    def setUp(self):
        self.work = git_free(self)
        self.shop = sample.Shop(BINARY, self.work / "root")
        shutil.rmtree(self.shop.path / "vaults")
        config = self.shop.path / "exograph.toml"      # no repository, so a server has nothing to fetch
        config.write_text("".join(config.read_text().partition("[[repo]]")[::2]).replace(
            'id = "example.test/copperplate/shop"\nurl = "https://example.test/copperplate/shop"\nrefs = ["HEAD"]\n', ""))
        self.ids, self.notes = {}, {}

    def line(self, name, category, text="", start="2026-09-01", by="noor", prov="stated", to=(), note="plan",
             evidence="(unsourced - owner fiat, call)", ends="", written="2026-09-01"):
        """`to` names earlier lines. An unknown name gives a pointer to no line."""
        points = " ".join(f"[[{at}#^{found}]]" for at, found in
                          (self.ids.get(other, ("plan", "0" * 12)) for other in to))
        body = " ".join(part for part in (
            f"[{category}]", ends, f"{name} {text}".strip(), points, f"#{prov}",
            f"(by:{by} {written})" if written else f"(by:{by})", evidence, f"({start})" if start else "") if part)
        self.ids[name] = note, hashlib.sha256(body.encode()).hexdigest()[:12]
        self.notes.setdefault(note, []).append("- " + body)

    def write(self):
        org = self.shop.path / "vaults/org"
        org.mkdir(parents=True, exist_ok=True)
        for note, lines in self.notes.items():
            (org / f"{note}.md").write_text(
                f"---\ntitle: {note}\ntype: project\nauthor: noor\n---\n" + "\n".join(lines) + "\n")
        self.shop.index()

    def names(self, claims):
        known = {found: name for name, (_, found) in self.ids.items()}
        return [known[claim["line_id"]] for claim in claims]

    def counts(self):
        """Decisions with nothing to recheck, and with nothing in effect."""
        read = self.out["coverage"]
        return read["decisions_with_nothing_to_recheck"], read["decisions_with_nothing_in_effect"]

    def queue(self, on=ON):
        out = report(self.shop, "kit", on)
        self.assertTrue(out["coverage"]["complete"], out["coverage"])
        self.out = out
        return [(self.names(item["statements"]), item["kinds"]) for item in out["open"]["items"]]

    def test_states(self):
        self.line("A", "decision")
        self.line("B", "supersedes", start="2026-12-01", to="A")
        self.write()
        self.assertEqual(self.queue(), [])                    # a change that is still to come
        self.assertEqual(self.counts(), (1, 0))
        self.assertEqual(self.queue("2026-12-01"), [])        # and one that has come
        self.assertEqual(self.counts(), (1, 0))
        self.assertEqual(self.queue("2026-08-01"), [])        # before all of it
        self.assertEqual(self.counts(), (0, 1))
        self.line("C", "contradiction", start="2026-10-01", to="A")
        self.write()
        self.assertEqual(self.queue("2026-09-30"), [])
        self.assertEqual(self.queue("2026-10-01"), [(["A", "C"], ["competing"])])
        # Replacing only the line objected to leaves the objection.
        self.assertEqual(self.queue("2026-12-01"), [(["B", "C"], ["competing"])])
        self.line("D", "supersedes", start="2026-12-05", to="BC")
        self.write()
        self.assertEqual(self.queue("2026-12-05"), [])

    def test_an_objection_to_a_change_that_is_still_to_come(self):
        self.line("A", "decision")
        self.line("B", "supersedes", start="2026-12-01", to="A")
        self.line("C", "contradiction", start="2026-10-01", to="B")
        self.write()
        self.assertEqual(self.queue(), [(["A", "C"], ["competing"])])
        self.assertEqual(self.out["open"]["items"][0]["earlier"][0]["state"], "upcoming")

    def test_a_withdrawn_change_never_counted(self):
        self.line("A", "decision")
        self.line("B", "supersedes", start="2027-01-01", to="A")
        self.line("C", "supersedes", "stay with A", start="2026-10-01", to="AB")
        self.write()
        self.assertEqual(self.queue(), [])
        self.line("D", "decision", note="other")
        self.line("E", "supersedes", start="2027-01-01", to="D", note="other")
        self.line("F", "supersedes", "not in January", start="2026-10-01", to="E", note="other")
        self.write()
        self.assertEqual(self.queue(), [(["D", "F"], ["competing"])])
        self.assertEqual(self.out["open"]["items"][0]["earlier"][0]["state"], "withdrawn")
        self.assertEqual(self.queue("2027-02-01"), [(["D", "F"], ["competing"])])   # also after that day
        by, = self.out["open"]["items"][0]["statements"][0]["replaced_by"]
        self.assertEqual((by["withdrawn"], by["in_effect"]), (True, False))
        self.assertIn("never replaced, as this was withdrawn", text_of(self.out))

    def test_only_a_statement_or_a_person_confirms_a_replacement(self):
        self.line("A", "decision")
        self.line("B", "supersedes", start="2026-10-01", by="quill", prov="inferred", to="A")
        self.write()
        self.assertEqual(self.queue(), [(["A", "B"], ["competing"])])
        tie, = self.out["open"]["items"][0]["findings"][0]["because"]
        self.assertIn("unconfirmed", tie)
        self.line("Dismissed", "endorsed", start="2026-10-02", to="B")
        self.write()
        self.assertEqual(self.queue(), [(["A", "B"], ["competing"])])
        self.line("agent", "endorsed", start="2026-10-02", by="quill", to="B")
        self.line("guess", "endorsed", start="2026-10-02", prov="inferred", to="B")
        self.line("undated", "endorsed", start="", to="B")
        self.line("later", "endorsed", start="2026-12-01", to="B")
        self.line("over", "endorsed", start="", ends="@effective[2026-10-02,2026-10-03)", to="B")
        self.line("taken back", "endorsed", start="2026-10-02", to="B")
        self.line("G", "supersedes", start="2026-10-03", to=["taken back"])
        self.line("taken back early", "endorsed", start="", ends="@effective[2026-10-02,2027-01-01)", to="B")
        self.line("I", "supersedes", start="2026-10-03", to=["taken back early"])
        self.write()
        self.assertEqual(self.queue(), [(["A", "B"], ["competing"])])
        self.line("H", "endorsed", start="2026-10-05", to="B")
        self.write()
        self.assertEqual(self.queue(), [])

    def test_a_line_that_replaces_the_unconfirmed_one_settles_it(self):
        self.line("A", "decision")
        self.line("B", "supersedes", start="2026-10-01", by="quill", prov="inferred", to="A")
        self.line("C", "supersedes", start="2026-10-02", to="B")
        self.write()
        self.assertEqual(self.queue(), [])

    def test_own_end(self):
        self.line("A", "decision", start="", ends="@effective[2026-09-01,2026-10-01)", evidence="")
        self.line("B", "decision", start="", ends="@effective[2026-09-01,2026-12-01)", evidence="")
        # It ends on the day that an unconfirmed line replaces it, by its own word.
        self.line("C", "decision", start="", ends="@effective[2026-09-01,2026-10-01)")
        self.line("D", "supersedes", start="2026-10-01", by="quill", prov="inferred", to="C")
        self.line("E", "decision", start="", ends="@effective[2026-09-01,2026-08-01)", evidence="")
        self.line("F", "contradiction", start="", ends="@effective[2026-09-01,2026-10-01)", to="G")
        self.line("H", "decision", start="", ends="@effective[2026-12-01,2026-11-20)", evidence="")
        self.write()
        self.assertEqual(self.queue(), [(["B"], ["no_evidence"])])
        aside = {self.names(item["statements"])[0]: item["statements"][0]["state"]
                 for item in self.out["set_aside"]["items"]}
        self.assertEqual(self.counts(), (1, 3))
        self.assertIn("1 decisions had nothing to recheck, and 3 have no statement in effect", text_of(self.out))
        self.assertEqual(aside, {"A": "ended", "E": "ended", "F": "ended", "H": "ended"})

    def test_an_objection_that_is_over(self):
        self.line("A", "decision")
        self.line("B", "contradiction", start="", ends="@effective[2026-09-02,2026-10-01)", to="A")
        self.write()
        self.assertEqual(self.queue("2026-09-05"), [(["A", "B"], ["competing"])])
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.counts(), (1, 0))
        # What replaces the objection speaks for it from then on, as in current-answer.
        self.line("C", "supersedes", start="2026-10-05", to="B")
        self.write()
        self.assertEqual(self.queue("2026-10-02"), [])
        self.assertEqual(self.queue(), [(["A", "C"], ["competing"])])
        self.assertEqual(self.current_answer(["A"], "plan.md"), {"A": "disputed"})

    def test_two_decisions_are_not_tied_by_a_line_that_is_not_in_force(self):
        self.line("A", "decision")
        self.line("B", "decision")
        self.line("over", "contradiction", start="", ends="@effective[2026-09-02,2026-10-01)", to="AB")
        self.line("later", "supersedes", start="2026-12-01", to="AB")
        self.write()
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.queue("2026-09-05"), [(["A", "B", "over"], ["competing"])])

    def test_a_replacement_without_its_own_date_starts_when_it_was_written(self):
        self.line("A", "decision")
        self.line("B", "supersedes", start="", written="2026-10-01", to="A")
        self.write()
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.queue("2026-09-30"), [])
        found = self.shop.call("kit")("search", query="A", scope=["notes"], kind=["decision"], verbosity="detailed")
        self.assertEqual(found["hits"][0]["line"]["valid"], {"from": "2026-09-01", "to": "2026-10-01"})

    def test_a_person_can_vouch_for_a_line_without_evidence(self):
        self.line("A", "decision", evidence="")
        self.write()
        self.assertEqual(self.queue(), [(["A"], ["no_evidence"])])
        self.line("B", "endorsed", start="2026-10-01", to="A")
        self.write()
        self.assertEqual(self.queue(), [])
        found, = self.out["set_aside"]["items"][0]["findings"]
        self.assertEqual(self.names([found["rechecked_by"]]), ["B"])

    def test_undated_lines_are_shown_as_open(self):
        self.line("A", "decision", start="", written="")
        self.line("B", "supersedes", start="", written="", to="A")
        self.write()
        self.assertEqual(self.queue(), [(["A", "B"], ["competing"])])
        self.assertIn("it has no date", text_of(self.out))

    def test_a_pointer_to_no_line(self):
        self.line("A", "supersedes", to=["nothing"])
        self.line("B", "contradiction", to=["nothing"])
        self.write()
        self.assertEqual(self.queue(), [(["A"], ["pointer_missing"]), (["B"], ["pointer_missing"])])
        repair, = report(self.shop, grouped=True)["repairs"]["items"]
        self.assertEqual((repair["cause"], repair["affected"]), ("pointer_missing", 2))

    def test_a_pointer_to_no_line_stays_open_until_a_replacement_names_the_decision(self):
        self.line("A", "decision")
        self.line("B", "supersedes", start="2026-09-02", to=["what A was before a typo was mended"])
        self.line("C", "supersedes", start="2026-09-03", to="B")
        self.write()
        self.assertEqual(self.queue(), [(["C"], ["pointer_missing"])])
        self.line("D", "supersedes", start="2026-09-04", to="CA")
        self.write()
        self.assertEqual(self.queue(), [])
        # A decision that only the replaced line named does not answer for the missing one.
        self.line("E", "decision", note="other")
        self.line("F", "supersedes", start="2026-09-02", to=["E", "another line that was mended"], note="other")
        self.line("G", "supersedes", start="2026-09-03", to="F", note="other")
        self.write()
        self.assertEqual(self.queue(), [(["G"], ["pointer_missing"])])
        # Nor does a change that nobody confirmed, or that is still to come.
        self.line("H", "decision", note="third")
        self.line("I", "supersedes", start="2026-09-02", to=["a third line that was mended"], note="third")
        self.line("J", "supersedes", start="2026-09-03", to="I", note="third")
        self.line("K", "supersedes", start="2026-10-01", by="quill", prov="inferred", to="JH", note="third")
        self.line("L", "supersedes", start="2026-12-01", to="JH", note="third")
        self.write()
        self.assertEqual(self.queue()[0][1], ["competing", "pointer_missing"])
        # Once L holds the pointer is settled, and K is left, which L does not name.
        self.assertEqual(self.queue("2026-12-01"), [(["K", "L"], ["competing"]), (["G"], ["pointer_missing"])])

    def test_a_repair_that_names_a_later_line_of_the_decision(self):
        self.line("A", "decision")
        self.line("X", "supersedes", start="2026-09-02", to="A")
        self.line("B", "supersedes", start="2026-09-03", to=["what X was before a typo was mended"])
        self.write()
        self.assertEqual(self.queue(), [(["B"], ["pointer_missing"])])
        self.line("G", "supersedes", start="2026-09-04", to="BX")
        self.write()
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.counts(), (1, 0))

    def test_lines_about_something_else(self):
        self.line("A", "fact", evidence="")
        self.line("B", "supersedes", to="A", evidence="")
        self.line("C", "contradiction", to="A", evidence="")
        self.write()
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.out["coverage"]["lines_that_name_no_decision"], 2)

    def test_repeated_references(self):
        self.line("A", "decision", evidence="src:[[Lost]] @m1 src:[[Lost]] @m2")
        self.notes["plan"] *= 2                    # and the whole line is there twice
        self.write()
        self.assertEqual(self.queue(), [(["A"], ["source_missing"])])
        item, = self.out["open"]["items"]
        found, = item["findings"]
        self.assertEqual((found["cited"], len(found["lines"]), found["lines"][0]["also_at"]), ("Lost", 1, [7]))

    def test_a_line_written_many_times(self):
        self.line("A", "decision", evidence="")
        self.notes["plan"] *= 14
        self.write()
        self.queue()
        self.assertIn(" and 3 more #^", text_of(self.out))

    def test_the_same_line_in_two_notes(self):
        """Only the note that the objection names is in dispute."""
        self.line("A", "decision", note="other")
        self.line("A", "decision")
        self.line("B", "contradiction", to="A")
        self.write()
        self.assertEqual(self.queue(), [(["A", "B"], ["competing"])])
        self.assertEqual({s["note"] for s in self.out["open"]["items"][0]["statements"]}, {"plan.md"})
        self.line("C", "supersedes", start="2026-10-01", by="quill", prov="inferred", note="other")
        self.line("C", "supersedes", start="2026-10-01", by="quill", prov="inferred")
        self.line("D", "endorsed", start="2026-10-02", to="C")
        self.write()
        self.queue()
        same = [claim for claim in memory_review.load(
            self.shop.call("kit"), memory_review.Coverage(), ON, None, 100)[0].values() if claim.category == "supersedes"]
        self.assertEqual([(claim.note, claim.confirmed) for claim in sorted(same, key=lambda c: c.order)],
                         [("other.md", False), ("plan.md", True)])
        real = self.shop.call("kit")

        def no_links(tool, **params):
            if tool == "links":
                raise memory_review.Failed("links", {"code": "internal", "message": "no"})
            return real(tool, **params)
        out = memory_review.report(no_links, ON)
        self.assertFalse(out["coverage"]["complete"])
        self.assertEqual(len(out["open"]["items"][0]["statements"]), 3)

    def test_one_decision_can_need_many_repairs_and_many_pins_can_need_one(self):
        pins = " ".join(f"code://example.test/org/old/{i}.py@abcdef0" for i in range(12))
        self.line("A", "decision", pins, evidence="src:[[Missing]]")
        self.line("B", "decision", "code://example.test/org/old@aaaaaaa")
        self.line("C", "decision", "code://example.test/org/oldish@aaaaaaa")
        self.line("D", "decision", pins, start="2027-01-01")
        self.write()
        out = report(self.shop, grouped=True)
        queue = out["repairs"]
        self.assertEqual((queue["total"], queue["affected"], queue["findings"]), (3, 3, 15))
        old, source, other = queue["items"]
        self.assertEqual((old["target"], old["affected"], old["findings"]), ("example.test/org/old", 2, 13))
        self.assertEqual(old["decisions"][0]["findings_omitted"], 2)
        self.assertEqual(out["open"]["items"][0]["findings_omitted"], 3)
        self.assertEqual((source["target"], other["target"]), ("Missing", "example.test/org/oldish"))

    def test_long_targets_are_grouped_before_shortening(self):
        prefix = "x" * memory_review.CITED
        for name in ("A", "B"):
            self.line(name, "decision", evidence=f"src:[[{prefix}{name}]]")
        self.write()
        first, second = report(self.shop, grouped=True)["repairs"]["items"]
        for row in (first, second):
            self.assertTrue(row["target_cut"])
            self.assertEqual(row["affected"], 1)
            self.assertTrue(row["decisions"][0]["findings"][0]["cited_cut"])

    def test_long_lists_and_lines_are_bounded_and_counted(self):
        self.line("A", "decision", "long " * 200)
        for at in range(12):
            self.line(f"B{at}", "contradiction", to="A")
        self.write()
        self.queue()
        item, = self.out["open"]["items"]
        self.assertEqual((len(item["statements"]), item["statements_omitted"]), (10, 3))
        self.assertEqual(item["findings"][0]["lines_omitted"], 3)
        self.assertEqual(item["findings"][0]["because_omitted"], 2)
        # Of many pointers, those of the statements in effect come first.
        self.line("R", "decision", note="replaced")
        for at in range(12):
            self.line(f"R{at}", "supersedes", start=f"2026-09-{at + 2:02}", to=[f"R{at - 1}" if at else "R"],
                      note="replaced")
        self.line("S", "contradiction", start="2026-10-01", to=["R11"], note="replaced")
        self.write()
        self.queue()
        ties = self.out["open"]["items"][1]["findings"][0]["because"]
        self.assertEqual(self.names([tie["line"] for tie in ties[:2]]), ["R11", "S"])
        self.assertEqual((len(item["statements"][0]["text"]), item["statements"][0]["text_cut"]), (400, True))
        self.assertIn("3 more statements not shown", text_of(self.out))
        self.assertNotIn("more lines not shown", text_of(self.out))
        self.line("C", "decision", evidence=f"src:[[{'x' * 5000}]]", note="other")
        self.write()
        self.queue()
        found, = self.out["open"]["items"][2]["findings"]
        self.assertEqual((len(found["cited"]), found["cited_cut"]), (2000, True))

    def test_terminal_controls_are_escaped(self):
        self.line("A", "decision", "\x1b[2J\u202e \\x1b", evidence="")
        self.write()
        self.queue()
        text = text_of(self.out)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\u202e", text)
        self.assertIn(r"\x1b[2J\u202e \\x1b", text)

    def current_answer(self, topics, note=None):
        """The state that examples/current-answer gives each topic, or the reason for `unknown`."""
        sys.path.insert(0, str(EXAMPLES / "current-answer"))
        self.addCleanup(sys.path.remove, str(EXAMPLES / "current-answer"))
        from current_answer import current_answer
        from tool_client import Session
        out = {}
        with Session(str(BINARY), str(self.shop.path), ["--as", "person:kit"]) as session:
            for topic in topics:
                answer = current_answer(session, topic, ON, project=note or f"{topic}.md", waits=(), settle=0)
                out[topic] = answer["reason"] if answer["state"] == "unknown" else answer["state"]
        return out

    def compare_with_current_answer(self, seed, inferred):
        """Small random histories, one to a note: which are in dispute here, and which there."""
        dice, topics = random.Random(seed), ["topic" + a + b for a in "abcd" for b in "abcdefghij"]
        for topic in topics:
            names = [topic + "0"]
            self.line(names[0], "decision", topic, note=topic)
            for at in range(1, dice.randint(2, 5)):
                names.append(topic + str(at))
                guess = dice.random() < inferred
                self.line(names[-1], dice.choice(["supersedes", "supersedes", "contradiction"]), topic,
                          start=dice.choice(["2026-08-10", "2026-09-10", "2026-10-01", "2026-12-01"]),
                          by="quill" if guess else "noor", prov="inferred" if guess else "stated",
                          to=dice.sample(names[:-1], dice.randint(1, min(2, at))), note=topic)
        self.write()
        self.queue()
        self.assertEqual(self.out["open"]["total"] + sum(self.counts()), len(topics))   # each once
        here = {item["decision"]["note"][:-3] for item in self.out["open"]["items"]}
        there = {topic for topic, state in self.current_answer(topics).items()
                 if state in ("disputed", "unconfirmed_replacement")}
        self.assertTrue(5 < len(there) < 35, len(there))
        return here, there

    def test_agrees_with_current_answer(self):
        here, there = self.compare_with_current_answer(654, 0)
        self.assertEqual(here, there)

    def test_misses_no_dispute_that_current_answer_finds_among_inferences(self):
        here, there = self.compare_with_current_answer(4, 0.4)
        self.assertLessEqual(there, here)


class PartialTest(unittest.TestCase):
    """Answers that a healthy small root does not give."""

    def setUp(self):
        self.shop = sample.Shop(BINARY, git_free(self) / "root")
        self.real = self.shop.call("noor")

    def changed(self, change, **options):
        def call(tool, **params):
            answer = copy.deepcopy(self.real(tool, **params))
            return change(tool, params, answer) or answer
        return memory_review.report(call, ON, limit=50, **options)

    def test_incomplete_status_is_not_evidence_of_an_absent_repository(self):
        def failed(answer):
            raise memory_review.Failed("status", {"code": "internal", "message": "disk"})

        for change in (failed, lambda a: a.update(cut=True), lambda a: a.update(repos=[]),
                       lambda a: a["server"].update(config_error="line 3")):
            def incomplete(tool, params, answer):
                if tool == "status" and params.get("verbosity") == "detailed":
                    change(answer)

            out = self.changed(incomplete, grouped=True)
            self.assertPartial(out, "repository details")
            rows = out["repairs"]["items"]
            self.assertEqual(rows[-1]["cause"], "unknown")
            self.assertNotIn("repo_unavailable", [row["cause"] for row in rows])

    def test_an_indexed_repository_with_a_headless_pin_has_an_unknown_failure(self):
        archive = "example.test/copperplate/archive"

        def configured(tool, params, answer):
            if tool == "status" and params.get("verbosity") == "detailed":
                answer["repos"].append({"repo": archive, "ref": "HEAD", **index})
                answer["totals"]["repos"] += 1

        for index, cause in (({}, "repo_unavailable"), ({"indexed": "a" * 40}, "unknown")):
            rows = self.changed(configured, grouped=True)["repairs"]["items"]
            self.assertEqual([r["cause"] for r in rows if archive in r["target"]], [cause])

    def test_a_cut_pin_cannot_identify_a_place_or_a_revision(self):
        def shortened(tool, params, answer):
            if tool == "search":
                for hit in answer["hits"]:
                    for pin in hit["line"]["anchors"]:
                        if pin["drift"] in ("unresolved", "changed"):
                            pin.update(anchor="code://example.test/copperplate/", cut=True)

        out = self.changed(shortened, grouped=True)
        self.assertPartial(out, "too long")
        unknown = [row for row in out["repairs"]["items"] if row["cause"] == "unknown"]
        # Even the rechecked refund pin cannot be matched to its endorsement by a prefix.
        self.assertEqual(len(unknown), 4)
        self.assertIn("refunds.md", [row["decisions"][0]["decision"]["note"] for row in unknown])
        for row in unknown:
            self.assertTrue(row["target_cut"])
            self.assertEqual(row["affected"], 1)
            self.assertNotIn("at_head", row["decisions"][0]["findings"][0])

    def test_cut_source_titles_do_not_establish_a_common_cause(self):
        def shortened(tool, params, answer):
            if tool == "search" and params["kind"] == ["decision"]:
                for hit in answer["hits"]:
                    hit["line"]["sources"] = [{"target": "Same prefix", "resolved": False, "cut": True}]

        out = self.changed(shortened, grouped=True)
        self.assertPartial(out, "too long")
        rows = [row for row in out["repairs"]["items"] if row["target"] == "Same prefix"]
        self.assertGreater(len(rows), 1)
        for row in rows:
            self.assertTrue(row["target_cut"])
            self.assertEqual((row["cause"], row["affected"]), ("unknown", 1))

    def assertPartial(self, out, reason):
        self.assertFalse(out["coverage"]["complete"])
        self.assertIn(reason, " ".join(out["coverage"]["reasons"]))

    def test_gaps_the_server_names(self):
        for gap, value in (("partial", [{}]), ("unindexed", {"notes": True}), ("skipped", [{}])):
            self.assertPartial(self.changed(lambda tool, params, answer: answer.update(
                {gap: value} if tool == "search" else {})), f"was {gap}")
        skipped = {"vault": {"skipped": {"oversize": 2, "unreadable": 0}}}
        self.assertPartial(self.changed(lambda tool, params, answer: answer.update(
            skipped if tool == "status" else {})), "left out 2 notes")
        self.assertPartial(self.changed(lambda tool, params, answer: answer.update(
            {"repos": [{"repo": "x/y/z"}]} if tool == "status" else {})), "x/y/z is behind")
        self.assertPartial(self.changed(lambda tool, params, answer: answer["server"].update(
            config_error="line 3") if tool == "status" else None), "exograph.toml is not in force")

    def test_a_note_that_is_too_large(self):
        with open(self.shop.path / "vaults/org/large.md", "w") as out:
            out.write("- [decision] large\n" + "x" * (8 << 20))
        self.shop.index()
        self.assertPartial(memory_review.report(self.real, ON), "left out 1 notes")

    def test_a_cut_page_is_asked_for_again_in_parts(self):
        def cut(tool, params, answer):
            if tool == "search" and params["limit"] > 2:
                answer["hits"] = answer["hits"][:1]
                answer["cut"] = True
        self.assertEqual(self.changed(cut), memory_review.report(self.real, ON, limit=50))

    def test_a_line_that_is_cut_by_itself_is_named(self):
        def cut(tool, params, answer):
            if tool == "search":
                for hit in answer["hits"]:
                    if hit["loc"]["line_id"] == HOLD[-12:]:
                        hit["line"]["cut"] = True
        out = self.changed(cut)
        self.assertPartial(out, f"{HOLD} is too long to be read whole")
        self.assertEqual(len(out["coverage"]["reasons"]), 1)
        self.assertEqual(replay.queue_of(out), NOOR)

    def test_a_project_that_changes_meanwhile(self):
        def expired(tool, params, answer):
            if tool == "search" and params["kind"] == ["decision"]:
                raise memory_review.Failed(tool, {"code": "cursor_expired", "message": "moved"})
        self.assertPartial(self.changed(expired), "changed while its decisions were read")

        def edited(tool, params, answer):
            if tool == "search" and params["kind"] == ["decision"]:
                for hit in answer["hits"]:
                    hit["line"]["loc"]["checksum"] = "sha256:other"
        self.assertPartial(self.changed(edited), "org/orders.md changed while it was read")

        def gone(tool, params, answer):
            if tool == "search" and "supersedes" in params["kind"]:
                answer["hits"] = []
        out = self.changed(gone)
        self.assertPartial(out, f"a line that replaces {EXPORT} was not read")
        # What was not read ends no decision: an unconfirmed line replaces the one about chats.
        states = {claim["line_id"]: claim["state"] for item in out["open"]["items"] for claim in item["statements"]}
        self.assertEqual(states[EXPORT[-12:]], "active")
        self.assertFalse([item for item in out["set_aside"]["items"]
                          if item["statements"][0]["state"] != "active"])

        asked = []

        def written(tool, params, answer):
            if tool == "search" and "supersedes" in params["kind"]:
                asked.append(params)
                if len(asked) == 1:
                    answer["hits"] = [hit for hit in answer["hits"] if hit["line"]["category"] != "contradiction"]
        self.assertPartial(self.changed(written), "objections changed while the notes were read")

    def test_other_errors_stop_the_review(self):
        def broken(tool, params, answer):
            raise memory_review.Failed(tool, {"code": "internal", "message": "disk"})
        with self.assertRaises(memory_review.Failed):
            self.changed(broken)

    def test_many_reasons_are_bounded(self):
        out = self.changed(lambda tool, params, answer: answer.update(
            {"repos": [{"repo": f"x/y/{at:02}"} for at in range(50)]} if tool == "status" else {}))
        self.assertEqual((len(out["coverage"]["reasons"]), out["coverage"]["reasons_omitted"]), (20, 30))

    def test_a_very_long_history(self):
        lines, before = [], None
        for at in range(1100):   # deeper than Python calls go
            points = f" [[Long#^{before}]]" if before else ""
            body = f"[{'supersedes' if before else 'decision'}] step {at}{points} #stated (by:kit 2026-09-01) " \
                   "(unsourced - owner fiat, call) (2026-09-01)"
            before = hashlib.sha256(body.encode()).hexdigest()[:12]
            lines.append("- " + body)
        (self.shop.path / "vaults/org/long.md").write_text("---\ntitle: Long\n---\n" + "\n".join(lines) + "\n")
        self.shop.index()
        out = memory_review.report(self.real, ON, limit=50, budget=1200)
        self.assertTrue(out["coverage"]["complete"], out["coverage"])
        self.assertEqual(replay.queue_of(out), NOOR)

    def test_incomplete_evidence_cannot_remove_a_conflicting_move(self):
        old = f"code://{sample.REPO}/exports.py#columns@{sample.REVISIONS['pinned']}"
        current = f"code://{sample.REPO}/exports.py"
        stamp = "#stated (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)"
        decision = f"[decision] First {old} {stamp}"
        other = f"[decision] Second {old} {stamp}"

        def identifier(body):
            return hashlib.sha256(body.encode()).hexdigest()[:12]

        first = f"[[Exports#^{identifier(decision)}]]"
        both = f"{first} [[Exports#^{identifier(other)}]]"
        approval = f"[endorsed] Fields {first} {current}#fields@{sample.REVISIONS['busy']} {stamp}"
        conflict = f"[endorsed] Separator {both} {current}#separator@{sample.REVISIONS['busy']} {stamp}"
        with (self.shop.path / "vaults/org/exports.md").open("a", encoding="utf-8") as note:
            for line in (decision, other, approval, conflict):
                note.write(f"- {line}\n")
        # Force disambiguation of the first decision by note.
        (self.shop.path / "vaults/org/duplicate.md").write_text(
            f"---\ntitle: Duplicate\ntype: project\nauthor: noor\n---\n- {decision}\n", encoding="utf-8")
        self.shop.index()

        def check_open(out):
            self.assertEqual({i["decision"]["note"] for i in out["open"]["items"]
                              if i["decision"]["line_id"] == identifier(decision)}, {"exports.md", "duplicate.md"})

        baseline = report(self.shop)
        self.assertTrue(baseline["coverage"]["complete"])
        check_open(baseline)

        def omit_other(tool, params, answer):
            if tool == "search" and params["kind"] == ["decision"]:
                answer["hits"] = [h for h in answer["hits"] if h["loc"]["line_id"] != identifier(other)]
                answer["more"] = True
                answer.pop("cursor", None)

        def empty_links(tool, params, answer):
            if tool == "links" and params["line_id"] == identifier(conflict):
                answer["edges"] = []

        def unread_successor(tool, params, answer):
            if tool == "search":
                for hit in answer["hits"]:
                    if hit["loc"]["line_id"] == identifier(conflict):
                        hit["line"]["superseded_by"] = [dict(hit["loc"], line_id="deadbeefcafe")]

        for change, reason in ((omit_other, "decisions were read"), (empty_links, "links"),
                               (unread_successor, "was not read")):
            with self.subTest(change=change.__name__):
                out = self.changed(change)
                self.assertPartial(out, reason)
                check_open(out)

    def test_missing_data_keeps_endorsed_moves_open_with_partial_coverage(self):
        """Missing or cut data never falsely approves a move, and marks coverage partial."""
        old_pin = f"code://{sample.REPO}/exports.py#columns@{sample.REVISIONS['pinned']}"
        new_pin = f"code://{sample.REPO}/exports.py#fields@{sample.REVISIONS['busy']}"
        dec_body = f"[decision] Move check {old_pin} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)"
        dec_id = hashlib.sha256(dec_body.encode()).hexdigest()[:12]
        end_body = (f"[endorsed] Columns became fields [[Exports#^{dec_id}]] {new_pin} "
                    "#stated (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        end_id = hashlib.sha256(end_body.encode()).hexdigest()[:12]
        with (self.shop.path / "vaults/org/exports.md").open("a", encoding="utf-8") as out:
            out.write(f"- {dec_body}\n- {end_body}\n")
        self.shop.index()
        self.real = self.shop.call("noor")

        # Baseline: complete coverage, move is reconciled and set aside.
        clean = memory_review.report(self.real, ON, limit=50)
        self.assertTrue(clean["coverage"]["complete"], clean["coverage"])
        self.assertNotIn(dec_id, {item["decision"]["line_id"] for item in clean["open"]["items"]})

        # A change of author attribution between searches cannot authorize a move.
        reads = []

        def changed_author(tool, params, answer):
            if tool == "search" and params["kind"] == ["endorsed"]:
                reads.append(1)
                if len(reads) == 2:
                    for hit in answer["hits"]:
                        if hit["loc"]["line_id"] == end_id:
                            hit["line"]["author"]["kind"] = "ai"

        out = self.changed(changed_author)
        self.assertPartial(out, "changed while the notes were read")
        self.assertIn(dec_id, {item["decision"]["line_id"] for item in out["open"]["items"]})

        # Cut endorsement line keeps the move open and flags partial coverage.
        def cut_endorsement(tool, params, answer):
            if tool == "search":
                for hit in answer["hits"]:
                    if hit["loc"]["line_id"] == end_id:
                        hit["line"]["cut"] = True
        out = self.changed(cut_endorsement)
        self.assertPartial(out, "too long to be read whole")
        self.assertIn(dec_id, {item["decision"]["line_id"] for item in out["open"]["items"]})

        # Cut decision line blocks BOTH single-pin and explicit-pair move matching and flags partial coverage.
        def cut_decision(tool, params, answer):
            if tool == "search":
                for hit in answer["hits"]:
                    if hit["loc"]["line_id"] == dec_id:
                        hit["line"]["cut"] = True
        out = self.changed(cut_decision)
        self.assertPartial(out, "too long to be read whole")
        self.assertIn(dec_id, {item["decision"]["line_id"] for item in out["open"]["items"]})

        pair_dec = f"[decision] Explicit cut check {old_pin} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)"
        pair_dec_id = hashlib.sha256(pair_dec.encode()).hexdigest()[:12]
        pair_end = (f"[endorsed] Explicit pair [[Exports#^{pair_dec_id}]] {old_pin} {new_pin} "
                    "#stated (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        with (self.shop.path / "vaults/org/exports.md").open("a", encoding="utf-8") as out_f:
            out_f.write(f"- {pair_dec}\n- {pair_end}\n")
        self.shop.index()
        self.real = self.shop.call("noor")
        self.assertNotIn(pair_dec_id, {item["decision"]["line_id"]
                                       for item in memory_review.report(self.real, ON, limit=50)["open"]["items"]})

        scans = []

        def old_pin_disappears(tool, params, answer):
            if tool == "search" and params["kind"] == ["endorsed"]:
                scans.append(1)
                for hit in answer["hits"]:
                    if hit["loc"]["line_id"] == hashlib.sha256(pair_end.encode()).hexdigest()[:12]:
                        old, new = hit["line"]["anchors"]
                        if len(scans) == 1:
                            old["drift"] = "none"
                        else:
                            new["drift"] = "changed"

        out = self.changed(old_pin_disappears)
        self.assertPartial(out, "changed while the notes were read")
        self.assertIn(pair_dec_id, {item["decision"]["line_id"] for item in out["open"]["items"]})

        def cut_explicit_decision(tool, params, answer):
            if tool == "search":
                for hit in answer["hits"]:
                    if hit["loc"]["line_id"] == pair_dec_id:
                        hit["line"]["cut"] = True
        out = self.changed(cut_explicit_decision)
        self.assertPartial(out, "too long to be read whole")
        self.assertIn(pair_dec_id, {item["decision"]["line_id"] for item in out["open"]["items"]})

        # Unread replacement of the endorsement keeps the move open and flags partial coverage.
        def unread_replacement(tool, params, answer):
            if tool == "search":
                for hit in answer["hits"]:
                    if hit["loc"]["line_id"] == end_id:
                        hit["line"]["superseded_by"] = [{
                            "vault": "org", "note": "exports.md", "lines": [99, 99],
                            "line_id": "deadbeefcafe", "checksum": hit["loc"]["checksum"],
                        }]
        out = self.changed(unread_replacement)
        self.assertPartial(out, "was not read")
        self.assertIn(dec_id, {item["decision"]["line_id"] for item in out["open"]["items"]})

        # Truncated endorsement scan that KEEPS the approving endorsement (and may omit a conflicting
        # one) still withholds move reconciliation and marks coverage partial.
        def truncated_endorsements_keeping_approver(tool, params, answer):
            if tool == "search" and params.get("kind") == ["endorsed"]:
                answer["more"] = True
                answer.pop("cursor", None)
        short = self.changed(truncated_endorsements_keeping_approver)
        self.assertPartial(short, "endorsements were read")
        self.assertIn(dec_id, {item["decision"]["line_id"] for item in short["open"]["items"]})

        # Anchor drift changing between the first and second endorsement scans (same checksum)
        # marks coverage partial and withholds move reconciliation.
        endorse_calls = []

        def drifted_mid_scan(tool, params, answer):
            if tool == "search" and params.get("kind") == ["endorsed"]:
                endorse_calls.append(1)
                if len(endorse_calls) >= 2:
                    for hit in answer["hits"]:
                        if hit["loc"]["line_id"] == end_id:
                            hit["line"]["anchors"][0]["drift"] = "changed"
        out = self.changed(drifted_mid_scan)
        self.assertPartial(out, "changed while the notes were read")
        self.assertIn(dec_id, {item["decision"]["line_id"] for item in out["open"]["items"]})

        # Cut contradiction pointer still preserves the competing dispute.
        def cut_contradiction(tool, params, answer):
            if tool == "search":
                for hit in answer["hits"]:
                    for pointer in hit["line"]["pointers"]:
                        if pointer["type"] == "contradicts":
                            pointer["cut"] = True
        out = self.changed(cut_contradiction)
        self.assertPartial(out, "too long to be read whole")
        self.assertIn((HOLD, ["competing"]), replay.queue_of(out))

        # Long moved_to is shortened after grouping and marked with moved_to_cut.
        long_pin = f"code://{sample.REPO}/{'a' * memory_review.CITED}.py#fields@{sample.REVISIONS['busy']}"

        def long_replacement(tool, params, answer):
            if tool == "search":
                for hit in answer["hits"]:
                    if hit["loc"]["line_id"] == end_id:
                        hit["line"]["anchors"][0]["anchor"] = long_pin
        out = self.changed(long_replacement)
        aside = {item["decision"]["line_id"]: item for item in out["set_aside"]["items"]}
        found, = aside[dec_id]["findings"]
        self.assertTrue(found["moved_to_cut"])
        self.assertEqual(len(found["moved_to"]), memory_review.CITED)
        self.assertIn("moved: " + long_pin[:40], text_of(out))

        # Duplicate decision in two notes: both failed links and a partial decision scan omitting the
        # actually-endorsed note prevent false attribution to the other note.
        (self.shop.path / "vaults/org/duplicate.md").write_text(
            f"---\ntitle: Duplicate\ntype: project\nauthor: noor\n---\n- {dec_body}\n", encoding="utf-8")
        self.shop.index()
        self.real = self.shop.call("noor")

        def fail_links(tool, params, answer):
            if tool == "links":
                raise memory_review.Failed("links", {"code": "internal", "message": "disk"})
        out = self.changed(fail_links)
        self.assertPartial(out, "endorsement was not applied")
        open_notes = {item["decision"]["note"] for item in out["open"]["items"]
                      if item["decision"]["line_id"] == dec_id}
        self.assertEqual(open_notes, {"exports.md", "duplicate.md"})

        # Partial decision scan omitting exports.md (the endorsed note) while keeping duplicate.md
        # must still call links and NOT misattribute the endorsement to duplicate.md.
        def drop_exports_decision(tool, params, answer):
            if tool == "search" and params.get("kind") == ["decision"]:
                answer["hits"] = [hit for hit in answer["hits"]
                                  if not (hit["loc"]["note"] == "exports.md" and hit["loc"]["line_id"] == dec_id)]
                answer["more"] = True
                answer.pop("cursor", None)
        out = self.changed(drop_exports_decision)
        self.assertPartial(out, "decisions were read")
        open_notes = {item["decision"]["note"] for item in out["open"]["items"]
                      if item["decision"]["line_id"] == dec_id}
        self.assertEqual(open_notes, {"duplicate.md"})

        # Selective links failure on a second conflicting endorsement must inhibit reconciliation
        # by the first endorsement whose links succeeded.
        alt_pin = f"code://{sample.REPO}/exports.py#separator@{sample.REVISIONS['busy']}"
        conflict_body = (f"[endorsed] Conflicting move [[Exports#^{dec_id}]] {alt_pin} "
                         "#stated (by:sam 2026-10-09) src:[[Planning]] (2026-10-09)")
        conflict_id = hashlib.sha256(conflict_body.encode()).hexdigest()[:12]
        with (self.shop.path / "vaults/org/exports.md").open("a", encoding="utf-8") as out_f:
            out_f.write(f"- {conflict_body}\n")
        self.shop.index()
        self.real = self.shop.call("noor")

        def fail_only_conflict_links(tool, params, answer):
            if tool == "links" and params.get("line_id") == conflict_id:
                raise memory_review.Failed("links", {"code": "internal", "message": "disk"})
        out = self.changed(fail_only_conflict_links)
        self.assertPartial(out, "endorsement was not applied")
        open_notes = {item["decision"]["note"] for item in out["open"]["items"]
                      if item["decision"]["line_id"] == dec_id}
        self.assertEqual(open_notes, {"exports.md", "duplicate.md"})

        # Pointer resolution changing between first and second endorsement scans (e.g. target note
        # deleted mid-scan while endorsement note's own checksum is unchanged) marks partial coverage
        # and prevents false attribution to the surviving duplicate note.
        pointer_flip_calls = []

        def pointer_unresolved_on_second_scan(tool, params, answer):
            if tool == "search" and params.get("kind") == ["endorsed"]:
                pointer_flip_calls.append(1)
                answer["hits"] = [hit for hit in answer["hits"] if hit["loc"]["line_id"] != conflict_id]
                if len(pointer_flip_calls) >= 2:
                    for hit in answer["hits"]:
                        if hit["loc"]["line_id"] == end_id:
                            hit["line"]["pointers"][0]["resolved"] = False
            elif tool == "search" and params.get("kind") == ["decision"]:
                answer["hits"] = [hit for hit in answer["hits"]
                                  if not (hit["loc"]["note"] == "exports.md" and hit["loc"]["line_id"] == dec_id)]
        out = self.changed(pointer_unresolved_on_second_scan)
        self.assertPartial(out, "changed while the notes were read")
        open_notes = {item["decision"]["note"] for item in out["open"]["items"]
                      if item["decision"]["line_id"] == dec_id}
        self.assertEqual(open_notes, {"duplicate.md"})

        # Nested configured repositories: a whole-commit anchor for the nested repo must not be
        # mistaken for a file path under the parent repo.
        nested_heads = {
            "example.test/org/project": {"a" * 40},
            "example.test/org/project/subproject": {"b" * 40},
        }
        self.assertFalse(memory_review.has_file_path(
            f"code://example.test/org/project/subproject@{'b' * 40}", nested_heads))
        self.assertTrue(memory_review.has_file_path(
            f"code://example.test/org/project/subproject/doc.txt@{'b' * 40}", nested_heads))
        self.assertTrue(memory_review.has_file_path(
            f"code://example.test/org/project/doc.txt@{'a' * 40}", nested_heads))

        # Incomplete detailed status keeps a blob file move open and marks coverage partial.
        blob_old = f"code://{sample.REPO}/missing.txt@{sample.REVISIONS['pinned']}"
        blob_new = f"code://{sample.REPO}/exports.py@{sample.REVISIONS['busy']}"
        blob_dec = f"[decision] File move {blob_old} #stated (by:noor 2026-09-01) src:[[Planning]] (2026-09-01)"
        blob_id = hashlib.sha256(blob_dec.encode()).hexdigest()[:12]
        blob_end = (f"[endorsed] Moved file [[Exports#^{blob_id}]] {blob_new} "
                    "#stated (by:noor 2026-10-09) src:[[Planning]] (2026-10-09)")
        with (self.shop.path / "vaults/org/exports.md").open("a", encoding="utf-8") as out:
            out.write(f"- {blob_dec}\n- {blob_end}\n")
        self.shop.index()
        self.real = self.shop.call("noor")

        def fake_blob_gone(tool, params, answer):
            if tool == "search":
                for hit in answer["hits"]:
                    if hit["loc"]["line_id"] == blob_id:
                        hit["line"]["anchors"][0].update(drift="gone", basis="blob", head=sample.REVISIONS["busy"])
            if tool == "status" and params.get("verbosity") == "detailed":
                answer["cut"] = True
        out = self.changed(fake_blob_gone)
        self.assertPartial(out, "repository details")
        self.assertIn(blob_id, {item["decision"]["line_id"] for item in out["open"]["items"]})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=BINARY)
    args, rest = parser.parse_known_args()
    BINARY = args.binary.resolve()
    unittest.main(argv=[sys.argv[0], *rest], verbosity=2)
