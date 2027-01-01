# Explore Exograph

Start with the [development graph](https://exograph.ai/atlas/#pr-1555).
Select the change that retired SQLite and follow the files it shares with
earlier changes. To try the same idea with your own project, see
[Use Exograph while you build Exograph](dev-memory/README.md).

## Three experiments you can run offline

From the repository root, with Python 3.9 or later. These use recorded
examples and need no AI account or running server.

### Which answer is current?

```sh
python3 examples/current-answer/current_answer.py --replay "support rota" --on 2026-12-10
```

The best text match says Tuesday. The correction says Thursday and never
mentions the rota. [See how the client follows the link](current-answer/README.md).

### Why did two people reach different conclusions?

```sh
(cd examples/answer-difference && python3 -I compare.py left.json right.json)
```

Two callers used different revisions of an inspection record.
[Compare the evidence behind their answers](answer-difference/README.md).

### What does the next assistant see?

```sh
python3 docs/contributing/client.py
```

Read the two lines of the original handoff, including their authors, sources
and the correction link. [Try a first contribution](../docs/contributing/README.md).

## Where to go next

| Goal | Starting point |
| --- | --- |
| Keep evidence alongside code | [Development memory](dev-memory/README.md) |
| Move existing material into a vault | [Import](import/) |
| Explore team workflows | [Hosted team](hosted-team/) |
| Investigate retrieval mistakes | [Decision recall](decision-recall/) |

These directories include experiments and evaluation clients. For the tools
available in the released server, see the [eight MCP tools](../docs/GUIDE.md#the-eight-tools).
