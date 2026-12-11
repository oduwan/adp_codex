#!/usr/bin/bash
# Operator foreground wrapper; existing qualifier/supervisor, no retry or daemon.
set -euo pipefail
umask 077

task_root=/root/work/adp_codex/private-issue83-sequential
candidate="$task_root/source-8beb305"
baseline="$task_root/baseline-ed3"
jobs="$task_root/jobs"
py311=/tmp/adp-python311/bin/python3.11
py312=/tmp/adp-m7b-python312-3.12.16/bin/python3.12
supervisor=/root/work/adp_codex/private-remediation-67-68/focused.py
matched=/root/work/adp_codex/private-issue83-repair/matched_current.py
candidate_head=8beb305052838e6e3833b2a007c9d69aa6e0f452
candidate_product=e510df074dc8093e1ff122268d5452620e59c53c
baseline_head=ed3effcf7ab41534490ef01642396e84d3978bc3

source_git() {
    /usr/bin/env -i PATH=/usr/local/bin:/usr/bin:/bin \
        HOME="$task_root/preflight-home" XDG_CONFIG_HOME="$task_root/preflight-home/.config" \
        GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0 GIT_OPTIONAL_LOCKS=0 \
        /usr/bin/git -c core.fsmonitor=false "$@"
}

for executable in "$py311" "$py312" /usr/bin/git /usr/bin/env /usr/bin/time; do
    test -x "$executable"
done
test "$(sha256sum "$supervisor" | cut -d' ' -f1)" = 0a971599a78af99ca01bcfe7f00ae8304ced89b472b90490e807d0c147d1b745
test "$(sha256sum "$matched" | cut -d' ' -f1)" = 93a7027849b0372e53813178c71722c4ad6dd24458ff74ea166ce3a57a1eb7bb
test -d "$task_root/preflight-home/.config"
test "$(source_git -C "$candidate" rev-parse HEAD)" = "$candidate_head"
test "$(source_git -C "$candidate" rev-parse HEAD:adp)" = "$candidate_product"
test "$(source_git -C "$baseline" rev-parse HEAD)" = "$baseline_head"
test -z "$(source_git -C "$candidate" status --porcelain)"
test -z "$(source_git -C "$baseline" status --porcelain)"
test -z "$(source_git -C "$candidate" remote)"
test -z "$(source_git -C "$baseline" remote)"
test -d "$jobs"

run_case() {
    local label=$1 py=$2 source=$3 head=$4 kind=$5 selected=$6
    local job="$jobs/$label" rc
    local -a child
    mkdir "$job" # Existing evidence refuses a second invocation; never auto-resume.
    mkdir "$job/tmp" "$job/home" "$job/home/.config" "$job/home/.cache" "$job/home/.local"
    if test "$kind" = test; then
        child=("$py" -B "$source/scripts/qualify_m7.py"
            --inventory "$source/docs/operations/CURRENT_CORE_TEST_INVENTORY.json"
            --evidence-dir "$job/evidence" --test "$selected")
    else
        child=("$py" -B "$matched" "$head" "$selected" "$job/matched.json")
    fi
    "$py" -I -B -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "${child[@]}" > "$job/child-argv.json"
    printf '%q ' "$py" "$supervisor" "$job/stdout.log" 1200 "${child[@]}" > "$job/command.bash"
    printf '\n' >> "$job/command.bash"
    date -u +%Y-%m-%dT%H:%M:%SZ > "$job/started.utc"
    {
        uname -srm
        source_git --version
        "$py" --version
        stat -f -c 'source filesystem=%T fsid=%i' "$source"
        stat -f -c 'temporary filesystem=%T fsid=%i' "$job/tmp"
    } > "$job/environment.txt"
    printf 'START %s (own 1200-second supervisor)\n' "$label"
    set +e
    (
        cd "$source"
        /usr/bin/env -i PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 LC_ALL=C.UTF-8 \
            HOME="$job/home" TMPDIR="$job/tmp" TMP="$job/tmp" TEMP="$job/tmp" \
            XDG_CONFIG_HOME="$job/home/.config" XDG_CACHE_HOME="$job/home/.cache" \
            XDG_STATE_HOME="$job/home/.local" PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 \
            PYTHONPATH="$source:$source/tests:$source/tests_m7:$source/tests_core" \
            GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0 GIT_OPTIONAL_LOCKS=0 \
            /usr/bin/time -p -o "$job/resource.time" \
            "$py" "$supervisor" "$job/stdout.log" 1200 "${child[@]}"
    ) > "$job/supervisor.log" 2>&1
    rc=$?
    set -e
    date -u +%Y-%m-%dT%H:%M:%SZ > "$job/ended.utc"
    printf '%s\n' "$rc" > "$job/wrapper-returncode.txt"
    # Read existing terminal artifacts; no new qualification verdict or retry.
    "$py" -I -B - "$job" "$head" "$kind" "$selected" "$rc" <<'PY'
import hashlib, json, sys
from pathlib import Path
job, head, kind, selected, code = sys.argv[1:]
job = Path(job)
try:
    stop = json.loads((job / 'stdout.stop.json').read_text())
    assert stop['argv'] == json.loads((job / 'child-argv.json').read_text())
    assert stop['seconds'] == 1200 and stop['interrupted'] is None
    assert stop['wait_complete'] is True and stop['adopted_children_reaped'] is True
    assert stop['log_sha256'] == hashlib.sha256((job / 'stdout.log').read_bytes()).hexdigest()
    assert int(code) == stop['returncode'] == 0
    if kind == 'test':
        suite = json.loads((job / 'evidence/suite.json').read_text())
        assert suite['source'] == head
        assert suite['engine_tree'] == 'e510df074dc8093e1ff122268d5452620e59c53c'
        assert suite['selected_tests'] == [selected]
        assert suite['selected']['status'] == 'PASS'
        assert suite['selected']['tests'] == {selected: 'PASS'}
    else:
        outcome = json.loads((job / 'matched.json').read_text())
        assert outcome['head'] == head and outcome['mode'] == selected
        assert outcome['successful'] is True
except Exception as error:
    print('STOP: terminal PASS/stop/reap evidence not established:', type(error).__name__, file=sys.stderr)
    print('Preserve this directory. No next invocation or retry.', file=sys.stderr)
    raise SystemExit(1)
print('Verified original terminal PASS and stop/reap evidence.')
PY
    printf 'PASS %s\n' "$label"
}

# Primary released order. Positive NEXT on both lanes is retained and excluded.
run_case 01-next-interrupted-311 "$py311" "$candidate" "$candidate_head" test \
    test_personal_advance_next.NextTests.test_actual_interrupted_next_returns_original_subject_without_automatic_retry
run_case 02-next-interrupted-312 "$py312" "$candidate" "$candidate_head" test \
    test_personal_advance_next.NextTests.test_actual_interrupted_next_returns_original_subject_without_automatic_retry
run_case 03-ci-correction-311 "$py311" "$candidate" "$candidate_head" test \
    test_personal_advance_correction.CorrectionTests.test_actual_post_pr_ci_failure_correction_through_merge_acceptance_report_and_terminal_track
run_case 04-ci-correction-312 "$py312" "$candidate" "$candidate_head" test \
    test_personal_advance_correction.CorrectionTests.test_actual_post_pr_ci_failure_correction_through_merge_acceptance_report_and_terminal_track
run_case 05-product-correction-311 "$py311" "$candidate" "$candidate_head" test \
    test_personal_advance_correction.CorrectionTests.test_actual_independent_product_rejection_correction_through_final_review_merge_and_acceptance
run_case 06-product-correction-312 "$py312" "$candidate" "$candidate_head" test \
    test_personal_advance_correction.CorrectionTests.test_actual_independent_product_rejection_correction_through_final_review_merge_and_acceptance
run_case 07-ordinary-311 "$py311" "$candidate" "$candidate_head" test \
    test_personal_advance.AdvanceTests.test_actual_single_lease_five_roles_and_separate_readiness_acceptance_report
run_case 08-ordinary-312 "$py312" "$candidate" "$candidate_head" test \
    test_personal_advance.AdvanceTests.test_actual_single_lease_five_roles_and_separate_readiness_acceptance_report

# Frozen matched profiles only after all required selected methods pass.
run_case 09-ed3-advance-311 "$py311" "$baseline" "$baseline_head" matched advance
run_case 10-current-advance-311 "$py311" "$candidate" "$candidate_head" matched advance
run_case 11-current-manual-311 "$py311" "$candidate" "$candidate_head" matched manual
run_case 12-ed3-advance-312 "$py312" "$baseline" "$baseline_head" matched advance
run_case 13-current-advance-312 "$py312" "$candidate" "$candidate_head" matched advance
run_case 14-current-manual-312 "$py312" "$candidate" "$candidate_head" matched manual
printf 'Queue finished. Submit original artifacts for independent review; this does not close #83.\n'
