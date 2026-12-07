"""Bounded native caller contracts; no installed candidate or live nested Codex."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
import json

from scripts import install_adp as installer
from adp.codex_runtime import CodexExecRuntime


class SessionVerificationTests(unittest.TestCase):
    def test_exact_generation_enabled_skill_identity_is_required(self):
        with tempfile.TemporaryDirectory() as root:
            codex=installer.Codex('/unused',Path(root)/'codex',Path(root))
            generation='adp-managed-'+'1'*32
            path=codex.home/'plugins/cache'/generation/'adp-codex/0.1.0'/installer.SKILL
            handoff={'name':'adp-codex','path':str(path),'pluginId':'adp-codex@'+generation,'enabled':True}
            for fields,expected in (({},True),({'enabled':False},False),({'path':str(path)+'-changed'},False),
                    ({'pluginId':'adp-codex@another-generation'},False)):
                with patch.object(codex,'skills',return_value=[{**handoff,**fields}]) as observed:
                    self.assertEqual(codex.discovered(generation,'0.1.0'),expected)
                    observed.assert_called_once_with()

    def test_missing_initialize_and_skill_response_keep_distinct_bounded_phase(self):
        for phase,times in (('initialize',[0,26]),('skills/list',[0,0,1,2,28])):
            with tempfile.TemporaryDirectory() as root:
                codex=installer.Codex('/unused',Path(root)/'codex',Path(root))
                process=Mock();process.wait.return_value=0
                with patch.object(installer.subprocess,'Popen') as launch,patch.object(installer.selectors,'DefaultSelector'),\
                        patch.object(installer.time,'monotonic',side_effect=times),\
                        patch.object(installer.os,'read',return_value=b'{"id":1,"result":{}}\n'):
                    launch.return_value.__enter__.return_value=process
                    with self.assertRaisesRegex(installer.Refusal,'timed out during '+phase):codex.skills()
                    launch.assert_called_once()
                    process.wait.assert_called_once_with(timeout=2)

    def test_runtime_support_is_separate_and_reconnect_observes_again(self):
        with tempfile.TemporaryDirectory() as root:
            runtime=CodexExecRuntime(Path(root)/'runtime',executable='/unused')
            responses=[b'codex-cli 0.1',b'--json --output-schema --ephemeral --ignore-user-config --sandbox',b'SUBREAPER_OK']
            with patch('adp.codex_runtime.subprocess.check_output',side_effect=responses) as observe:
                self.assertTrue(runtime.capabilities().independent_contexts)
                self.assertTrue(runtime.capabilities().independent_contexts)
                self.assertEqual([c.kwargs['timeout'] for c in observe.call_args_list],[10,10,5])
            cold=CodexExecRuntime(Path(root)/'runtime',executable='/unused')
            with patch('adp.codex_runtime.subprocess.check_output',side_effect=[b'codex-cli 0.2',b'unsupported']) as observe:
                self.assertFalse(cold.capabilities().independent_contexts)
                self.assertEqual(observe.call_count,2)

    def test_initialize_eof_retains_its_phase_without_retry(self):
        with tempfile.TemporaryDirectory() as root:
            codex=installer.Codex('/unused',Path(root)/'codex',Path(root))
            process=Mock();process.wait.return_value=0
            with patch.object(installer.subprocess,'Popen') as launch,patch.object(installer.selectors,'DefaultSelector'),\
                    patch.object(installer.time,'monotonic',return_value=0),patch.object(installer.os,'read',return_value=b''):
                launch.return_value.__enter__.return_value=process
                with self.assertRaisesRegex(installer.Refusal,'response bound during initialize'):codex.skills()
                launch.assert_called_once()
                process.wait.assert_called_once_with(timeout=2)

    def test_unsupported_skill_result_shape_retains_its_phase(self):
        for result in (None,[],{}, {'data':[None]}, {'data':[{'cwd':'/unused','skills':None}]}):
            with tempfile.TemporaryDirectory() as root:
                codex=installer.Codex('/unused',Path(root)/'codex',Path(root))
                process=Mock();process.wait.return_value=0
                replies=[b'{"id":1,"result":{}}\n',json.dumps({'id':2,'result':result}).encode()+b'\n']
                with patch.object(installer.subprocess,'Popen') as launch,patch.object(installer.selectors,'DefaultSelector'),\
                        patch.object(installer.time,'monotonic',return_value=0),patch.object(installer.os,'read',side_effect=replies):
                    launch.return_value.__enter__.return_value=process
                    with self.assertRaisesRegex(installer.Refusal,'during skills/list'):codex.skills()
                    launch.assert_called_once()
                    process.wait.assert_called_once_with(timeout=2)
