"""Current-format synthetic stopped incident; no legacy protocol bridge."""
from unittest.mock import patch
from accounting_fixtures import AccountingFixture
from adp.codex_runtime import CodexExecRuntime
from adp.execution_types import Capabilities
from adp.personal_enrollment import apply_personal
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import approval


class CurrentAccountingFixture(AccountingFixture):
    def stopped(self):
        plan, original, docs = self.plan()
        self.personal = apply_personal(plan, original, docs, approved=approval(plan), authorized=True,
            transport=self.transport, ci_transport=self.native, clock=lambda:self.now)
        self.runtime = CodexExecRuntime(self.personal.state/'runtime')
        self.requests = []
        self.c = PersonalCoordinator(self.personal, self.transport, self.native, runtime=self.runtime, clock=lambda:self.now)
        caps = Capabilities('codex-exec',self.runtime.host,'SYNTHETIC_NOT_GENUINE_RUNTIME',True,True,True,True,1)
        patch.object(self.runtime,'capabilities',return_value=caps).start()
        patch.object(self.runtime,'dispatch',side_effect=self.dispatch).start()
        self.c.initialize_run()
        original = self.c.workers.execute('original',self.c.context('original'),self.a)
        run = self.c.record();run.update(original_review=original['request']['id'],phase='FEATURE');self.c.save(run)
        self.c.prepare_feature()
        with patch.object(self.c.workers,'finish',side_effect=OSError('Synthetic stopped-before-accounting interruption')):
            with self.assertRaises(OSError):self.c.workers.execute('develop',self.c.context('develop'),self.personal.feature)
        self.row = next(r for r in self.c.workers.records() if r['purpose']=='develop')
        return self.row
