"""Request-local batch evidence reader for Exograph MCP decision checks.

Exports the public API for deduplicating identical visible evidence reads within
a compatible snapshot (no global cache) and evaluating decision checks against
live Exograph MCP sessions.
"""

from .batch_reader import (
    BatchStats,
    DecisionCheckSpec,
    DecisionOutcome,
    DirectEvidenceReader,
    EvidenceRef,
    IdentitySnapshot,
    InstrumentedMcpSession,
    ReadOutcome,
    RequestBatchReader,
    RevisionSnapshot,
    ScopeSpec,
    SessionMetrics,
    SnapshotContext,
    compare_outcomes,
    evaluate_batch,
    evaluate_decision,
    evaluate_separate,
    isolated_subprocess_env,
)

__all__ = [
    "BatchStats",
    "DecisionCheckSpec",
    "DecisionOutcome",
    "DirectEvidenceReader",
    "EvidenceRef",
    "IdentitySnapshot",
    "InstrumentedMcpSession",
    "ReadOutcome",
    "RequestBatchReader",
    "RevisionSnapshot",
    "ScopeSpec",
    "SessionMetrics",
    "SnapshotContext",
    "compare_outcomes",
    "evaluate_batch",
    "evaluate_decision",
    "evaluate_separate",
    "isolated_subprocess_env",
]
