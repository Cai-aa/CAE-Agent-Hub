"""CLI entrypoint for lsdyna-evidence-check."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import NoReturn, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from evidence import (  # noqa: E402
    DEFAULT_MAX_FILE_BYTES,
    DEFAULT_MAX_TOTAL_BYTES,
    Outcome,
    build_result,
    dumps_canonical,
    make_check,
    make_evidence,
    sanitize_text,
)
from job_log import check_job  # noqa: E402
from results import SpecValidationError, check_results, load_spec  # noqa: E402


def _emit_cli_error(message: str, *, command: str = "job") -> NoReturn:
    payload = build_result(
        command=command,
        workflow_stage="cli_argument_validation",
        overall_status=Outcome.UNKNOWN.value,
        solver_status=Outcome.NOT_RUN.value,
        exit_code=2,
        checked_files=[],
        checks=[
            make_check(
                "cli_arguments",
                Outcome.FAIL.value,
                expected="valid CLI arguments and existing run-dir",
                actual="invalid_arguments",
                reason=sanitize_text(message),
                evidence=[make_evidence("cli_argument_error", actual_value="EXIT_2")],
            )
        ],
        warnings=[],
        result_inventory=[],
    )
    sys.stdout.write(dumps_canonical(payload))
    raise SystemExit(2)


class _JsonArgumentParser(argparse.ArgumentParser):
    _active_command: str = "job"

    def error(self, message: str) -> NoReturn:
        _emit_cli_error(message, command=self._active_command)


def _positive_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Expected positive integer, got {raw!r}.") from exc
    if value < 1:
        raise argparse.ArgumentTypeError(f"Expected positive integer >= 1, got {value}.")
    return value


def _build_parser() -> _JsonArgumentParser:
    parser = _JsonArgumentParser(
        prog="lsdyna-evidence-check",
        description="Read-only offline evidence checker for LS-DYNA job logs.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    job_parser = subparsers.add_parser(
        "job",
        help="Check LS-DYNA job termination logs and expected output presence.",
    )
    job_parser.add_argument(
        "--run-dir",
        required=True,
        help="Path to the LS-DYNA run directory to inspect read-only.",
    )
    job_parser.add_argument(
        "--required-log",
        action="append",
        default=[],
        help="Relative POSIX path inside run-dir for a required log file (repeatable).",
    )
    job_parser.add_argument(
        "--expected-output",
        action="append",
        default=[],
        help="Relative POSIX path inside run-dir for an expected output file (repeatable).",
    )
    job_parser.add_argument(
        "--expected-mpp-ranks",
        type=_positive_int,
        default=None,
        help="Expected MPP rank count N (requires mes0000..mes{N-1}).",
    )
    job_parser.add_argument(
        "--max-file-bytes",
        type=_positive_int,
        default=DEFAULT_MAX_FILE_BYTES,
        help=f"Per-file read budget in bytes (default: {DEFAULT_MAX_FILE_BYTES}).",
    )
    job_parser.add_argument(
        "--max-total-bytes",
        type=_positive_int,
        default=DEFAULT_MAX_TOTAL_BYTES,
        help=f"Cumulative read budget in bytes (default: {DEFAULT_MAX_TOTAL_BYTES}).",
    )
    job_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON output (default behavior).",
    )

    results_parser = subparsers.add_parser(
        "results",
        help="Check LS-DYNA ASCII result files (GLSTAT, NODOUT, BNDOUT) and optional reference CSV.",
    )
    results_parser.add_argument(
        "--run-dir",
        required=True,
        help="Path to the LS-DYNA run directory to inspect read-only.",
    )
    results_parser.add_argument(
        "--spec",
        required=True,
        help="Path to JSON specification declaring explicit units, files, IDs, and thresholds.",
    )
    results_parser.add_argument(
        "--export-csv",
        default=None,
        help="Optional output CSV path for paired force-displacement series.",
    )
    results_parser.add_argument(
        "--max-file-bytes",
        type=_positive_int,
        default=DEFAULT_MAX_FILE_BYTES,
        help=f"Per-file read budget in bytes (default: {DEFAULT_MAX_FILE_BYTES}).",
    )
    results_parser.add_argument(
        "--max-total-bytes",
        type=_positive_int,
        default=DEFAULT_MAX_TOTAL_BYTES,
        help=f"Cumulative read budget in bytes (default: {DEFAULT_MAX_TOTAL_BYTES}).",
    )
    results_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON output (default behavior).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    parser = _build_parser()
    if raw_argv and raw_argv[0] in ("job", "results"):
        _JsonArgumentParser._active_command = raw_argv[0]
    else:
        _JsonArgumentParser._active_command = "job"
    args = parser.parse_args(raw_argv)

    if args.command == "job":
        run_dir = Path(args.run_dir)
        if not run_dir.exists() or not run_dir.is_dir():
            _emit_cli_error("Provided --run-dir does not exist or is not a directory.", command="job")

        result = check_job(
            run_dir,
            required_logs=args.required_log,
            expected_outputs=args.expected_output,
            expected_mpp_ranks=args.expected_mpp_ranks,
            max_file_bytes=args.max_file_bytes,
            max_total_bytes=args.max_total_bytes,
        )
        sys.stdout.write(dumps_canonical(result))
        return int(result["exitCode"])

    if args.command == "results":
        run_dir = Path(args.run_dir)
        if not run_dir.exists() or not run_dir.is_dir():
            _emit_cli_error("Provided --run-dir does not exist or is not a directory.", command="results")

        try:
            spec = load_spec(Path(args.spec))
        except SpecValidationError as exc:
            _emit_cli_error(str(exc), command="results")

        export_path = Path(args.export_csv) if args.export_csv else None
        result = check_results(
            run_dir,
            spec=spec,
            export_csv=export_path,
            max_file_bytes=args.max_file_bytes,
            max_total_bytes=args.max_total_bytes,
        )
        sys.stdout.write(dumps_canonical(result))
        return int(result["exitCode"])

    _emit_cli_error(f"Unsupported command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
