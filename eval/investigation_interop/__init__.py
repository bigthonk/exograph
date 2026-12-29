"""Standalone conformance suite for the Exograph/Factory v1 investigation exchange."""

from .adapters import (
    adapt_exograph_export,
    adapt_factory_export,
    build_compatibility_report,
)
from .conformance import (
    AttemptRecord,
    Receipt,
    check_exchange,
    parse_standalone_receipt,
)
from .schema import (
    canonical_json,
    load_json_file,
    parse_json_bytes,
    sha256_bytes,
    sha256_canonical,
    validate_request,
    validate_result,
)

__all__ = [
    "AttemptRecord",
    "Receipt",
    "adapt_exograph_export",
    "adapt_factory_export",
    "build_compatibility_report",
    "canonical_json",
    "check_exchange",
    "load_json_file",
    "parse_json_bytes",
    "parse_standalone_receipt",
    "sha256_bytes",
    "sha256_canonical",
    "validate_request",
    "validate_result",
]
