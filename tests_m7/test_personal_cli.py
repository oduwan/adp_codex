"""The CLI and packaged Skill share one explicit personal backend."""
import json

from adp.cli import parser
from adp.personal_cli import run
from personal_fixtures import PersonalFixture
from test_config import snapshot


class PersonalCLITests(PersonalFixture):
    def arguments(self, prefix, action, extra=()):
        return parser().parse_args([*prefix, action, "--repo", str(self.a), "--remote", "forge", *extra])

    def test_managed_and_codex_personal_plan_are_the_same_protocol(self):
        self.enrollment_protocol("personal", "codex")

    def test_direct_personal_apply_echoes_approved_plan_without_offering_it_again(self):
        self.enrollment_protocol("codex", "personal")

    def enrollment_protocol(self, plan_family, apply_family):
        before = snapshot(self.base)
        extra = ("--directory", str(self.directory), "--issue", "1", "--path", "product", "--feature-branch", "work/issue-1")
        plan_args = extra + (("--personal",) if plan_family == "codex" else ())
        apply_args = extra + (("--personal",) if apply_family == "codex" else ())
        direct, status = run(self.arguments((plan_family,), "plan", plan_args), transport=self.transport, clock=lambda: self.now)
        self.assertEqual(status, 0)
        self.assertTrue(direct["controller"]["proposal"])
        # Plan nonces intentionally differ; replay the exact approved token.
        args = self.arguments((apply_family,), "apply", (*apply_args, "--approve", direct["approval"]))
        declined, status = run(args, transport=self.transport, clock=lambda: self.now)
        self.assertEqual(declined["backend"], "PERSONAL")
        self.assertEqual(declined["plan"], direct["plan"])
        self.assertEqual(status, 4)
        self.assertFalse(declined["controller"]["proposal"])
        self.assertEqual(snapshot(self.base), before)
        args.authorize_memory_write = True
        applied, status = run(args, transport=self.transport, clock=lambda: self.now)
        self.assertEqual((applied["status"], status), ("ENROLLED", 0))
        from adp.personal_storage import read_private
        self.assertIsNone(applied["plan"])
        self.assertEqual(applied["approval"], direct["approval"])
        self.assertEqual(applied["result"]["execution"], "NOT_STARTED")
        self.assertEqual((applied["controller"]["proposal"], applied["controller"]["next_step"]),
            (False, "REVIEW_RUN_PREVIEW"))
        self.assertNotIn(applied["approval"], json.dumps((applied["controller"], applied["runtime_diagnostics"])))
        self.assertEqual(read_private(self.directory / "personal.json")["plan"], direct["plan"])
        self.assertEqual(applied["result"]["source"], direct["plan"]["checkout"]["head"])
        status_args = self.arguments(("codex",), "status", ("--personal", "--directory", str(self.directory)))
        before = snapshot(self.base)
        result, status = run(status_args, clock=lambda: self.now)
        self.assertEqual(result["result"]["status"], "ENROLLED")
        self.assertEqual(status, 0)
        self.assertEqual(snapshot(self.base), before)

    def test_signed_personal_mixing_and_missing_scope_refuse_read_only(self):
        before = snapshot(self.base)
        args = self.arguments(("codex",), "plan", ("--personal", "--operator-trust", str(self.base)))
        result, status = run(args, transport=self.transport, clock=lambda: self.now)
        self.assertEqual(status, 4)
        self.assertEqual(result["status"], "BLOCKED")
        args = self.arguments(("personal",), "plan")
        result, status = run(args, transport=self.transport, clock=lambda: self.now)
        self.assertEqual(result["status"], "INPUT_REQUIRED")
        self.assertEqual({q["id"] for q in result["questions"]}, {"issue", "paths"})
        self.assertEqual(snapshot(self.base), before)
