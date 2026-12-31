#!/bin/bash
# Decides whether a job may run on the self-hosted runners of this repository.
#
# A pull request can rewrite its own workflow, so the runs-on conditions in
# .github/workflows/ci.yml only route honest runs. This script is the check that
# binds. The operator of the runners installs a copy outside the checkout, where
# jobs cannot change it, and calls it with --enforce from the hook named in
# ACTIONS_RUNNER_HOOK_JOB_STARTED. See README.md. It reads only the event GitHub
# delivered and runs nothing from the pull request. Exit status 0 admits the job;
# any refusal, and any doubt, exits 1.

repository=bigthonk/exograph
owner=bigthonk

mode=${1:-}
case "$mode" in
    --check | --enforce) ;;
    *) echo "usage: runner-gate.sh --check | --enforce" >&2; exit 2 ;;
esac

refuse() {
    echo "Self-hosted runners refuse this job: $1"
    [ "$mode" = --enforce ] || exit 1
    # A failed hook fails the job, but a step marked always() could still run.
    # Ending the job's worker process prevents that. --check only reports.
    pid=$PPID
    while [ "${pid:-0}" -gt 1 ] 2>/dev/null; do
        if [ "$(cat "/proc/$pid/comm" 2>/dev/null)" = Runner.Worker ]; then
            sleep 2
            kill -KILL "$pid"
            exit 1
        fi
        pid=$(awk '/^PPid:/ { print $2 }' "/proc/$pid/status" 2>/dev/null) || break
    done
    exit 1
}

field() {
    jq -r "($1) | if . == null then empty else tostring end" "$event" 2>/dev/null
}

for tool in jq awk; do
    command -v "$tool" >/dev/null 2>&1 || refuse "$tool is not installed"
done
event=${GITHUB_EVENT_PATH:-}
[ -r "$event" ] || refuse "no event"
[ "${GITHUB_REPOSITORY:-}" = "$repository" ] || refuse "repository"
[ "$(field .repository.full_name)" = "$repository" ] || refuse "event repository"
case "${GITHUB_WORKFLOW_REF:-}" in
    "$repository/.github/workflows/ci.yml@"*) ;;
    *) refuse "workflow" ;;
esac
[ "${GITHUB_ACTOR:-}" = "$owner" ] || refuse "actor"
[ "${GITHUB_TRIGGERING_ACTOR:-}" = "$owner" ] || refuse "triggering actor"
[ "$(field .sender.login)" = "$owner" ] || refuse "sender"

case "${GITHUB_EVENT_NAME:-}" in
push)
    [ "${GITHUB_REF:-}" = refs/heads/main ] || refuse "push ref"
    [ "$(field .ref)" = refs/heads/main ] || refuse "event ref"
    ;;
pull_request)
    case "${GITHUB_REF:-}" in
        refs/pull/*/merge) ;;
        *) refuse "pull request ref" ;;
    esac
    [ "$(field .pull_request.head.repo.full_name)" = "$repository" ] || refuse "fork pull request"
    [ "$(field .pull_request.base.repo.full_name)" = "$repository" ] || refuse "base repository"
    [ "$(field .pull_request.head.repo.fork)" = false ] || refuse "fork flag"
    [ "$(field .pull_request.user.login)" = "$owner" ] || refuse "pull request author"
    ;;
*)
    refuse "event"
    ;;
esac
exit 0
