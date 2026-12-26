"""H4 exact effect lineage and required-CI consumers; controlled native fixtures."""
from copy import deepcopy
import time
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_memory import ExecutionJournal, invocation_lock
from adp.personal_product import PersonalProduct
from adp.runtime_limits import current_budget
from test_personal_hotfix_lifecycle import LifecycleCLI
import test_lifecycle_consumers as consumers


def assert_reviewed_steps(case, review, ci_status):
    """The actual resume and CI results carry the next decisions at their own boundaries."""
    command = case.command
    seen = []

    def observe(verb, *extra):
        returned, code = command(verb, *extra)
        controller = returned["controller"]
        if verb == "resume" and returned["status"] == "LOCAL_DRAFT_CODE_REVIEWED":
            result = returned["result"]
            original = {e["operation"]: (e["settlement"], e["observation_status"])
                for e in result["effects"] if e["operation"] in ("PUSH", "PR")}
            case.assertEqual(original, {"PUSH": ("SETTLED", "PRESENT"), "PR": ("SETTLED", "PRESENT")})
            case.assertEqual(len(case.f.all_pulls), 1)
            case.assertEqual(result["permission"]["next_action"], "OBSERVE_CURRENT_ACTION_BOUNDARY")
            case.assertEqual((code, controller["proposal"], controller["next_step"]),
                (0, False, "OBSERVE_CURRENT_ACTION_BOUNDARY"))
            seen.append(verb)
        elif verb == "check-ci":
            case.assertEqual((code, returned["status"], controller["proposal"], controller["next_step"]),
                (0, ci_status, False, "REVIEW_PRODUCT_PREVIEW"))
            if ci_status == "PASS":
                case.assertEqual(controller["stage"], "CI")
            seen.append(verb)
        elif verb == "product-preview":
            case.assertEqual((code, returned["status"], controller["proposal"]),
                (0, "ADVANCE_PROPOSED", True))
            seen.append(verb)
        elif verb == "product-resume":
            case.assertEqual((code, returned["status"], controller["next_step"]),
                (0, "PRODUCT_REVIEWED", "ASSESS_EXACT_MERGE"))
            seen.append(verb)
        return returned, code

    with patch.object(case, "command", observe):
        review()
    case.assertEqual(seen, ["resume", "check-ci", "product-preview", "product-resume"])


class PersonalHotfixEffectTests(LifecycleCLI, unittest.TestCase):
    def test_settled_resume_and_optional_ci_present_their_own_decisions(self):
        assert_reviewed_steps(self, self.reviewed, "NOT_REQUIRED")

    def failed_slot(self,verb,approval,*,operation):
        proof=PersonalProduct.attempt_proof
        def refuse(owner,purpose,subject,payload):
            if purpose=='dispatch-clock':raise ADPError('Controlled pre-dispatch H4 proof failure')
            return proof(owner,purpose,subject,payload)
        options={'PR':('--authorize-pr',),'MERGE':('--authorize-merge','--delegate-merge','--accept-head-atomic-base-observed'),
            'REPORT':('--authorize-report',)}[operation]
        if operation=='PR':options+=('--title',self.title,'--body',self.body)
        with patch.object(PersonalProduct,'attempt_proof',refuse):
            result,code=self.command(verb,'--reviewed',approval,*options,*self.effect)
        self.assertEqual((code,result['status']),(4,'BLOCKED'),(result,self.rejections[-3:]))
        result,code=self.command(verb,'--reviewed',approval,'--reconcile-only','--authorize-memory-write')
        self.assertEqual((code,result['status']),(4,'NETWORK_ATTEMPT_STOPPED'),(result,self.rejections[-3:]))
        self.assertEqual(result['result']['factual_settlement'],'RECORDED')
        self.assertIs(result['result']['operation_succeeded'],False)
        product=self.reopen()
        if operation=='REPORT':
            from adp.personal_report import PersonalReport
            owner=PersonalReport(self.f.c,transport=self.f.http);intent=owner.report_record()
        else:owner=product;intent=product.record()['intents'][-1]
        action=deepcopy(owner.journal.effect_row(intent['action']))
        facts=owner.journal.effect_prior(intent['action'],owner.guard)
        self.assertEqual((facts['dispatch'],facts['stop']),('NOT_DISPATCHED','NOT_STARTED'))
        self.assertIsNone(self.clock()['open'])
        return intent,action

    def ordinal_two(self,operation):
        product=self.reopen()
        if operation=='REPORT':
            from adp.personal_report import PersonalReport
            intent=PersonalReport(self.f.c,transport=self.f.http).report_record()
        else:intent=product.record()['intents'][-1]
        item=product.guard._snapshot(self.f.c.task_id,intent['requirement'])[2]
        self.assertEqual(item['last']['settlement']['lineage']['ordinal'],2)

    def test_stopped_pr_merge_report_continue_original_ordinal_two_after_both_expiries(self):
        f=self.f;p=self.ok('pr-preview','--title',self.title,'--body',self.body,status='PR_PROPOSED')
        original=[];workers=deepcopy(f.c.workers.records())
        # Retain exact original intent, permit and positive nonexecution first.
        intent,action=self.failed_slot('pr-create',p['approval'],operation='PR');original.append((intent,action))
        f.now+=10000;self.reopen();self.current_authority()
        p=self.ok('pr-preview','--title',self.title,'--body',self.body,status='PR_PROPOSED')
        self.ok('pr-create','--reviewed',p['approval'],'--authorize-pr',*self.effect,status='PR_PRESENT')
        self.ordinal_two('PR')
        self.assertEqual(f.c.workers.records(),workers)
        p=self.ok('ci-preview',status='ADVANCE_PROPOSED')
        self.ok('check-ci','--reviewed',p['approval'],'--authorize-execution',status='NOT_REQUIRED')
        p=self.ok('product-preview','--for-operation','review',status='ADVANCE_PROPOSED')
        self.ok('product-resume','--for-operation','review','--reviewed',p['approval'],
            '--authorize-execution',status='PRODUCT_REVIEWED')
        self.reopen();workers=deepcopy(f.c.workers.records());f.all_pulls[0]['draft']=False
        p=self.ok('merge-preview','--delegate-merge',status='MERGE_PROPOSED')
        intent,action=self.failed_slot('merge',p['approval'],operation='MERGE');original.append((intent,action))
        f.now+=10000;self.reopen();self.current_authority(status='WAITING_HUMAN_APPROVAL')
        p=self.ok('merge-preview','--delegate-merge',status='MERGE_PROPOSED')
        self.ok('merge','--reviewed',p['approval'],'--authorize-merge','--delegate-merge',
            '--accept-head-atomic-base-observed',*self.effect,status='MERGED_DELEGATED_VERIFIED')
        self.ordinal_two('MERGE')
        p=self.ok('completion-preview',status='COMPLETION_PROPOSED')
        self.ok('complete','--reviewed',p['approval'],'--authorize-memory-write','--confirm-project-acceptance',
            status='ACCEPTED_COMPLETION')
        p=self.ok('report-preview',status='REPORT_PROPOSED')
        intent,action=self.failed_slot('report',p['approval'],operation='REPORT');original.append((intent,action))
        f.now+=10000;self.reopen()
        # Continuation's transport-free REPORT reader must authenticate the
        # original private approval even when a canonical selector exists.
        from adp.personal_report import PersonalReport
        from adp.personal_storage import read_private
        report=PersonalReport(f.c,transport=f.http);saved=report.report_path.read_bytes()
        tampered=read_private(report.report_path);tampered['approval']='product3.'+'0'*64
        report.save_report(tampered)
        refused,code=self.command('status','--for-operation','resume','--seconds','3600')
        self.assertEqual((code,refused['status']),(4,'BLOCKED'),refused)
        report.report_path.write_bytes(saved);self.current_authority(status='REPORT_PROPOSED')
        p=self.ok('report-preview',status='REPORT_PROPOSED')
        self.ok('report','--reviewed',p['approval'],'--authorize-report',*self.effect,status='REPORTED')
        self.ordinal_two('REPORT')
        product=self.reopen();self.assertEqual(f.c.workers.records(),workers)
        self.assertEqual((len(f.all_pulls),len(f.all_comments)),(1,1))
        self.assertEqual(sum(m=='PUT' for m,_,_ in f.http.effects),1)
        for intent,action in original:
            retained=product.journal.effect_row(intent['action'])
            self.assertEqual(retained,action)
            matches=[a for a in product.journal.inspect()['state']['execution']['actions'].values()
                if a.get('effect',{}).get('logical_step')==action['effect']['logical_step']]
            self.assertEqual(len(matches),2)
            successor=next(a for a in matches if a['effect']['predecessor'] is not None)
            self.assertEqual(successor['effect']['predecessor'],action['effect']['permit']['token'])

    def test_direct_review_preparation_intersects_closed_task_remainder(self):
        self.create_pr();self.current_authority()
        p=self.ok('ci-preview',status='ADVANCE_PROPOSED')
        self.ok('check-ci','--reviewed',p['approval'],'--authorize-execution',status='NOT_REQUIRED')
        product=self.reopen();proposal=product.execution_preview('REVIEW')
        workers=deepcopy(self.f.c.workers.records());at=[time.monotonic()]
        with patch('time.monotonic',side_effect=lambda:at[0]):
            with invocation_lock(self.f.c.memory.control,memory=self.f.c.memory):
                self.f.c.prepare_task_clock();clock=self.clock()
                at[0]=(clock['open']['started_ms']+clock['allowance_ms']-clock['charged_ms']-2000)/1000
                self.f.c.close_task_clock()
            before=deepcopy(self.clock());request=self.f.http.request;reads=[]
            def slow(*args,**kwargs):
                reads.append((kwargs['seconds'],current_budget()))
                self.assertEqual(len(reads),1,'No request after task preparation exhaustion')
                value=request(*args,**kwargs);at[0]+=3
                return value
            with patch.object(self.f.http,'request',slow),patch.object(self.f.runtime,'dispatch',side_effect=AssertionError('No Worker')):
                result,code=self.command('product-resume','--for-operation','review','--reviewed',proposal['approval'],
                    '--authorize-execution')
            self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
            self.assertEqual(len(reads),1);self.assertLessEqual(reads[0][0],2.001)
            self.reopen();self.assertIsNone(self.clock()['open'])
            self.assertEqual(self.clock()['charged_ms'],before['charged_ms']+3000)
            self.assertGreater(self.clock()['charged_ms'],self.clock()['allowance_ms'])
            self.assertEqual(self.f.c.workers.records(),workers)

    def test_initial_private_pr_expiry_preserves_original_first_admission(self):
        f=self.f;p=self.ok('pr-preview','--title',self.title,'--body',self.body,status='PR_PROPOSED')
        with patch.object(ExecutionJournal,'declare_effect',side_effect=OSError('Controlled original private PR gap')):
            failed,code=self.command('pr-create','--reviewed',p['approval'],'--title',self.title,'--body',self.body,
                '--authorize-pr',*self.effect)
        self.assertEqual((code,failed['status']),(4,'BLOCKED'),failed)
        product=self.reopen();original=deepcopy(product.record()['intents'][-1]);workers=deepcopy(f.c.workers.records())
        self.assertNotIn(original['action'],product.journal.inspect()['state']['execution']['actions'])
        f.now+=10000;self.reopen();self.current_authority()
        p=self.ok('pr-preview','--title',self.title,'--body',self.body,status='PR_PROPOSED')
        self.ok('pr-create','--reviewed',p['approval'],'--authorize-pr',*self.effect,status='PR_PRESENT')
        product=self.reopen();intent=product.pr_intent();action=product.journal.effect_row(intent['action'])
        self.assertEqual((intent['view'],intent['approval'],intent['action']),
            (original['view'],original['approval'],original['action']))
        item=product.guard._snapshot(f.c.task_id,intent['requirement'])[2]
        self.assertEqual(item['last']['settlement']['lineage']['ordinal'],1)
        self.assertEqual(f.c.workers.records(),workers);self.assertEqual(len(f.all_pulls),1)

    def test_current_pr_approval_refuses_native_owner_before_admission(self):
        f=self.f;p=self.ok('pr-preview','--title',self.title,'--body',self.body,status='PR_PROPOSED')
        with patch.object(ExecutionJournal,'reserve_effect',side_effect=OSError('Controlled PR declaration/admission gap')):
            failed,code=self.command('pr-create','--reviewed',p['approval'],'--title',self.title,'--body',self.body,
                '--authorize-pr',*self.effect)
        self.assertEqual((code,failed['status']),(4,'BLOCKED'),failed)
        p=self.ok('pr-preview','--title',self.title,'--body',self.body,status='PR_PROPOSED')
        product=self.reopen();intent=product.pr_intent();before=deepcopy(f.c.memory.observation()['state'])
        workers=deepcopy(f.c.workers.records())
        product.service.effect_path(intent['action']).mkdir(parents=True)
        failed,code=self.command('pr-create','--reviewed',p['approval'],'--authorize-pr',*self.effect)
        self.assertEqual((code,failed['status']),(4,'BLOCKED'),failed)
        product=self.reopen();after=f.c.memory.observation()['state']
        self.assertEqual(after['execution']['actions'],before['execution']['actions'])
        self.assertEqual(after['progress_guard'],before['progress_guard'])
        self.assertEqual(f.c.workers.records(),workers);self.assertFalse(f.http.effects)


class RequiredLifecycleTests(LifecycleCLI, unittest.TestCase):
    fixture_type = consumers.CIConsumers

    def reviewed_required(self):
        self.create_pr();self.current_authority()
        p=self.ok('ci-preview','--accept-native-job-records',status='ADVANCE_PROPOSED')
        self.ok('check-ci','--accept-native-job-records','--reviewed',p['approval'],'--authorize-execution',status='PASS')
        p=self.ok('product-preview','--for-operation','review',status='ADVANCE_PROPOSED')
        self.ok('product-resume','--for-operation','review','--reviewed',p['approval'],
            '--authorize-execution',status='PRODUCT_REVIEWED')
        self.reopen()

    def test_required_ci_delegated_merge_delayed_current_window(self):
        assert_reviewed_steps(self, self.reviewed_required, "PASS")
        f=self.f;f.all_pulls[0]['draft']=False
        p=self.ok('merge-preview','--delegate-merge',status='MERGE_PROPOSED')
        workers=deepcopy(f.c.workers.records());f.now+=400;self.reopen()
        self.ok('merge','--reviewed',p['approval'],'--authorize-merge','--delegate-merge',
            '--accept-head-atomic-base-observed',*self.effect,status='MERGED_DELEGATED_VERIFIED')
        self.reopen();self.assertEqual(f.c.workers.records(),workers)
        self.assertEqual(sum(m=='PUT' for m,_,_ in f.http.effects),1);self.assertIsNone(self.clock()['open'])

    def test_composed_delegated_acceptance_refuses_stale_answer_and_late_list(self):
        """Real reconstruction and Track recording must both stop before REPORT or NEXT."""
        from adp.personal_report import PersonalReport
        from adp.personal_product_review import ProductCoordinator
        from adp.personal_track import PersonalTrack

        self.reviewed_required()
        f = self.f
        pull = f.all_pulls[0]
        pull['draft'] = False
        merge = self.ok('merge-preview', '--delegate-merge', status='MERGE_PROPOSED')
        self.ok('merge', '--reviewed', merge['approval'], '--authorize-merge', '--delegate-merge',
            '--accept-head-atomic-base-observed', *self.effect, status='MERGED_DELEGATED_VERIFIED')
        self.reopen()
        track = f.c.track
        identity = next(i for i, original in track.originals.items() if original.issue.number == 1)
        path = track.completion_path(identity)
        approval = self.ok('completion-preview', status='COMPLETION_PROPOSED')['approval']
        complete = ('--allow-operation', 'COMPLETE', '--completion-reviewed', approval,
            '--confirm-project-acceptance', *self.effect)
        choices = (*complete, '--allow-operation', 'REPORT', '--stop-after', 'REPORT')
        question = self.ok('advance-preview', *choices, status='ADVANCE_PROPOSED')
        effects, workers = deepcopy(f.http.effects), deepcopy(f.c.workers.records())
        gates = deepcopy(f.product.record()['gates'])

        def advance():
            result, code = self.command('advance', *choices, '--reviewed', question['approval'], '--authorize-execution')
            self.assertEqual((code, result['status']), (4, 'BLOCKED'))
            return result

        with (patch.object(PersonalReport, 'report_preview', side_effect=AssertionError('Early REPORT')),
              patch.object(ProductCoordinator, 'reserve', side_effect=AssertionError('Early reservation')),
              patch.object(PersonalTrack, 'next_preview', side_effect=AssertionError('Early NEXT')),
              patch.object(PersonalProduct, 'observe_ci', side_effect=AssertionError('Repeated CI'))):
            # A consistent new actor makes the genuine earlier answer stale.
            actor = pull['merged_by']
            pull['merged_by'] = {'id': actor['id'] + 1}
            try:
                advance()
                self.assertIn('Actual accepted-completion proposal changed', self.rejections[-1][2])
            finally:
                pull['merged_by'] = actor
            self.assertFalse(path.exists())

            # The outer proposal and stage selection agree. Only the list
            # inside the actual writer contradicts the verified merge.
            record = PersonalTrack.accept_completion
            def at_writer(*args, **kwargs):
                with self.merged_inventory(path, lambda row: row.update(merged_by={'id': actor['id'] + 1})):
                    return record(*args, **kwargs)

            with patch.object(PersonalTrack, 'accept_completion', autospec=True, side_effect=at_writer) as writer:
                refusal = advance()
                self.assertEqual(refusal['blockers'][0]['code'], 'REQUIRED_PR_OBSERVATION_UNVERIFIED')
                self.assertIn('detail and inventory differ', refusal['blockers'][0]['action'])
                writer.assert_called_once()
            self.assertFalse(path.exists())
            self.assertFalse((f.personal.state / 'report.json').exists())
            self.assertFalse((f.personal.state / 'next-intent.json').exists())
            self.assertEqual((f.http.effects, f.c.workers.records(), f.all_comments), (effects, workers, []))

        # Restore the observations and authorize COMPLETE alone.
        selected = (*complete, '--stop-after', 'COMPLETE')
        proposal = self.ok('advance-preview', *selected, status='ADVANCE_PROPOSED')
        apply = (*selected, '--reviewed', proposal['approval'], '--authorize-execution')
        self.ok('advance', *apply, status='ACCEPTED_COMPLETION')
        saved = path.read_bytes()
        self.reopen()
        self.ok('advance', *apply, status='ACCEPTED_COMPLETION')
        self.assertEqual(f.c.track.accepted(identity)['ci']['status'], 'PASS')
        self.assertEqual(path.read_bytes(), saved)
        self.assertEqual(tuple(path.parent.glob('*.json')), (path,))
        self.assertEqual(f.product.record()['gates'], gates)
        self.assertEqual((f.http.effects, f.c.workers.records(), f.all_comments), (effects, workers, []))

    def test_required_ci_manual_merge_refresh_observation_without_put(self):
        branch=self.f.transport.api.responses[self.f.prefix+'/branches/trunk'].body
        branch['commit'].update(url='https://api.github.com/retained/commit',node_id='retained-node',
            commit={'message':'Original base metadata'})
        rule={'type':'required_status_checks','parameters':{'required_status_checks':[],
            'strict_required_status_checks_policy':False}}
        self.f.http.rules[:]=[rule]
        self.reviewed_required();f=self.f;workers=deepcopy(f.c.workers.records())
        f.now+=400;self.manual_merge();self.reopen()
        result,code=self.command('product-status')
        self.assertEqual((code,result['status']),(4,'EXTERNAL_MERGE_OBSERVED_UNQUALIFIED'),result)
        options=('--allow-operation','CI','--stop-after','COMPLETE','--accept-native-job-records',*self.effect)
        p=self.ok('advance-preview',*options,status='ADVANCE_PROPOSED')
        observations=f.c.record()['observations']
        rule['parameters']['strict_required_status_checks_policy']=True
        refused,code=self.command('advance',*options,'--reviewed',p['approval'],'--authorize-execution')
        self.assertEqual((code,refused['status']),(4,'BLOCKED'),refused)
        self.assertEqual(f.c.record()['observations'],observations);self.assertEqual(f.c.workers.records(),workers)
        self.assertFalse(any(m=='PUT' for m,_,_ in f.http.effects))
        rule['parameters']['strict_required_status_checks_policy']=False
        result=self.ok('advance',*options,'--reviewed',p['approval'],'--authorize-execution',status='AWAITING_ACCEPTANCE')
        self.reopen();self.assertEqual(f.c.workers.records(),workers)
        self.assertFalse(any(m=='PUT' for m,_,_ in f.http.effects))
        self.assertEqual(result['result']['approval'].split('.')[0],'personal-completion3')
        self.ok('complete','--reviewed',result['result']['approval'],'--authorize-memory-write',
            '--confirm-project-acceptance',status='ACCEPTED_COMPLETION')
        self.reopen();f.synchronize(f.all_pulls[0]['merge_commit_sha'])
        next_options=('--next-issue','2','--path','product','--feature-branch','work/issue-2',
            '--no-github-ci','--seconds','1800')
        refused,code=self.command('next-preview',*next_options)
        self.assertEqual((code,refused['status']),(4,'BLOCKED'),refused)
        p=self.ok('report-preview',status='REPORT_PROPOSED')
        self.ok('report','--reviewed',p['approval'],'--authorize-report',*self.effect,status='REPORTED')
        p=self.ok('next-preview',*next_options,status='NEXT_PROPOSED')
        self.ok('next',*next_options,'--reviewed',p['approval'],'--setup-approved',p['setup_approval'],
            '--authorize-memory-write',status='NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
        self.ok('next',*next_options,'--reviewed',p['approval'],'--setup-approved',p['setup_approval'],
            '--authorize-memory-write',status='NEXT_ALREADY_ENROLLED')
        self.assertEqual(f.c.workers.records(),workers)
        self.assertFalse(any(m=='PUT' for m,_,_ in f.http.effects))
        self.assertEqual(len(f.all_comments),1)


class NativePolicyMaterialTests(unittest.TestCase):
    def test_raw_strict_policy_remains_material_when_rich_commit_metadata_moves(self):
        from types import SimpleNamespace
        from adp.discovery_github import Response
        from adp.network_git import GitHubTarget
        from adp.personal_product_policy import observe_policy
        branch={'name':'trunk','protected':False,'commit':{'sha':'a'*40,'url':'old','commit':{'message':'old'}}}
        rule={'type':'required_status_checks','parameters':{'required_status_checks':[],
            'strict_required_status_checks_policy':False}}
        target=GitHubTarget('17','R-native',17,'personal','project','work/issue-1')
        read=SimpleNamespace(get=lambda path:Response(200,branch if '/branches/trunk' in path and '/rules/' not in path else [rule]))
        first=observe_policy(read,target,'refs/heads/trunk',material=True)
        branch['commit']={'sha':'b'*40,'url':'new','node_id':'new-node','commit':{'message':'new'}}
        moved=observe_policy(read,target,'refs/heads/trunk',material=True)
        self.assertNotEqual(first['digest'],moved['digest']);self.assertEqual(first['material'],moved['material'])
        rule['parameters']['strict_required_status_checks_policy']=True
        changed=observe_policy(read,target,'refs/heads/trunk',material=True)
        self.assertEqual(first['checks'],changed['checks'])
        self.assertNotEqual(moved['material'],changed['material'])
        legacy=observe_policy(read,target,'refs/heads/trunk')
        self.assertNotIn('material',legacy);self.assertEqual(legacy['digest'],changed['digest'])
