"""Single active current-core qualifier; historical M7 evidence stays source-pinned."""
from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path
import subprocess
import sys
import unittest

from qualification_support import HonestResult, STATUSES, accounting, private_directory, private_file, sha256, test_ids, write_evidence

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CURRENT = "docs/operations/CURRENT_CORE_TEST_INVENTORY.json"
MAX_CURRENT_CASES = 1024
MAX_TEST_ID_LENGTH = 512


def fixture_event(test, status, error_type):
    if not isinstance(test, unittest.suite._ErrorHolder):
        return None
    identifier = test.id()
    phase, separator, scope = identifier.partition(" (")
    if separator and scope.endswith(")") and phase in ("setUpClass", "tearDownClass", "setUpModule", "tearDownModule"):
        return {"phase": phase, "scope": scope[:-1][:512], "status": status, "error_type": error_type}
    return None


class M7Result(HonestResult):
    """Fixture lifecycle errors are evidence, never invented method IDs."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fixture_events = []

    def addError(self, test, error):
        event = fixture_event(test, "ERROR", error[0].__name__)
        if event is None:
            return super().addError(test, error)
        unittest.TextTestResult.addError(self, test, error)
        self.fixture_events.append(event)

    def addSkip(self, test, reason):
        event = fixture_event(test, "SKIP", "SkipTest")
        if event is None:
            return super().addSkip(test, reason)
        unittest.TextTestResult.addSkip(self, test, reason)
        self.fixture_events.append(event)


def summarize(inventory, result):
    summary = accounting(inventory, result.observations)
    summary["fixtures"] = result.fixture_events
    summary["fixture_counts"] = {status: sum(row["status"] == status for row in result.fixture_events) for status in STATUSES}
    if result.fixture_events:
        summary["status"] = "FAIL"
    return summary


def discover_current() -> tuple[list[str], unittest.TestSuite]:
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests_core"))
    if loader.errors:
        raise ValueError("Current core discovery failed:\n" + "\n".join(loader.errors))
    actual = sorted(test_ids(suite))
    if not actual:
        raise ValueError("Current core discovery is empty")
    if len(actual) != len(set(actual)):
        raise ValueError("Current core discovery contains duplicate test IDs")
    return actual, suite


def preflight(paths):
    """Validate source seals and exact method IDs; never run the inventory."""
    require_clean = subprocess.check_output(["git", "-C", str(ROOT), "status", "--porcelain"])
    if require_clean:
        raise ValueError("Qualify clean committed source")
    source = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    if [path.resolve() for path in paths] != [(ROOT / CURRENT).resolve()]:
        raise ValueError("Use the exact current core inventory; historical inventories are superseded, never resealed")
    inventories, inventory = {}, []
    for path in paths:
        resolved = path.resolve()
        if path.is_symlink() or not resolved.is_relative_to(ROOT / "docs/operations"):
            raise ValueError("Use committed operation inventories inside source")
        relative = resolved.relative_to(ROOT).as_posix()
        subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "--error-unmatch", relative], stderr=subprocess.DEVNULL)
        cases = json.loads(resolved.read_text())
        if (type(cases) is not list or not 1 <= len(cases) <= MAX_CURRENT_CASES
                or any(type(case) is not str or not 1 <= len(case) <= MAX_TEST_ID_LENGTH or "\0" in case for case in cases)
                or len(cases) != len(set(cases)) or set(cases) & set(inventory) or relative in inventories):
            raise ValueError("Invalid, duplicate or overlapping current inventory")
        inventories[relative] = cases
        inventory.extend(cases)
    actual, suite = discover_current()
    if len(inventory) != len(set(inventory)) or sorted(inventory) != actual:
        raise ValueError("Current core test denominator changed")
    return source, inventories, actual, suite


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", type=Path, nargs="+", required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--test", action="append", default=[], help="Exact affected current-inventory ID; other methods remain NOTRUN")
    args = parser.parse_args()
    source, inventories, actual, suite = preflight(args.inventory)
    if args.test:
        if len(args.test) != len(set(args.test)) or not set(args.test) <= set(actual):
            raise ValueError("Use unique exact current inventory IDs")
        suite = unittest.TestLoader().loadTestsFromNames(args.test)
        if sorted(test_ids(suite)) != sorted(args.test):
            raise ValueError("Selected current methods did not load exactly")
    directory = private_directory(args.evidence_dir, ROOT)
    with private_file(directory / "unittest.log", "w") as output:
        result = unittest.TextTestRunner(stream=output, verbosity=2, failfast=False, resultclass=M7Result).run(suite)
    summary = summarize(actual, result)
    selected = args.test or actual
    summary["selected"] = accounting(selected, {case: status for case, status in result.observations.items() if case in selected})
    summary.update(source=source, python=platform.python_version(), qualification_scope="CURRENT_FORMAT_FOCUSED",
        selected_tests=args.test or actual,
        engine_tree=subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD:adp"], text=True).strip(),
        inventories={name: {"sha256": sha256(ROOT / name),
            **{key: value for key, value in accounting(cases, {case: result.observations[case] for case in cases if case in result.observations}).items() if key != "tests"}}
            for name, cases in inventories.items()}, log_sha256=sha256(directory / "unittest.log"),
        public_release="NOT_AUTHORIZED")
    digest = write_evidence(directory / "suite.json", summary)
    print(json.dumps({k: summary[k] for k in ("source", "python", "status", "original_denominator", "counts", "fixture_counts", "fixtures", "qualification_scope")}, sort_keys=True))
    print("evidence_sha256=" + digest)
    for case, status in summary["tests"].items():
        print(json.dumps({"test": case, "status": status}, sort_keys=True))
    return 0 if summary["selected"]["status"] == "PASS" and not summary["fixtures"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
