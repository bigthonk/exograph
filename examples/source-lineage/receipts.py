"""Join visible citation paths to the reproduction checker's report and run IDs."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "reproduction-check"))
import check as reproduction  # noqa: E402


def markers_for(refs, children):
    """A relation edge omits the title and marker. Never guess their pairing."""
    titles = {ref["target"] for ref in refs}
    if (any(not ref["resolved"] for ref in refs)
            or len(titles) != sum(kind == "src" for kind, _ in children)):
        return []
    if all("at" not in ref for ref in refs):
        return [None]
    return [ref.get("at") for ref in refs] if len(titles) == 1 else []


def cited_paths(documents, markers, reports, *, keep_all=False):
    """Match message numbers only within the exact version reached by the walk."""
    paths = {}
    complete = True
    for group in documents:
        source = group["source"]
        target = (source["vault"], source["note"])
        if target not in reports:
            continue
        rows = reports[target]
        if not rows or group["versions"] != [rows[0]["loc"]["checksum"]]:
            # A changed source cannot supply intermediate copy links either.
            reports[target] = []
            complete = False
            continue
        messages = {"m" + str(i): row for i, row in enumerate(rows, 1)}
        for path in group["paths"]:
            refs = markers[json.dumps(path[-2]["loc"], sort_keys=True)]
            if not refs:
                complete = False
                continue
            for marker in dict.fromkeys(refs):
                if marker is not None and marker not in messages:
                    complete = False
                    continue
                if marker is not None and None in refs:
                    continue  # Already selected by the whole-document citation.
                for row in rows if marker is None else [messages[marker]]:
                    loc = row["loc"]
                    identity = json.dumps(loc, sort_keys=True)
                    step = dict(via="src", loc=loc, report=row["record"]["report"])
                    if keep_all:
                        paths.setdefault(identity, []).append(path[:-1] + [step])
                    elif identity not in paths or len(path) < len(paths[identity]):
                        paths[identity] = path[:-1] + [step]
    return paths, complete


def catalog(server, reports, runs):
    receipts, complete = reproduction.collect(server, runs, True)
    sources = {}
    for target in sorted(set(map(tuple, reports))):
        rows, ok = reproduction.collect(server, [target], False)
        sources[target] = rows
        complete &= ok
    return receipts, sources, complete


def chain(row, by_id, receipt):
    """Only call for a resolved row, whose copy chain is unambiguous and acyclic."""
    while "copy_of" in row["record"]:
        parent = row["record"]["copy_of"]
        row = by_id[parent][0]
        yield dict(via="copy_of", loc=row["loc"], report=parent)
    yield dict(via="run", loc=receipt["loc"])


def inspect(server, origins, markers, reports, runs):
    documents = [g for g in origins if "note" in g["source"]]
    for group in documents:
        group["shortest_path"] = min(group["paths"], key=len)

    receipts, sources, complete = catalog(server, reports, runs)
    paths, matched = cited_paths(documents, markers, sources)
    rows = [row for source in sources.values() for row in source]
    executions, comparisons, unknown = [], [], []
    for claim, group in reproduction.group(receipts, rows).items():
        # The checker resolves copy chains and conflicts within this claim. Only
        # cited reports start paths. Unmentioned jobs must not affect a comparison.
        by_id = reproduction.index(group["reports"], "report")
        reached, shortest, disagreements = {}, {}, {}
        for row in group["reports"]:
            path = paths.get(json.dumps(row["loc"], sort_keys=True))
            if not path:
                continue
            name = row["record"]["report"]
            run = row["execution"]
            if run is None:
                unknown.append(dict(claim=claim, report=name, reason=row["reason"], path=path))
                continue
            reached.setdefault(run, set()).add(name)
            if not row["agrees_with_run"]:
                disagreements.setdefault(run, {})[name] = row["record"]["result"]
            receipt = group["receipts"][run][0]
            path = path + list(chain(row, by_id, receipt))
            if run not in shortest or len(path) < len(shortest[run]):
                shortest[run] = path

        measurements = {}
        for run, mentions in sorted(reached.items()):
            measurements[run] = group["receipts"][run][0]["record"]
            executions.append(dict(claim=claim, run=run, result=measurements[run]["result"],
                                   disagreements=disagreements.get(run, {}),
                                   reports=sorted(mentions), path=shortest[run]))
        for comparison in reproduction.comparisons(measurements, group["receipts"]):
            comparisons.append(dict(claim=claim, **comparison))

    return dict(document_count=len(documents), execution_count=len(executions),
                inputs_complete=complete and matched and bool(paths),
                executions=executions, comparisons=comparisons, unknown=unknown)
