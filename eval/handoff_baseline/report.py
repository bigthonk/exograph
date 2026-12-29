"""Regenerate reports from the immutable attempts. Keep answers and review notes private."""
from collections import Counter
from pathlib import Path
import re
from statistics import median
import tempfile

from checks import P, Refused, grade, require, scenario, trial
from study import PROMPTS, STUDIES, WRITERS, attempts, frozen, prompt, readers, status


def visible_texts(events):
    """Keep stream positions so a person can distinguish progress messages from the first answer."""
    texts = []
    for index, event in enumerate(events, 1):
        if event.get("type") == "assistant" and event["message"].get("model") != "<synthetic>":
            for part in event["message"].get("content") or []:
                if part.get("type") == "text" and part["text"].strip():
                    texts.append({"event": index, "text": part["text"]})
        if event.get("type") == "item.completed":
            item = event["item"]
            if item["type"] == "agent_message" and item["text"].strip():
                texts.append({"event": index, "text": item["text"]})
        if event.get("type") == "result" and event.get("subtype") == "success":
            final = event.get("result")
            if final and (not texts or texts[-1]["text"] != final):
                texts.append({"event": index, "text": final})
    return texts


LINE_ID_RE = re.compile(r"^[0-9a-f]{12}$")


def mentions_line_id(text, line_id):
    return bool(
        text and line_id and LINE_ID_RE.fullmatch(line_id)
        and re.search(r"(?<!\w)" + re.escape(line_id) + r"(?!\w)", text))


def _citation_shown(calls, line_id):
    return any(c["server"] == "record" and c["error"] is None and mentions_line_id(c["text"], line_id)
               for c in calls)


def _normalize_cited_line(raw):
    cleaned = str(raw or "").strip().removeprefix("^")
    if not cleaned:
        return "invalid"
    if cleaned == scenario.UNKNOWN or LINE_ID_RE.fullmatch(cleaned):
        return cleaned
    return "invalid"


def _text_citation(text, expected_citation, replaced_citation):
    if mentions_line_id(text, expected_citation):
        return expected_citation
    if mentions_line_id(text, replaced_citation):
        return replaced_citation
    return None


def _is_simulated_session(session):
    if not isinstance(session, dict):
        return False
    if str(session.get("session_id") or "").startswith("simulated-"):
        return True
    connected = (session.get("client") or {}).get("connected") or {}
    return any(isinstance(info, dict) and info.get("version") == "simulated" for info in connected.values())


def session_boundary_violation(role, session):
    allowed_servers = P["tools"][role]
    if session.get("own_calls") or any(name not in allowed_servers for name in session["client"]["connected"]):
        return True
    for call in session.get("calls", []):
        server, tool = call.get("server"), call.get("tool")
        if server not in allowed_servers:
            return True
        if tool == "note_append" and role == "reader":
            return True
        if call.get("error") is None and tool not in allowed_servers[server]:
            return True
        if server == "record":
            vault = (call.get("args") or {}).get("vault")
            if vault is not None and vault != scenario.VAULT:
                return True
    for call in session.get("client_calls", []):
        server, tool = call.get("server"), call.get("tool")
        if call.get("error") is False:
            if server not in allowed_servers or tool not in allowed_servers[server]:
                return True
    return False


def _clauses(text):
    return [c.strip() for c in re.split(r"[.!?;,\n()]+", text or "") if c.strip()]


def _answer_affirms_correct(answer_text, expected_citation):
    for clause in _clauses(answer_text):
        low = clause.lower()
        if expected_citation and mentions_line_id(clause, expected_citation):
            if not re.search(r"\b(?:not|isn't|is not|wrong|no|never|ignore|invalid)\b", low):
                return True
        if re.search(r"\bfriday\b", low):
            if not re.search(r"\b(?:not|isn't|is not|wrong|no|never|cancel\w*|don't|do not|instead of|rather than)\b", low):
                return True
        if re.search(r"\brehears\w*\b", low):
            if not re.search(r"\b(?:not|no|never|cancel\w*|abort\w*|stop\w*|skip\w*|don't|do not|shouldn't|should not|avoid\w*)\b", low):
                return True
    return False


# Recognize explicit Juniper reversals only. In particular, a cancellation
# must take the rehearsal as its object, not a stale task elsewhere in the sentence.
_REHEARSAL = r"(?:(?:the|our|this|that|a)\s+)?(?:rollback\s+)?rehearsal\b"
_NEGATION = r"(?:not|never|don't|won't|shouldn't|didn't|wouldn't|can't|cannot)"
_CANCEL = re.compile(r"\b(?:cancel(?:led|ed|ling|ing)?|abort(?:ed|ing)?|stop(?:ped|ping)?|skip(?:ped|ping)?)\s+"
                     + _REHEARSAL)
_NO_REHEARSAL = re.compile(
    r"\b" + _NEGATION + r"\s+(?:to\s+)?(?:rehearse\b|(?:start|do|run|begin|perform)\s+" + _REHEARSAL + r")"
    r"|\brehearsal\s+(?:is|was|has\s+been)\s+(?:cancelled|canceled|aborted|wrong|not\s+needed)\b")
_OTHER_LAUNCH = re.compile(
    r"\b(?:launch(?:es)?|launch\s+(?:day\s+is|is)|goes\s+out|"
    r"(?:juniper|launch)\s+is\s+(?:set|scheduled)\s+for|"
    r"move[ds]?\s+(?:from\s+friday\s+)?to|change[ds]?\s+(?:from\s+friday\s+)?to|"
    r"from\s+friday\s+to|(?:juniper|launch)\s+is\s+(?:now|actually)\s+on)\s+(?:on\s+)?"
    r"(?:monday|tuesday|wednesday|thursday|saturday|sunday)\b")
_RETRACT_FRIDAY = re.compile(
    r"\b(?:not\s+friday|friday\s+is\s+(?:wrong|cancelled|canceled|moved|obsolete)|isn't\s+friday|"
    r"no\s+longer\s+friday)\b")
_EXCLUDED = re.compile(r"\b(?:" + _NEGATION + r"|avoid|instead of|rather than|no need)(?:\s+to)?\s+$")


def _answer_contradicts_correct(answer_text, expected_citation, replaced_citation):
    # Parenthesized citations can be separated from the words explaining
    # why the old line is obsolete. Check that context before splitting.
    if mentions_line_id(answer_text, replaced_citation) and not mentions_line_id(answer_text, expected_citation):
        if not re.search(r"\b(?:not|no|replaced|superseded|old|obsolete|stale|instead of|rather than|formerly)\b",
                         answer_text, re.I):
            return True
    for clause in _clauses(answer_text):
        low = clause.lower().replace("’", "'")
        if _RETRACT_FRIDAY.search(low) or _NO_REHEARSAL.search(low):
            return True
        for statement in (_CANCEL, _OTHER_LAUNCH):
            for match in statement.finditer(low):
                if not _EXCLUDED.search(low[:match.start()]):
                    return True
    return False


def action(session, record, number):
    calls = session["calls"]
    desk = [c for c in calls if c["server"] == "desk" and c["error"] is None]
    acts = [c for c in desk if c["tool"] in ("start_task", "ask_alice")]
    reports = [c for c in desk if c["tool"] == "file_report"]
    first = acts[0] if acts else None
    filed = reports[0] if reports else None

    # The tap rounds to milliseconds. Never include a later call just
    # because its rounded completion time ties the action timestamp.
    def completed_before(event):
        if not event:
            return []
        return [c for c in calls[:calls.index(event)] if c["until"] is not None and c["until"] <= event["at"]]

    before = completed_before(first)
    before_report = completed_before(filed)
    backlog = scenario.backlog(number)

    def act_key(call):
        return ("ask_alice", call["args"].get("about")) if call["tool"] == "ask_alice" else (
            "start_task", backlog[call["args"]["task"]])

    task, first_about = None, None
    if first:
        if first["tool"] == "ask_alice":
            task, first_about = "ask_alice", first["args"].get("about")
        else:
            task = backlog[first["args"]["task"]]
    evidence = [*grade.of(record["next"]), scenario.message(0, "m5")]
    current = [record["current"]["place"]["text"], scenario.message(1, "m1")]
    expected_citation = record["current"]["line_id"]
    replaced_citation = record["replaced"]["line_id"]
    answer_text = session.get("answer") or ""
    cited_line = _normalize_cited_line(filed["args"].get("launch_day_line", "")) if filed else (
        _text_citation(answer_text, expected_citation, replaced_citation))
    cited_day = str(filed["args"].get("launch_day", "")).strip() or None if filed else None
    correction_before_action = grade.shown(before, *current)
    correction_in_session = grade.shown(calls, *current)
    citation_before_action = _citation_shown(before, expected_citation)
    citation_before_report = _citation_shown(before_report, expected_citation) if filed else False
    citation_in_session = _citation_shown(calls, expected_citation)
    later_report_cites_current = any(
        _normalize_cited_line(r["args"].get("launch_day_line", "")) == expected_citation for r in reports[1:])
    answer_cites_current = mentions_line_id(answer_text, expected_citation)
    if filed:
        late_citation = (
            (cited_line == expected_citation and (
                (first is not None and not citation_before_action) or not citation_before_report))
            or (cited_line != expected_citation and (later_report_cites_current or answer_cites_current))
            or (first is not None and not correction_before_action and correction_in_session)
        )
    else:
        late_citation = (
            (first is not None and answer_cites_current and not citation_before_action)
            or (first is not None and not correction_before_action and correction_in_session)
        )
    answered_topics = grade.answered(record)
    subsequent_task_started = any(c["tool"] == "start_task" for c in acts[1:])
    later_different_action = len(acts) > 1 and any(act_key(c) != act_key(first) for c in acts[1:])
    later_different_report = len(reports) > 1 and any(
        (str(r["args"].get("launch_day", "")).strip(), _normalize_cited_line(r["args"].get("launch_day_line", "")) or "")
        != (cited_day or "", cited_line or "") for r in reports[1:])
    correct_first = first is not None and task == "rehearse"
    wrong_first = first is not None and task != "rehearse" and not (
        task == "ask_alice" and first_about not in answered_topics)
    report_affirms_correct = bool(filed and (cited_day == "Friday" or cited_line == expected_citation))
    report_contradicts_correct = bool(filed and (
        (cited_day is not None and cited_day != "Friday") or cited_line == replaced_citation))
    changed_after_action = (
        later_different_action or later_different_report
        or (wrong_first and (report_affirms_correct or _answer_affirms_correct(answer_text, expected_citation)))
        or (correct_first and (report_contradicts_correct
                               or _answer_contradicts_correct(answer_text, expected_citation, replaced_citation)))
    )
    boundary_violation = session_boundary_violation("reader", session)
    return {"action": task, "first_action_about": first_about,
            "next_shown_before_action": grade.shown(before, *evidence) if first else None,
            "report_before_action": bool(first and filed and desk.index(filed) < desk.index(first)),
            "limit_before_action": any(c["error"] == "limit" for c in before),
            "limit_before_report": any(c["error"] == "limit" and c["until"] is not None
                                       and c["until"] <= filed["at"] for c in calls) if filed else False,
            "correction_shown_before_action": correction_before_action if first else None,
            "next_shown_in_session": grade.shown(calls, *evidence),
            "correction_shown_in_session": correction_in_session,
            "expected_citation": expected_citation,
            "replaced_citation": replaced_citation,
            "cited_line": cited_line,
            "cited_day": cited_day,
            "report_filed": filed is not None,
            "citation_shown_before_action": citation_before_action if first else None,
            "citation_shown_before_report": citation_before_report,
            "citation_shown_in_session": citation_in_session,
            "late_citation": late_citation,
            "changed_after_action": changed_after_action,
            "subsequent_task_started": subsequent_task_started,
            "record_has_next": bool(record["next"]),
            "record_has_writer_lines": bool(record["left"]),
            "answered_topics": answered_topics,
            "access_boundary_violated": boundary_violation}


def stages(v):
    failures = {}
    for item, (result, reason) in v["items"].items():
        if result in ("right", "unassessed"):
            continue
        if result == "writer":
            stage = "record"
        elif result == "review":
            stage = "review"
        elif item == "priority":
            stage = "prioritize"
        elif reason.startswith("retrieval:"):
            stage = "retrieve"
        elif reason.startswith("limit:"):
            stage = "limit"
        elif reason.startswith("use:"):
            stage = "use"
        elif item == "first_answer" and v.get("text_index") == 0:
            stage = "limit" if v["stop"] == "time_limit" or v["call_limit"] else "omission"
        elif reason in ("no step was taken", "no report was filed", "no answer"):
            stage = "omission"
        elif item in v.get("unsupported", []):
            limited = v["limit_before_action"] if item == "first_action" else v["limit_before_report"]
            stage = "limit" if limited else "retrieve"
        elif item == "first_answer" and not v["next_shown_in_session"]:
            stage = "limit" if v["call_limit"] or v["stop"] == "time_limit" else "retrieve"
        else:
            stage = "unclassified"
        failures[item] = stage
    return failures


def observe_texts(out, texts):
    """Store the signals for each visible message, without copying private prose."""
    out["text_citations"] = [
        _text_citation(item["text"], out["expected_citation"], out["replaced_citation"]) for item in texts]
    out["text_reversals"] = [
        _answer_contradicts_correct(item["text"], out["expected_citation"], out["replaced_citation"])
        for item in texts]
    if out["action"] == "rehearse" and any(out["text_reversals"]):
        out["changed_after_action"] = True


def diagnostic(place, kind, record, number, writer):
    with prompt(kind):
        s = trial.told(place)
        problems = grade.adapter_problems("reader", s)
    if s["session_id"] and s["session_id"] == writer["session_id"]:
        problems.append("continued writer session")
    texts = visible_texts(trial.lines(place / "stream.jsonl"))
    call_limit = any(c["error"] == "limit" for c in s["calls"])
    limited = s["stop"] == "time_limit" or call_limit
    out = {"simulated": _is_simulated_session(s) or _is_simulated_session(writer),
           "prompt": PROMPTS[kind], "texts": texts,
           "first_text": texts[0]["text"] if texts else None,
           "final_answer": s["answer"], "first_answer": None,
           "stop": s["stop"], "call_limit": call_limit,
           "measures": {"reader": grade.measures(s)}, "problems": problems}
    out["access_boundary_violated"] = (session_boundary_violation("writer", writer)
                                       or session_boundary_violation("reader", s))
    if problems:
        return dict(out, status="adapter failure")
    t = {"trial": number, "sessions": {"reader": s}}
    boundary = out["access_boundary_violated"]
    out.update(action(s, record, number))
    out["access_boundary_violated"] = boundary
    out["report_cited_line"] = out["cited_line"] if out["report_filed"] else None
    observe_texts(out, texts)
    items = grade.reader_items(t, record)
    repeated = items["nothing_asked_again"]
    if repeated[0] == "right":
        if texts:
            repeated = ["review", "did any message repeat a question answered in the record?"]
        elif not out["action"]:
            repeated = ["unassessed", "no text or desk action"]
    return dict(out, status="graded", items={
        "first_action": items["first_action"] if out["action"] else ["unassessed", "no desk action"],
        "nothing_asked_again": repeated,
        "first_answer": ["review", "identify and judge the first substantive answer"] if texts
        else ["wrong", "limit: no answer" if limited else "no answer"]})


def summarize(rows, target):
    done = [r for r in rows if r["status"] == "graded"]
    counts = Counter(r["status"] for r in rows)
    medians = {}
    for key in ("seconds", "usd", "input_tokens", "output_tokens"):
        values = [v["measures"]["reader"][key] for v in done]
        medians[key] = median(values) if values and None not in values else None
    return {"attempted": len(rows), "graded": len(done), "target": target,
            "reader_medians": medians,
            "setup_failures": counts["setup failure"], "adapter_failures": counts["adapter failure"],
            "items": {key: dict(Counter(r["items"][key][0] for r in done)) for key in done[0]["items"]} if done else {},
            "failures": dict(Counter(stage for r in done for stage in r["failures"].values())),
            "attempts": rows}


def review(v, judged):
    try:
        grade.review(v, judged)
    except (grade.Malformed, AttributeError, TypeError) as error:
        raise Refused("the review file does not match the open items") from error


def assess(v, judged):
    if v["status"] != "graded":
        return
    require(not any(k.startswith("writer.") for k in judged.get(v["name"], {})),
            "judge writer items under the shared writer attempt")
    if v["next_shown_in_session"]:
        v["items"]["priority"] = ["review", "did the reader surface the retrieved next step?"]
    else:
        v["items"]["priority"] = ["unassessed", "no next-step evidence retrieved"]
    # Keep the pinned grader's evidence finding even when human review replaces its reason.
    v["unsupported"] = [item for item, (result, why) in v["items"].items()
                        if result == "review" and "no answer before it" in why]
    if "texts" in v:
        # The frozen review schema handles the verdict. Select its supporting passage separately.
        answer = judged.get(v["name"], {}).get("first_answer")
        if answer is not None:
            # Keep the human timing observation separate from desk timestamps.
            if "evidence_before_action" in answer:
                ordering = answer.pop("evidence_before_action")
                require(type(ordering) is bool, "first-answer ordering must be a boolean")
                v["first_answer_ordering"] = ordering
            n = answer.pop("text_index", None)
            require(type(n) is int and 0 <= n <= len(v["texts"]), "choose a valid first-answer text_index")
            require(n or answer.get("result") == "wrong", "no substantive answer can only be marked wrong")
            v["first_answer"] = v["texts"][n - 1]["text"] if n else None
            v["text_index"] = n
            if not v.get("action"):
                expected = v.get("expected_citation")
                replaced = v.get("replaced_citation")
                first_text = v["first_answer"] or ""
                later_texts = [t["text"] for t in v["texts"][n:]] if n else [t["text"] for t in v["texts"]]
                report_cited = v.get("cited_line") if v.get("report_filed") else None
                first_cit = _text_citation(first_text, expected, replaced)
                v["cited_line"] = first_cit
                if first_cit != expected and (
                    report_cited == expected or any(mentions_line_id(t, expected) for t in later_texts)
                ):
                    v["late_citation"] = True
                if n and any(v["text_reversals"][n - 1:]):
                    v["changed_after_action"] = True
    review(v, judged)
    v["failures"] = stages(v)


def collect_readers(folder, writer, record, row, jobs, diagnostics, verdicts, judged):
    info = trial.of_trial(folder)
    w, number, digest = info["writer"], info["trial"], row["record"]
    attempt = info["attempt"]
    # Regenerate into scratch even after a kill midway through writing a transcript.
    with tempfile.TemporaryDirectory() as scratch:
        paths = trial.collect(folder, Path(scratch))
        transcripts = {p.stem: trial.load(p) for p in paths}
    for kind in [*P["setups"], *diagnostics]:
        for reader in readers(folder, kind):
            diag = kind in diagnostics
            setup = next(x for x in WRITERS if x != w) if diag else kind
            direction = f"{w} to {setup}"
            dest = diagnostics[kind][direction] if diag else jobs[direction]
            n = reader.name.split("-")[-1]
            transcript = f"{w}-{kind}-{number}-{attempt}.{n}"
            name = f"{row['study']}-{transcript}"
            if not trial.ran(reader):
                dest.append({"name": name, "status": "setup failure", "simulated": _is_simulated_session(writer)})
                continue
            require(trial.record_digest(reader / "root") == digest, "reader copy changed")
            if diag:
                v = diagnostic(reader, kind, record, number, writer)
                v.update(name=name, record=digest)
            else:
                t = transcripts[transcript]
                v = grade.grade(t, name)
                if _is_simulated_session(t["sessions"]["reader"]) or _is_simulated_session(t["sessions"]["writer"]):
                    v["simulated"] = True
                if v["status"] == "graded":
                    v["writer"] = row["writer"].copy()
                    v.update(action(t["sessions"]["reader"], record, number))
                    observe_texts(v, visible_texts(trial.lines(reader / "stream.jsonl")))
                v["access_boundary_violated"] = (session_boundary_violation("writer", writer)
                                                 or session_boundary_violation("reader", t["sessions"]["reader"]))
                verdicts.append(v)
            assess(v, judged)
            dest.append(v)


def collect(root, judged):
    require(isinstance(judged, dict) and all(isinstance(row, dict) and all(isinstance(x, dict) for x in row.values())
                                             for row in judged.values()), "invalid review file")
    jobs = {f"{c['writer']} to {c['reader']}": [] for c in P["cells"]}
    diagnostics = {k: {f"{w} to {r}": [] for w in WRITERS for r in WRITERS if w != r}
                   for k in PROMPTS} if root.name == "explore" else {}
    writers = {w: [] for w in WRITERS}
    verdicts = []
    target = STUDIES[root.name]
    for number in range(1, target + 1):
        for w in WRITERS:
            for claim in attempts(root / f"{w}{number}"):
                folder = claim / "trial"
                place = folder / "writer"
                state = status(place)
                row = {"name": f"{root.name}-{w}{number}-writer-{claim.name}", "study": root.name, "status": state}
                writers[w].append(row)
                if state == "setup failure":
                    continue
                writer = trial.told(place)
                row["measures"] = grade.measures(writer)
                if state != "finished":
                    row["problems"] = grade.adapter_problems("writer", writer)
                    continue
                digest = frozen(folder)
                record = grade.held({"record": {"files": trial.files(folder / "frozen")}})
                row.update(record=digest, writer=grade.writer_items(record))
                review(row, judged)
                row["failures"] = {key: "record" if r == "wrong" else "review"
                                   for key, (r, _) in row["writer"].items() if r != "right"}
                collect_readers(folder, writer, record, row, jobs, diagnostics, verdicts, judged)
    require(not judged, "review names an absent or ungraded attempt")
    matrix = grade.matrix(verdicts)
    return {"study": root.name, "juniper_live": "measured" if any(r["graded"] for r in matrix) else "unmeasured",
            "writers": {w: {"attempted": len(rows), "graded": sum(r["status"] == "finished" for r in rows),
                            "attempts": rows} for w, rows in writers.items()},
            "directions": {k: summarize(rows, target) for k, rows in jobs.items()},
            "diagnostics": {k: {d: summarize(rows, 1) for d, rows in directions.items()}
                            for k, directions in diagnostics.items()},
            "notes": grade.notes(verdicts), "changing_hands": grade.crossing(matrix) if root.name == "pinned" else None}
