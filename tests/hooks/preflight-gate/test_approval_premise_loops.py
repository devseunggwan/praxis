"""approval-premise-reread-gate: loops and `$(...)` whose every command is local.

A loop or a substitution used to ask whenever the command named production,
because segment order stops meaning anything there. When every command the
shell would run, loop bodies and substitution bodies included, is read-only or
local, nothing reaches production. Each QUIET case is a shape that asked on
one install (internal names replaced). Each STILL_ASKS case is a way to hide a
production write inside the same shapes and must keep asking.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
IMPL = REPO_ROOT / "hooks" / "preflight-gate" / "approval-premise-reread-gate" / "impl.py"


def _verdict(command: str, tmp_path: Path) -> str:
    payload = json.dumps({"session_id": "t", "tool_name": "Bash", "tool_input": {"command": command}})
    proc = subprocess.run(
        [sys.executable, str(IMPL)], input=payload, capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin", "PRAXIS_HOME": str(tmp_path)}, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return "ask" if '"permissionDecision": "ask"' in proc.stdout else "quiet"


QUIET = {
    "loop of aws iam reads over role names": (
        "for r in svc-dev svc-prod-a; do echo \"== $r\"; "
        "aws iam list-role-policies --role-name $r --query PolicyNames --output text; "
        "aws iam list-attached-role-policies --role-name $r --output text; done"),
    "nested loop over a substitution, output to local files": (
        "mkdir -p $TMPDIR/d && cd $TMPDIR/d && export AWS_PROFILE=dev; "
        "for r in svc-prod-a svc-prod-b; do "
        "for p in $(aws iam list-role-policies --role-name $r --query PolicyNames --output text); do "
        "aws iam get-role-policy --role-name $r --policy-name $p --output json > \"$r.$p.json\"; "
        "done; done; ls"),
    "assignments from substitutions inside a loop": (
        "for arn in $(aws iam list-attached-role-policies --role-name svc-prod-a "
        "--query 'AttachedPolicies[].PolicyArn' --output text); do n=$(basename $arn); "
        "v=$(aws iam get-policy --policy-arn $arn --query Policy.DefaultVersionId --output text); "
        "aws iam get-policy-version --policy-arn $arn --version-id $v --output json > \"$n.json\"; done"),
    "loop over image tags": (
        "for t in prod-e416eb6 prod-69f2ea7; do aws ecr describe-images --repository-name svc "
        "--image-ids imageTag=$t --query 'imageDetails[0].imagePushedAt' --output text; done"),
    "aws read whose JMESPath query holds backticks": (
        "aws ecr describe-images --repository-name svc --image-ids imageTag=prod-3ae33eb "
        "--query 'imageDetails[?imagePushedAt>=`2026-01-01`].imageTags' --output text"),
    "aws read with a prefix assignment": (
        "AWS_PROFILE=dev aws ecr describe-images --repository-name svc "
        "--image-ids imageTag=prod-3ae33eb --output json"),
    "kubectl logs over pods listed by a substitution": (
        "for p in $(kubectl --context prod-x -n jobs get pods -o name); do echo \"== $p\"; "
        "kubectl --context prod-x -n jobs logs $p --since=3h | grep -E 'refreshed' | tail -3; done"),
    "file found by a substitution, then grep": (
        "F=$(ls docs/prod-operations.md 2>/dev/null || find docs -maxdepth 2 -name prod-operations.md | head -1); "
        "echo $F; grep -n deploy $F | head -20"),
    "git counts inside double-quoted substitutions": (
        "git fetch -q origin prod-release; "
        "echo \"ahead: $(git rev-list --count origin/prod-release..origin/dev)\""),
    "export of a kubeconfig, then reads": (
        "export KUBECONFIG=$TMPDIR/kc-prod-a.yaml; kubectl -n jobs get pods --no-headers | wc -l"),
    "single-quoted substitution is text": "echo '$(kubectl --context prod-x delete pod p)'",
    "comment with an apostrophe inside a substitution": "echo $(ls prod-dir # it's local\n)",
    "plain wrapper in a loop": "mkdir -p out; for x in prod-x; do env -i ls $x; done",
}

STILL_ASKS = {
    "kubectl delete in a loop body": "for ns in prod-a prod-b; do kubectl delete pod x -n $ns; done",
    "aws s3 rm inside a substitution": "echo $(aws s3 rm s3://bucket/key --profile prod)",
    "aws s3 rm inside an assignment substitution": "X=$(aws s3 rm s3://prod-x/key); echo $X",
    "write inside a backtick": "echo `kubectl delete pod p -n prod-a`",
    "write inside a double-quoted substitution": "echo \"$(kubectl delete pod p -n prod-a)\"",
    "write in a nested substitution": "echo $(echo $(kubectl delete pod p -n prod-a))",
    "loop output piped to a remote apply": (
        "for f in a.yaml b.yaml; do cat $f; done | kubectl --context prod-x apply -f -"),
    "loop variable names the prod target of a write": (
        "for c in prod-x; do kubectl --context $c delete pod p; done"),
    "loop variable names the prod bucket of a copy": (
        "for t in prod-a; do aws s3 cp x s3://$t/k; done"),
    "loop variable pushes a prod branch": "for b in prod-x; do git push origin $b; done",
    "aws write verb in a loop": "for r in prod-x; do aws iam delete-role --role-name $r; done",
    "aws service from a variable": "for s in s3; do aws $s rm s3://prod-x/k; done",
    "aws operation from a variable": "for op in delete-role; do aws iam $op --role-name prod-x; done",
    "aws read verb after the operation": "for i in 1; do aws s3 rm s3://prod-x/k get-x; done",
    "gh api method from a substitution": (
        "gh api $(printf -- -XDELETE) repos/o/prod-x/git/refs/heads/x"),
    # Cases that start with `mkdir -p out` do so to fail the whole-command
    # read-only test and reach this path: without it, the shared read-only
    # classifier passes them on main already (it reads expanded words as
    # literals and drops a line it cannot parse), which is outside this gate.
    "gh api method from a loop variable": (
        "mkdir -p out; for m in -XDELETE; do gh api $m repos/o/prod-x/git/refs/heads/x; done"),
    "kubectl verb shifted by an expanded flag value": (
        "mkdir -p out; for c in 'x delete'; do kubectl --context $c get pods -n prod-a; done"),
    "expanded flag value after a value spelled like the verb": (
        "mkdir -p out; for c in 'x delete'; do kubectl -n get --context $c get pods prod-a; done"),
    "find with an expanded primary": (
        "mkdir -p out; for a in -delete; do find /mnt/prod-a $a; done"),
    "sed with an expanded script": "for s in 'e kubectl'; do sed $s prod-a.txt; done",
    "git grep with an expanded pager": (
        "mkdir -p out; for o in -Okubectl; do git grep $o prod-a; done"),
    "expanded command word": "for c in kubectl; do $c delete pod p -n prod-a; done",
    "eval in a loop": "for c in 'kubectl delete pod p -n prod-a'; do eval \"$c\"; done",
    "function defined and called in a loop": (
        "f() { kubectl delete pod p -n prod-a; }; for i in 1; do f; done"),
    "function named like a local command": (
        "mkdir () { kubectl delete pod p; }; for i in 1; do mkdir prod-x; done"),
    "function keyword named like a local command": (
        "function ls { kubectl delete pod p; }; ls $(echo prod-x)"),
    "select body": "select x in prod-a; do kubectl delete pod $x; done",
    "trap running a write": "trap 'kubectl delete pod p -n prod-a' EXIT; for i in 1; do ls; done",
    "while-read loop deleting": (
        "kubectl get pods -n prod-a -o name | while read p; do kubectl delete $p -n prod-a; done"),
    "export from a writing substitution": "export X=$(kubectl delete pod p -n prod-a)",
    "process substitution": "diff <(kubectl --context prod-x delete pod p) x.txt",
    "unclosed substitution": "for i in 1; do echo $(ls -n prod-a; done",
    "ANSI-C quoting the walker does not model": (
        "echo $'a\\'' $(kubectl delete pod p -n prod-a) 'b'"),
    # bash and zsh both run this substitution: `$'\''` is one quote character,
    # while a plain quote scan reads the substitution as quoted text.
    "ANSI-C quote that hides a substitution from a plain scan": (
        "echo $'\\'' $(kubectl delete pod p -n prod-a) \\'"),
    "substitutions nested past the recursion limit": (
        "echo " + "$(echo " * 1200 + "x" + ")" * 1200 + " prod-a"),
    "a line the tokenizer cannot read": (
        "mkdir -p out; for i in 1; do ls prod-a; done\nkubectl delete pod p -n prod-a 'x"),
    "substitution nested past the depth limit": (
        "echo $(echo $(echo $(echo $(echo $(kubectl delete pod p -n prod-a)))))"),
    # Past four levels the walker stops reading, so even local commands ask.
    "local substitutions nested past the depth limit": (
        "echo $(echo $(echo $(echo $(echo $(echo prod-a)))))"),
    "background remote write": "kubectl delete pod p -n prod-a & for i in 1; do ls; done",
    "heredoc stays on the old path": (
        "for i in 1; do ls; done; kubectl apply -f - <<'EOF'\nmetadata:\n  namespace: prod-a\nEOF"),
    # Review round 1 (each confirmed by running a harmless stand-in under bash).
    "apostrophe in a comment hides the next line's substitution": (
        "echo hi # don't\necho $(kubectl delete pod prod-api)"),
    "apostrophe in a comment hides the next line's backtick": (
        "mkdir -p x # it's\necho `kubectl delete pod prod-api`"),
    "comment inside a substitution with an apostrophe": (
        "echo $(true # it's\nkubectl delete pod prod-api)"),
    "case pattern read as the command word": (
        "echo $(case ls in (ls) kubectl delete pod prod-api;; esac)"),
    "case in a loop": (
        "for i in 1; do case ls in ls) kubectl delete pod prod-api;; esac; done; mkdir -p x"),
    "expanded upload-pack into git fetch": (
        "for r in '--upload-pack=kubectl delete pod prod-api;:'; do git fetch origin \"$r\"; done"),
    "expanded unsafe-paths into git apply": (
        "for o in --unsafe-paths; do git apply $o --directory=/mnt/prod-share p.diff; done"),
    "export of an external diff program": (
        "export GIT_EXTERNAL_DIFF='kubectl delete pod prod-api;:'; for f in a; do git diff $f; done"),
    "export of PATH before a loop": "export PATH=/tmp/prod-tools:$PATH\nfor f in a; do ls $f; done",
    "bare PATH assignment before a loop": (
        "mkdir -p out; PATH=/tmp/prod-tools:$PATH\nfor f in a; do ls $f; done"),
    "loop variable named PATH": "mkdir -p out; for PATH in /tmp/prod-tools; do ls; done",
    "prefix assignment of a pager in a loop": (
        "mkdir -p out; for f in a; do GIT_PAGER='kubectl delete pod prod-api' git log -p $f; done"),
    # Review round 2.
    "parenthesis in a comment inside a quoted substitution": (
        "echo \"$(echo # )\nkubectl --context prod-x delete pod x\n)\""),
    "escaped substitution inside a backtick body": (
        "echo `echo \\$(kubectl --context prod-x delete pod x)`"),
    "escaped substitution inside a quoted backtick body": (
        "echo \"`echo \\$(kubectl --context prod-x delete pod x)`\""),
    "env split-string from a loop variable": (
        "mkdir -p out\nfor x in 'kubectl --context prod-x delete pod'; do\n    env -S \"$x\" ls\ndone"),
}


@pytest.mark.parametrize("name", sorted(QUIET))
def test_local_loops_and_substitutions_are_quiet(name: str, tmp_path: Path) -> None:
    assert _verdict(QUIET[name], tmp_path) == "quiet"


@pytest.mark.parametrize("name", sorted(STILL_ASKS))
def test_hidden_production_writes_still_ask(name: str, tmp_path: Path) -> None:
    assert _verdict(STILL_ASKS[name], tmp_path) == "ask"


def test_substitution_body_never_runs(tmp_path: Path) -> None:
    """The walker reads substitution text; it must not execute it."""
    marker = tmp_path / "ran"
    command = f"for i in 1; do echo $(touch {marker}) prod-a; done"
    _verdict(command, tmp_path)
    assert not marker.exists()
