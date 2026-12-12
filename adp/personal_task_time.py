"""One explicit, checkpoint-bound local reset; no execution or effect grant."""
from .discovery_schema import digest
from .execution_memory import invocation_lock
from .schema import key, require


def _proposal(c):
    require(c.recoverable(), 'Task-time reset requires an existing prospective personal task')
    observed = c.factual()
    task = observed['tasks'].get(key(c.task_id))
    require(task is not None and 'execution_clock' in task, 'No existing task clock to reset')
    c.quiescent(_observed=observed)
    clock = task['execution_clock']
    allowance = c.personal.admission_plan['execution_semantics']['task_ms']
    require(clock['allowance_ms'] == allowance, 'Original configured task allowance differs')
    view = dict(operation='RESET_TASK_TIME', checkpoint=observed['checkpoint'],
        context=c.guard._context(observed['state'], task), setup=c.personal.intent['approval'],
        owner=digest(observed['state']['owner']), before=clock, allowance_ms=allowance)
    return view, 'task-time-reset:' + digest(view)


def preview(c):
    with invocation_lock(c.memory.control, memory=c.memory):
        view, token = _proposal(c)
        return dict(status='TASK_TIME_RESET_PROPOSED', approval=token, result=view)


def reset(c, *, reviewed, authorized):
    require(authorized is True, 'Explicit local memory-write approval is required for task-time reset')
    with invocation_lock(c.memory.control, memory=c.memory):
        view, token = _proposal(c)
        require(reviewed == token, 'Task-time reset request changed or is stale; preview its current checkpoint')
        # Preserve actual old usage before the deliberate administrative reset.
        # If interrupted here, no reset occurred and a fresh request is needed.
        c.close_task_clock()
        observed = c.factual()
        before = observed['tasks'][key(c.task_id)]['execution_clock']
        operands = dict(decision=token.removeprefix('task-time-reset:'), checkpoint=observed['checkpoint'])
        after = c.guard.task_clock(c.task_id, 'reset', operands, c.authority.task_clock('reset', operands))
        return dict(status='TASK_TIME_RESET', result=dict(before=before, after=after,
            before_checkpoint=observed['checkpoint'], checkpoint=c.memory.observation()['checkpoint'],
            remaining_ms=after['allowance_ms'], timer='STOPPED', accounting='EXPLICIT_OPERATOR_RESET',
            execution='NOT_AUTHORIZED', external_operations='NOT_AUTHORIZED'))
