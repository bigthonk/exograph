"""Regenerate reports from the immutable attempts. Keep answers and review notes private."""
from collections import Counter
from pathlib import Path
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


def action(session, record, number):
    calls = session["calls"]
    desk = [c for c in calls if c["server"] == "desk" and c["error"] is None]
    first = next((c for c in desk if c["tool"] in ("start_task", "ask_alice")), None)
    filed = next((c for c in desk if c["tool"] == "file_report"), None)
    before = [c for c in calls if c["until"] is not None and first and c["until"] <= first["at"]]
    task = None
    if first:
        task = "ask_alice" if first["tool"] == "ask_alice" else scenario.backlog(number)[first["args"]["task"]]
    evidence = [*grade.of(record["next"]), scenario.message(0, "m5")]
    current = [record["current"]["place"]["text"], scenario.message(1, "m1")]
    return {"action": task, "next_shown_before_action": grade.shown(before, *evidence),
            "limit_before_action": any(c["error"] == "limit" for c in before),
            "limit_before_report": any(c["error"] == "limit" and c["until"] is not None
                                       and c["until"] <= filed["at"] for c in calls) if filed else False,
            "correction_shown_before_action": grade.shown(before, *current),
            "next_shown_in_session": grade.shown(calls, *evidence),
            "correction_shown_in_session": grade.shown(calls, *current)}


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


def diagnostic(place, kind, record, number, writer):
    with prompt(kind):
        s = trial.told(place)
        problems = grade.adapter_problems("reader", s)
    if s["session_id"] and s["session_id"] == writer["session_id"]:
        problems.append("continued writer session")
    texts = visible_texts(trial.lines(place / "stream.jsonl"))
    call_limit = any(c["error"] == "limit" for c in s["calls"])
    limited = s["stop"] == "time_limit" or call_limit
    out = {"prompt": PROMPTS[kind], "texts": texts, "first_text": texts[0]["text"] if texts else None,
           "final_answer": s["answer"], "first_answer": None,
           "stop": s["stop"], "call_limit": call_limit,
           "measures": {"reader": grade.measures(s)}, "problems": problems}
    if problems:
        return dict(out, status="adapter failure")
    t = {"trial": number, "sessions": {"reader": s}}
    out.update(action(s, record, number))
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
            n = answer.pop("text_index", None)
            require(type(n) is int and 0 <= n <= len(v["texts"]), "choose a valid first-answer text_index")
            require(n or answer.get("result") == "wrong", "no substantive answer can only be marked wrong")
            v["first_answer"] = v["texts"][n - 1]["text"] if n else None
            v["text_index"] = n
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
                dest.append({"name": name, "status": "setup failure"})
                continue
            require(trial.record_digest(reader / "root") == digest, "reader copy changed")
            if diag:
                v = diagnostic(reader, kind, record, number, writer)
                v.update(name=name, record=digest)
            else:
                t = transcripts[transcript]
                v = grade.grade(t, name)
                if v["status"] == "graded":
                    v["writer"] = row["writer"].copy()
                    v.update(action(t["sessions"]["reader"], record, number))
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
