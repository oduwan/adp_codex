"""Use the same selected-Issue observation and explicit CI choice for plan and apply."""
from adp.cli import parser
from adp.personal_cli import run
from adp.personal_storage import approval


def approved_apply(fixture):
    options = ['--repo', str(fixture.a), '--remote', 'forge', '--github-id', fixture.rid,
        '--issue', '1', '--directory', str(fixture.directory), '--path', 'product',
        '--feature-branch', fixture.choices.branch, '--github-ci']
    proposal, code = run(parser().parse_args(['personal', 'plan', *options]),
                         transport=fixture.transport, clock=lambda: fixture.now)
    fixture.assertEqual((code, proposal['status']), (0, 'PROPOSED'))
    plan = proposal['plan']
    fixture.assertEqual(plan['check_requirements'], 'PRESENT')
    fixture.assertEqual(proposal['approval'], approval(plan))
    return plan, parser().parse_args(['personal', 'apply', *options, '--approve', proposal['approval'],
                                      '--authorize-memory-write'])
