"""Read one MSC Nastran F06 and report log evidence as JSON."""

import argparse
import json
import re
from pathlib import Path

# Optional printer carriage control and asterisks. Anchor to avoid matching
# phrases in echoed input, titles and explanations.
_PREFIX = r"^\s*(?:[01+]\s*)?(?:\*\s*)*"
_FATAL = re.compile(_PREFIX + r"(USER|SYSTEM)\s+FATAL\s+MESSAGE\b", re.I)
_END = re.compile(_PREFIX + r"END\s+OF\s+JOB(?:\s*\*)*\s*$", re.I)
EXIT = {"pass": 0, "fail": 1, "unknown": 2}


def check(lines):
    """Scan to EOF even after an end banner. Keep only the first fatal location."""
    fatal = end = None
    for number, line in enumerate(lines, 1):
        match = _FATAL.match(line)
        if match and fatal is None:
            fatal = {"kind": match.group(1).upper(), "line": number}
        if _END.match(line):
            end = number

    if fatal:
        status, action = "fail", "Inspect the fatal message before post-processing."
    elif end:
        status, action = "pass", "Log check only. Verify results and physics separately."
    else:
        status, action = "unknown", "Check job status and obtain the complete F06."
    return {"status": status, "fatal": fatal, "end_line": end, "action": action}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("f06", type=Path)
    path = parser.parse_args().f06
    try:
        with path.open(encoding="utf-8-sig", errors="replace") as stream:
            result = check(stream)
    except OSError:
        result = {"status": "unknown", "fatal": None, "end_line": None,
                  "action": "Check file availability and read permissions."}
    print(json.dumps(result))
    return EXIT[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
