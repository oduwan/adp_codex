"""Synthetic startup, exact deadlines and retained unknown-stop controls."""
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from adp import execution_supervisor, network_http
from adp.errors import ADPError
from adp.execution_ports import UnconfirmedValidation, supervised_validation
from adp.network_git import GitHubCAS, GitHubTarget
from adp.runtime_limits import (RuntimeLimits, RuntimeSettings, bind_consent,
    load_runtime_limits, operation_scope, request_allowance)


class NetworkStartupTests(unittest.TestCase):
    def test_sixty_seconds_is_explicit_and_old_consent_still_tightens(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'limits.json'
            path.write_text(json.dumps({'request_timeout_seconds': 60,
                'operation_timeout_seconds': 300, 'request_limit': 128}))
            path.chmod(0o600)
            settings = load_runtime_limits(path)
            self.assertEqual(settings.limits.values(), {'request_timeout_seconds': 60,
                'operation_timeout_seconds': 300, 'request_limit': 128})
            self.assertEqual(settings.diagnostics, ())
        self.assertEqual(request_allowance(60), 60)
        with self.assertRaises(ValueError):
            request_allowance(61)
        old = {'runtime_limits': {'request_timeout_seconds': 10,
            'operation_timeout_seconds': 300, 'request_limit': 128}, 'expires_at': 2000}
        original = deepcopy(old)
        with operation_scope(settings) as budget:
            bind_consent(old, 1000)
            self.assertEqual(budget.request_seconds, 10)
            self.assertEqual(budget.maximum_calls, 128)
        self.assertEqual(old, original)
        from adp.network_http_child import validate_request
        from adp.personal_network_child import validate_personal
        from adp.personal_product_child import validate_product
        for validator, path in ((validate_request, '/repos/owned/project/git/commits/' + 'a' * 40),
                (validate_personal, '/user'), (validate_product, '/repos/owned/project')):
            validator('GET', path, None, 60)
            with self.assertRaises(ValueError):
                validator('GET', path, None, 61)

    def test_cancel_during_supervisor_startup_has_bound_stop_and_no_child(self):
        """A live supervisor receives cancellation during bootstrap without launching HTTP."""
        captured = {}
        real_context = supervised_validation
        with tempfile.TemporaryDirectory(prefix='adp-short-startup-test-') as root:
            marker = Path(root) / 'child-started'
            child = (sys.executable, '-I', '-B', '-c',
                'from pathlib import Path; Path(' + repr(str(marker)) + ').write_text("started")')

            @contextmanager
            def delayed(argv, seconds, *, monotonic_deadline=None):
                with real_context(argv, seconds, monotonic_deadline=monotonic_deadline) as (command, path, subject):
                    # Deterministically delay interpreter bootstrap, before the
                    # supervisor can install its cancellation handlers.
                    bootstrap = ('import runpy,time,sys; time.sleep(1.5); '
                        'sys.argv=["supervisor",*sys.argv[1:]]; runpy.run_path('
                        + repr(execution_supervisor.__file__) + ',run_name="__main__")')
                    command = (command[0], '-I', '-B', '-c', bootstrap, *command[2:])
                    try:
                        yield command, path, subject
                    finally:
                        captured['receipt'] = json.loads(path.read_text()) if path.exists() else None
                        captured['subject'] = subject

            original_mask = signal.pthread_sigmask(signal.SIG_BLOCK, set())
            with patch.object(network_http, 'supervised_validation', delayed), \
                    patch.object(network_http, '_child_argv', return_value=child), \
                    self.assertRaises(network_http.NetworkTransportError) as refused:
                network_http.supervised_output(b'', 0.5)
            self.assertEqual(refused.exception.reason, 'REQUEST_DEADLINE_EXHAUSTED')
            self.assertEqual(signal.pthread_sigmask(signal.SIG_BLOCK, set()), original_mask)
            receipt = captured['receipt']
            self.assertEqual((receipt['status'], receipt['stopped'], receipt['cli_exit']),
                ('CANCELLED', True, None))
            self.assertEqual(receipt['request_digest'], captured['subject'])
            self.assertFalse(Path('/proc', str(receipt['pid'])).exists())
            self.assertFalse(marker.exists(), 'Cancelled bootstrap must not launch its child')

    def test_parent_signal_mask_is_restored_when_launch_fails(self):
        original_mask = signal.pthread_sigmask(signal.SIG_BLOCK, set())
        with patch.object(network_http.subprocess, 'Popen', side_effect=OSError('synthetic launch failure')), \
                self.assertRaises(network_http.NetworkTransportError) as refused:
            network_http.supervised_output(b'', 1)
        self.assertEqual(refused.exception.reason, 'TRANSPORT_LAUNCH_FAILED')
        self.assertEqual(signal.pthread_sigmask(signal.SIG_BLOCK, set()), original_mask)

    def test_expired_post_launch_deadline_cannot_claim_an_unconfirmed_stop(self):
        from adp.runtime_limits import BudgetRefusal
        from types import SimpleNamespace
        import shutil
        refused = BudgetRefusal('REQUEST_DEADLINE_EXHAUSTED', 'Synthetic original deadline')
        process = SimpleNamespace(pid=999999999, poll=lambda: 0)
        def unknown(process, path, subject):
            raise UnconfirmedValidation('validation:' + subject, str(path.parent))
        with patch.object(network_http.subprocess, 'Popen', return_value=process), \
                patch.object(network_http, 'request_remaining', side_effect=(1, refused)), \
                patch.object(network_http, '_stop', side_effect=unknown) as stop, \
                self.assertRaises(UnconfirmedValidation) as error:
            network_http.supervised_output(b'', 1)
        stop.assert_called_once()
        self.assertIs(stop.call_args.args[0], process)
        self.assertIsNot(getattr(refused, 'transport_stopped', None), True)
        self.assertTrue(Path(error.exception.artifact_path).is_dir())
        # This control substituted Popen: no OS process or request ever existed.
        shutil.rmtree(error.exception.artifact_path)

    def test_unknown_stop_marker_is_immutable_and_blocks_another_transport(self):
        class Transport:
            def __init__(self):
                self.runtime_settings = RuntimeSettings()
                self.calls = 0
            def bind_repository(self, *args):
                pass
            def request(self, *args, **kwargs):
                self.calls += 1
                raise UnconfirmedValidation('validation:synthetic', '/synthetic-retained')

        with tempfile.TemporaryDirectory(prefix='adp-network-hazard-test-') as root:
            target = GitHubTarget('synthetic', 'R_synthetic', 17, 'owned', 'synthetic', 'work/task')
            first = Transport()
            service = GitHubCAS(target, first)
            service.bind_control(Path(root))
            with self.assertRaises(ADPError):
                service.request('GET', '/user')
            marker = service._hazard_path()
            retained = marker.read_bytes()
            second = Transport()
            second.runtime_settings = RuntimeSettings(RuntimeLimits(60, 300, 128))
            restarted = GitHubCAS(target, second)
            restarted.bind_control(Path(root))
            with self.assertRaises(ADPError) as refused:
                restarted.request('GET', '/user')
            self.assertEqual(refused.exception.reason, 'TRANSPORT_STOP_UNCONFIRMED')
            self.assertEqual((first.calls, second.calls), (1, 0))
            self.assertEqual(marker.read_bytes(), retained)

    def test_local_durability_time_is_measured_without_renewing_the_request(self):
        class Transport:
            runtime_settings = RuntimeSettings(RuntimeLimits(60, 300, 128))
            calls = 0
            def bind_repository(self, *args):
                pass
            def request(self, *args, **kwargs):
                self.calls += 1
                raise AssertionError('No transport may start after local setup exhausts its request')

        clock = [1000.0]
        def delayed_fsync(descriptor):
            clock[0] += 31

        with tempfile.TemporaryDirectory(prefix='adp-local-boundary-test-') as root:
            transport = Transport()
            target = GitHubTarget('synthetic', 'R_synthetic', 17, 'owned', 'synthetic', 'work/task')
            service = GitHubCAS(target, transport)
            service.bind_control(Path(root))
            with patch('time.monotonic', side_effect=lambda: clock[0]), \
                    patch('adp.network_git.os.fsync', side_effect=delayed_fsync), \
                    self.assertRaises(ADPError) as refused:
                service.request('GET', '/user')
            self.assertEqual(refused.exception.reason, 'REQUEST_DEADLINE_EXHAUSTED')
            self.assertEqual(transport.calls, 0)
            self.assertFalse(service.unconfirmed_contexts())
            measured = service.measurements[-1]
            self.assertEqual(measured['work']['network.stop_boundary'], {'calls': 1, 'seconds': 62})
            self.assertEqual(measured['request_timeout_seconds'], 60)


if __name__ == '__main__':
    unittest.main()
