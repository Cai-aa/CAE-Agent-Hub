"""Closed set of error codes. Every failure leaving the kernel is a PeriError with one of these codes."""
from __future__ import annotations

CODES = frozenset({
    "SPEC_SCHEMA", "SPEC_NOT_DRAFT", "CONTRACT_UNREADABLE", "CONTRACT_MISSING", "CONTRACT_CHANGED", "QUESTION_UNKNOWN", "QUESTION_NOT_APPLICABLE", "QUESTION_OUTPUT", "RUN_OUTPUT",
         "SPEC_NOT_FROZEN", "SPEC_UNKNOWN_PROTECTED", "SPEC_BAD_PATH",
    "PROFILE_UNSUPPORTED", "COMPILE_FAILED", "CHECK_FAILED", "SNAPSHOT_MISMATCH", "RUN_NOT_FOUND",
    "RUN_FAILED", "RUN_NAN", "RUN_INCOMPLETE", "OUTPUT_HASH_MISMATCH", "VERIFY_NOT_READY",
    "REPAIR_PROTECTED_DIFF", "USAGE",
    "SPEC_PROVENANCE", "SPEC_CONFIRM_MISMATCH", "REC_NOT_FOUND", "REPAIR_NOT_ALLOWED", "REPAIR_ASK_USER",
    "REPAIR_OUT_OF_SCOPE", "REPAIR_BUDGET_EXHAUSTED", "KB_EMPTY",
})


class PeriError(Exception):
    """code is CODE or CODE:qualifier (CHECK_FAILED:R-BC-02, RUN_FAILED:E3)."""

    def __init__(self, code: str, message: str = "", **data):
        base = code.split(":", 1)[0]
        if base not in CODES:
            raise ValueError(f"unregistered error code {code!r}")
        super().__init__(f"{code}: {message}" if message else code)
        self.code, self.message, self.data = code, message, data
