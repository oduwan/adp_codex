"""One #83 diagnostic fixture: observe actual CI conversions, never change them."""
import ast
from contextlib import contextmanager
from copy import deepcopy
from functools import wraps
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

from adp import personal_ci
from adp.personal_product import PersonalProduct
from adp.project_validation import ProjectValidation
from adp.project_validation_github import GitHubEvidenceSource
from adp.project_validation_types import EvidenceRequest, ObservationQuery, ProjectObservation
from adp.guard_types import data
from adp.runtime_limits import capture_measurements, causal_details, current_budget, current_request


def _emit(label, payload):
    try:
        print(label, json.dumps(payload, default=data, allow_nan=False, sort_keys=True), flush=True)
    except Exception as error:
        return type(error).__name__
    return None


def _required_product_closure(fixture):
    """Current disposable evidence only; never qualify or execute a record."""
    if getattr(fixture, '_testMethodName', None) != 'test_actual_prior_selection_recovery_current_boundaries_and_accepted_completion':
        return
    result = {'provenance': 'CONTROLLED_RUNTIME_NATIVE_HTTP; REAL_LOCAL_GIT_M1_M2',
        'errors': [], 'worker_files_dropped': 0, 'product_records_dropped': 0,
        'acceptance_files_dropped': 0, 'product_workers': [], 'acceptance': []}
    if current_budget() is not None or not hasattr(fixture, 'personal') or not hasattr(fixture, 'c'):
        result['unavailable'] = 'TIMED_SCOPE_ACTIVE_OR_NO_FIXTURE'
    else:
        from adp.personal_storage import read_private
        def raw(path):
            try: return read_private(path, optional=True)
            except Exception as error:
                result['errors'].append({'file': path.name, 'type': type(error).__name__})
                return None
        result['product'] = raw(fixture.personal.state / 'product.json')
        files = sorted((fixture.personal.state / 'workers').glob('*.json'))
        result['worker_files_dropped'] = max(0, len(files) - 16)
        products = []
        for path in files[:16]:
            value = raw(path)
            if type(value) is dict and value.get('purpose') == 'product': products.append(value)
        result['product_workers'] = products[:8]
        result['product_records_dropped'] = max(0, len(products) - 8)
        try: result['canonical'] = fixture.c.memory.inspect()
        except Exception as error: result['errors'].append({'file': 'canonical', 'type': type(error).__name__})
        track = getattr(fixture.c, 'track', None)
        if track is not None:
            files = sorted((track.root / 'accepted').glob('*.json'))
            result['acceptance_files_dropped'] = max(0, len(files) - 4)
            result['acceptance'] = [{'file': path.name, 'record': raw(path)} for path in files[:4]]
    _emit('DIAGNOSTIC_REQUIRED_PRODUCT_CLOSURE', result)


def stage1_operations(method):
    """Existing root summaries for this selected method, including later F3."""
    @wraps(method)
    def measured(*args, **kwargs):
        with capture_measurements() as roots:
            try:
                return method(*args, **kwargs)
            finally:
                try:
                    error = sys.exception()
                    try:
                        _required_product_closure(args[0])
                    except Exception as unavailable:
                        _emit('DIAGNOSTIC_REQUIRED_PRODUCT_CLOSURE', {'unavailable': type(unavailable).__name__})
                    if error is not None:
                        from adp.personal_storage import read_private
                        from adp.schema import KEY
                        fixture = args[0]
                        failure = {'type': type(error).__name__, 'causal': causal_details(error), 'frames': []}
                        tb = error.__traceback__
                        while tb is not None:
                            code = tb.tb_frame.f_code
                            failure['frames'].append({'file': Path(code.co_filename).name,
                                'function': code.co_name, 'line': tb.tb_lineno})
                            tb = tb.tb_next
                        failure['frames'] = failure['frames'][-12:]
                        # The operation has unwound; never add reads inside its timed fence.
                        if current_budget() is None and hasattr(fixture, 'personal') and hasattr(fixture, 'c'):
                            private = {}
                            for name in ('report.json', 'run.json', 'product.json', 'next-intent.json'):
                                try:
                                    private[name] = read_private(fixture.personal.state / name, optional=True)
                                except Exception as unavailable:
                                    private[name] = {'capture_unavailable': type(unavailable).__name__}
                            failure['private'] = private
                            report = private['report.json']
                            if type(report) is dict and type(report.get('action')) is str and KEY.fullmatch(report['action']):
                                try:
                                    failure['report_response'] = read_private(fixture.c.memory.control /
                                        ('effect-response-' + report['action'] + '.json'), optional=True)
                                except Exception as unavailable:
                                    failure['response_unavailable'] = type(unavailable).__name__
                            try:
                                failure['canonical'] = fixture.c.memory.inspect()
                            except Exception as unavailable:
                                failure['canonical_unavailable'] = type(unavailable).__name__
                            flow = getattr(fixture.c, 'product', None)
                            failure['selected_flow'] = type(flow).__name__
                            failure['selected_active'] = deepcopy(getattr(flow, 'active', None))
                            failure['worker_count'] = len(getattr(fixture, 'requests', ()))
                            failure['effects'] = deepcopy(getattr(getattr(fixture, 'http', None), 'effects', ()))
                        else:
                            failure['snapshot_unavailable'] = 'TIMED_SCOPE_ACTIVE_OR_NO_FIXTURE'
                        _emit('DIAGNOSTIC_STAGE1_FAILURE_STATE', failure)
                    _emit('DIAGNOSTIC_STAGE1_OPERATIONS', {'operations': list(roots['rows']),
                        'dropped': roots['dropped'], 'capture_errors': roots['errors'],
                        'propagating_exception': None if error is None else
                            {'type': type(error).__name__, 'causal': causal_details(error)},
                        'scope': 'Outer collector; prerequisite roots are in DIAGNOSTIC_CI_EVIDENCE, not duplicated here.'})
                except Exception:
                    pass  # An observer failure cannot replace the original method outcome.
    return measured


@contextmanager
def initial_ci_diagnostic(accounting, *, authority_errors=False):
    """No new reads/effects in authority: only trace selected frames and locals.

    All source-file reads occur here before CI. Line/opcode tracing is disabled;
    unrelated calls receive no local trace. Capture is bounded and buffered until
    the actual prerequisite returns/raises, before fixture cleanup. Diagnostic
    overhead is real and is not subtracted from any deadline or allowance.
    """
    functions = [PersonalProduct.observe_ci, personal_ci._native_inventory, personal_ci.prescribed_checks,
        GitHubEvidenceSource._get, GitHubEvidenceSource._context, GitHubEvidenceSource._pages,
        GitHubEvidenceSource._observe, ProjectValidation._observe_request, ProjectValidation._evaluate,
        ProjectValidation._unknown, ProjectValidation.request, ProjectValidation._verify]
    codes = {function.__code__: function.__qualname__ for function in functions}
    exception_only = set()
    if authority_errors:
        from adp.personal_authority import PersonalAuthority
        from adp.personal_product_review import ProductAuthority
        for function in (PersonalAuthority._proof, PersonalAuthority.verify, PersonalAuthority._verify,
                         PersonalAuthority._validate, ProductAuthority._validate):
            codes[function.__code__] = function.__qualname__
            exception_only.add(function.__code__)
    unknown_code = ProjectValidation._unknown.__code__
    # The actual attestation callback is created by validation_context().
    for constant in PersonalProduct.validation_context.__code__.co_consts:
        if type(constant) is type(PersonalProduct.observe_ci.__code__) and constant.co_name == 'attest':
            codes[constant] = 'PersonalProduct.validation_context.attest'
    literals = set()
    root = Path(__file__).resolve().parents[1] / 'adp'
    for name in ('personal_product.py', 'personal_ci.py', 'project_validation.py',
                 'project_validation_github.py', 'runtime_limits.py', 'schema.py',
                 'personal_product_review.py', 'personal_runner.py', 'personal_authority.py'):
        for node in ast.walk(ast.parse((root / name).read_text())):
            if isinstance(node, ast.Constant) and type(node.value) is str and len(node.value) <= 512:
                literals.add(node.value)
    captures = []
    original = PersonalProduct.observe_ci

    def observe(flow, entry):
        captured = {'events': [], 'dropped': 0, 'capture_errors': [], 'event_callback_seconds': 0.0,
            'overhead_scope': 'Selected event callbacks only; global trace dispatch overhead is unmeasured. No deadline subtraction.'}
        try:
            captured['entry_before'] = deepcopy({k: entry[k] for k in ('phase', 'reservation', 'checks', 'result')})
            captured['subject'] = deepcopy({k: entry['view'][k] for k in ('revision', 'source_ref', 'issued_at', 'expires_at', 'facts')})
        except Exception as error:
            captured['capture_errors'].append(type(error).__name__)
        captures.append(captured)
        starts, exceptions = {}, {}
        began = time.monotonic()
        old = sys.gettrace()

        def exception(error, tb):
            identity = id(error)
            if identity not in exceptions:
                exceptions[identity] = (len(exceptions) + 1, error)
            message = str(error)
            frames = []
            while tb is not None:
                code = tb.tb_frame.f_code
                if Path(code.co_filename).parent.name == 'adp':
                    frames.append({'file': Path(code.co_filename).name, 'function': code.co_name, 'line': tb.tb_lineno})
                tb = tb.tb_next
            return {'exception_id': exceptions[identity][0], 'type': type(error).__name__,
                'predicate': message if message in literals else 'UNAVAILABLE_NONLITERAL_REDACTED',
                'frames': frames[-8:], 'causal': causal_details(error)}

        def record(frame, event, result):
            now = time.monotonic(); local = frame.f_locals; owner = local.get('self')
            row = {'boundary': codes[frame.f_code], 'event': event, 'line': frame.f_lineno,
                'elapsed_ci_seconds': now - began,
                'elapsed_call_seconds': now - starts.get(id(frame), now)}
            budget = current_budget()
            if budget is not None:
                row['network_budget'] = {'name': budget.name, 'request_attempts': budget.calls,
                    'transport_calls': budget.transport_calls, 'request_limit': budget.maximum_calls,
                    'requests_remaining': budget.maximum_calls - budget.calls,
                    'request_timeout_seconds': budget.request_seconds,
                    'operation_allowance_seconds': budget.end - budget.started,
                    'operation_remaining_seconds': budget.end - now}
                request = current_request()
                if request is not None:
                    row['network_request'] = {k: request.get(k) for k in
                        ('ordinal', 'method', 'route_category', 'stop_disposition')}
                    deadline = request.get('deadline_seconds')
                    row['network_request']['remaining_seconds'] = None if deadline is None else budget.started + deadline - now
            parent = frame
            for _ in range(16):
                if parent is None: break
                if parent.f_code is ProjectValidation._observe_request.__code__:
                    outer = parent.f_locals
                    row['validation_budget_ms'] = outer['budget_ms']
                    if 'deadline' in outer:
                        row['validation_remaining_ms'] = (outer['deadline'] - now) * 1000
                        row['validation_elapsed_ms'] = outer['budget_ms'] - row['validation_remaining_ms']
                    row['current_request_phase'] = 'FINAL_CURRENT_REQUEST' if frame.f_code is ProjectValidation.request.__code__ and 'gate' in outer else 'OBSERVATION'
                    break
                parent = parent.f_back
            if type(owner) is GitHubEvidenceSource:
                row['coverage'] = getattr(owner, '_coverage', 'UNAVAILABLE')
                deadline = getattr(owner, '_deadline', None)
                row['source_remaining_ms'] = None if deadline is None else (deadline - now) * 1000
                row['source_deadline_scope'] = 'QUERY' if 'validation_budget_ms' in row else 'NATIVE_INVENTORY_OPERATION'
                if deadline is not None and 'validation_budget_ms' in row:
                    row['source_elapsed_ms'] = row['validation_budget_ms'] - row['source_remaining_ms']
            path = local.get('path')
            if type(path) is str and frame.f_code is GitHubEvidenceSource._get.__code__:
                row['route_category'] = next((name for suffix, name in (
                    ('/statuses', 'STATUSES'), ('/check-suites', 'CHECK_SUITES'), ('/check-runs', 'CHECK_RUNS'),
                    ('/git/ref/', 'REF'), ('/pulls/', 'PULL')) if suffix in path), 'REPOSITORY')
                response = local.get('response')
                status = getattr(response, 'status', None)
                row['http_status'] = status if type(status) is int and 100 <= status <= 599 else None
                if 'left' in local: row['admitted_source_remaining_seconds'] = local['left']
            for name in ('query', 'observed', 'observation'):
                if type(local.get(name)) in (ObservationQuery, ProjectObservation): row[name] = local[name]
            if type(local.get('request')) is EvidenceRequest: row['request_operand'] = local['request']
            if frame.f_code is personal_ci.prescribed_checks.__code__:
                row['required_names'] = tuple(local['names'])
                row['native_inventory'] = deepcopy(local['inventory'])
            if frame.f_code in (ProjectValidation.request.__code__, ProjectValidation._evaluate.__code__):
                row['policy'] = owner.policy
            if frame.f_code is ProjectValidation._evaluate.__code__:
                for name in ('complete', 'missing', 'required'):
                    if name in local: row[name] = tuple(local[name]) if type(local[name]) is list else local[name]
            if frame.f_code is ProjectValidation._observe_request.__code__ and 'state' in local:
                row['observation_receipt'] = deepcopy(local['state'])
            if event == 'exception': row['_exception'] = (result[1], result[2])
            elif event == 'return' and frame.f_code is not GitHubEvidenceSource._get.__code__:
                if frame.f_code is GitHubEvidenceSource._pages.__code__:
                    row['returned_items'] = len(result) if type(result) is list else None
                    row['inventory_total'] = local.get('total')
                    row['page'] = local.get('page')
                elif result is not None: row['returned'] = result
            if frame.f_code is unknown_code and event == 'call':
                row['reason'] = local['reason']
                cause = sys.exception()
                row['_caught_exception'] = (cause, cause.__traceback__) if cause is not None else None
            if len(captured['events']) < 256: captured['events'].append(row)
            else: captured['dropped'] += 1

        def trace(frame, event, result):
            if frame.f_code not in codes: return None
            frame.f_trace_lines = False
            frame.f_trace_opcodes = False
            start = time.monotonic()
            try:
                if event == 'call': starts[id(frame)] = start
                if event == 'exception' or frame.f_code not in exception_only and event in ('call', 'return'):
                    record(frame, event, result)
            except Exception as error:
                # Observational capture must not replace the real result/cause.
                if len(captured['capture_errors']) < 8: captured['capture_errors'].append(type(error).__name__)
            finally:
                if event == 'return': starts.pop(id(frame), None)
                captured['event_callback_seconds'] += time.monotonic() - start
            return trace
        try:
            if old is None: sys.settrace(trace)
            else: captured['capture_errors'].append('TRACE_ALREADY_ACTIVE_NO_REPLACEMENT')
            return original(flow, entry)
        finally:
            if old is None: sys.settrace(old)
            captured['elapsed_ci_seconds'] = time.monotonic() - began
            try:
                captured['entry_after'] = deepcopy({k: entry[k] for k in ('phase', 'reservation', 'checks', 'result')})
                # Format only after the actual source query and validation finished.
                for row in captured['events']:
                    for internal, public in (('_exception', 'exception'), ('_caught_exception', 'caught_exception')):
                        if internal in row:
                            value = row.pop(internal)
                            row[public] = exception(*value) if value is not None else None
                failure = _emit('DIAGNOSTIC_CI_OBSERVATION', captured)
                if failure is not None: captured['capture_errors'].append(failure)
            except Exception as error:
                # Failure to serialize observational evidence is not authority.
                captures[-1]['capture_errors'].append(type(error).__name__)

    with capture_measurements() as roots, patch.object(PersonalProduct, 'observe_ci', observe):
        try:
            yield
        finally:
            # Outside the actual observation: no reobservation or new request.
            try:
                _emit('DIAGNOSTIC_CI_EVIDENCE', {'ci_observations': len(captures), 'existing_accounting': accounting,
                    'capture_errors': [item['capture_errors'] for item in captures],
                    'operations': list(roots['rows']), 'operation_capture_dropped': roots['dropped'],
                    'operation_capture_errors': roots['errors']})
            except Exception:
                pass  # Preserve an original product exception or test assertion.
