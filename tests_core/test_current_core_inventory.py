import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp
import unittest


ROOT = Path(__file__).resolve().parents[1]
INVENTORY = Path("docs/operations/CURRENT_CORE_TEST_INVENTORY.json")
PREFIX = "test_fixture.Cases."
PASS_ID = PREFIX + "test_pass"
PASS_SOURCE = "class Cases(unittest.TestCase):\n    def test_pass(self): pass\n"


class CurrentCoreInventoryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.source = self.directory / "source"
        for directory in ("scripts", "tests_core", "adp", INVENTORY.parent):
            (self.source / directory).mkdir(parents=True, exist_ok=True)
        for name in ("qualify_m7.py", "qualification_support.py"):
            shutil.copyfile(ROOT / "scripts" / name, self.source / "scripts" / name)
        (self.source / "adp/__init__.py").touch()
        self.git("init", "--quiet")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", *args],
                       cwd=self.source, check=True, capture_output=True)

    def commit(self, source, manifest):
        (self.source / "tests_core/test_fixture.py").write_text("import unittest\n" + source)
        (self.source / INVENTORY).write_text(manifest)
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "Test inventory fixture")

    def qualify(self, *selectors):
        self.evidence = Path(mkdtemp(dir=self.directory))
        selection = [operand for case in selectors for operand in ("--test", case)]
        return subprocess.run([sys.executable, "-B", "scripts/qualify_m7.py", "--inventory", str(INVENTORY),
                               "--evidence-dir", str(self.evidence), *selection],
                              cwd=self.source, capture_output=True, text=True, timeout=30)

    def assert_refused(self, message, *selectors):
        result = self.qualify(*selectors)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(message, result.stderr)
        self.assertEqual(list(self.evidence.iterdir()), [])

    def test_list_and_id_size_boundaries_with_exact_selection(self):
        longest = "test_" + "x" * (512 - len(PREFIX) - len("test_"))
        limit = 1082
        methods = [longest, *(f"test_case_{index}" for index in range(limit - 1))]
        source = "class Cases(unittest.TestCase):\n" + "".join(f"    def {name}(self): pass\n" for name in methods)
        ids = [PREFIX + name for name in methods]
        self.commit(source, json.dumps(ids))

        result = self.qualify(ids[0])
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = json.loads((self.evidence / "suite.json").read_text())
        self.assertEqual(evidence["original_denominator"], limit)
        self.assertEqual(evidence["selected"]["tests"], {ids[0]: "PASS"})
        self.assertEqual(evidence["counts"]["NOTRUN"], limit - 1)
        for selection in ((ids[0], ids[0]), (PREFIX + "test_unknown",)):
            self.assert_refused("Use unique exact current inventory IDs", *selection)

        with self.subTest(bound="list"):
            self.commit(source, json.dumps([*ids, PREFIX + "test_overflow"]))
            self.assert_refused("Invalid, duplicate or overlapping current inventory")
        with self.subTest(bound="ID"):
            self.commit(source, json.dumps([ids[0] + "x", *ids[1:]]))
            self.assert_refused("Invalid, duplicate or overlapping current inventory")

    def test_malformed_empty_and_duplicate_manifests_are_refused(self):
        for bad in ({}, [], [7], [""], ["nul\0id"], [PASS_ID, PASS_ID]):
            with self.subTest(manifest=bad):
                self.commit(PASS_SOURCE, json.dumps(bad))
                self.assert_refused("Invalid, duplicate or overlapping current inventory")
        self.commit(PASS_SOURCE, "[")
        self.assert_refused("JSONDecodeError")

    def test_discovery_drift_duplicate_empty_and_failed_import_are_refused(self):
        controls = (
            (PASS_SOURCE + "    def test_unreviewed(self): pass\n", [PASS_ID], "denominator changed"),
            (PASS_SOURCE, [PASS_ID, PREFIX + "test_removed"], "denominator changed"),
            (PASS_SOURCE + "Alias = Cases\n", [PASS_ID], "duplicate test IDs"),
            ("", [PASS_ID], "discovery is empty"),
            ("raise ImportError('fixture module failed to import')\n",
             ["unittest.loader._FailedTest.test_fixture"], "fixture module failed to import"),
        )
        for source, manifest, message in controls:
            with self.subTest(message=message):
                self.commit(source, json.dumps(manifest))
                self.assert_refused(message)

    def test_failing_method_and_fixture_error_keep_actual_outcomes(self):
        fail_id = PREFIX + "test_fail"
        blocked_id = "test_fixture.BrokenSetup.test_blocked"
        source = PASS_SOURCE + """
    def test_fail(self): self.fail("deliberate method failure")

class BrokenSetup(unittest.TestCase):
    @classmethod
    def setUpClass(cls): raise RuntimeError("deliberate fixture error")

    def test_blocked(self): pass
"""
        self.commit(source, json.dumps([PASS_ID, fail_id, blocked_id]))
        selected = self.qualify(fail_id)
        self.assertEqual(selected.returncode, 1, selected.stderr)
        evidence = json.loads((self.evidence / "suite.json").read_text())
        self.assertEqual(evidence["selected"]["tests"], {fail_id: "FAIL"})
        self.assertEqual(evidence["fixtures"], [])

        full = self.qualify()
        self.assertEqual(full.returncode, 1, full.stderr)
        evidence = json.loads((self.evidence / "suite.json").read_text())
        self.assertEqual(evidence["tests"], {PASS_ID: "PASS", fail_id: "FAIL", blocked_id: "NOTRUN"})
        self.assertEqual(evidence["fixtures"], [
            {"phase": "setUpClass", "scope": "test_fixture.BrokenSetup", "status": "ERROR", "error_type": "RuntimeError"},
        ])
