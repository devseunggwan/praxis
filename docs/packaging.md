# Packaging: adding, restoring and proving a host package

The checklist for a host package under `manifests/platforms/` (Claude Code,
Codex, Cursor, Gemini CLI, agent plugins) and for proving that it installs.
The generator contract is in
[ARCHITECTURE.md → Multi-Platform Packaging](../ARCHITECTURE.md#multi-platform-packaging);
regenerating outputs is in
[CONTRIBUTING.md → Packaging](../CONTRIBUTING.md#packaging).

## When an install command fails

1. Open the gallery or marketplace listing in a real browser. Listing pages
   often filter client-side, so a plain fetch returns the unfiltered index;
   read the version and install command shown on this repository's card.
2. Run that exact command in a throwaway `HOME` and keep the error text: it
   is the first row of the issue.
3. Before proposing a fix, search closed PRs and issues for the host name
   (`gh pr list --state all --search <host>`). The platform may have been
   removed on purpose; read that issue's reason and the removal PR's file
   list (`gh pr view <N> --json files`), and restore files into the
   worktree with `git restore --source <merge-sha>~1 -- <path>`. Decide the
   scope (skills only, or the hooks adapter too) before starting.

## Checklist for one platform

Every item is required; the build and CI catch only some of them.

- `manifests/platforms/<host>.json` with `platform`, `host_id` and
  `outputs`.
- The `host_id` value in the `hosts` enum of `hooks/manifest.schema.json`:
  `load_platform` rejects one outside it even when the platform ships no
  hooks.
- For a new output kind, a branch in `render_output` of
  `scripts/build-plugin-manifests.py` and an entry in its docstring's list
  of written files.
- For a versioned output, an entry in `release-please-config.json`
  `extra-files` and the kind in `versioned_kinds` of
  `scripts/check-plugin-manifests.py` (Rule 9). A missing entry ships a
  frozen version, which is how a gallery listing goes stale.
- Code and tests that name the platform without hooks output
  (`scripts/check-sibling-commit-gates.py`, `NON_HOOK_PLATFORM` in
  `tests/test_check_sibling_commit_gates.py`) point at the real skills-only
  platform.
- Every place `README.md` names the supported platforms, and the platform
  list and generated outputs in `ARCHITECTURE.md`.
- Run `python3 scripts/build-plugin-manifests.py` (only the new artifact is
  written, and a second run writes nothing), then
  `scripts/check-plugin-manifests.py` and
  `scripts/check-sibling-commit-gates.py`.
- For touched docs, run `markdownlint-cli2` at the version pinned in
  `.github/workflows/ci.yml`. When it reports errors, run it on the same
  files extracted from `origin/main` with `.markdownlint.yaml` as the
  positive control: the same rules at shifted line numbers are pre-existing.

## Gemini CLI

- Gemini reads `gemini-extension.json` at the extension root, discovers
  `skills/<name>/SKILL.md` itself, and reads hooks only from
  `hooks/hooks.json`. praxis emits no `hooks/hooks.json` for it, so the
  extension is skills-only and no hook runs there; say so in the PR.
- Do not set `contextFileName` to `AGENTS.md`: that file is contributor
  guidance and would load into every Gemini session.
- Override the description for a skills-only host in the platform file
  (`extension_overrides` on the output, shaped like `plugin_overrides`): the
  shared description promises hooks that fire, and the gallery shows it.
- Gemini leaves `CLAUDE_PLUGIN_ROOT` unset, as Hermes does. When adding any
  host without it, grep `skills/*/SKILL.md` for the variable and update the
  affected-skill list in
  [skill-authoring.md → Step 5](skill-authoring.md#step-5-understand-host-differences).
  Adapting those bodies is a separate scope.

### Install proof in a throwaway HOME

Never install into your own `~/.gemini`, and give each install its own
throwaway `HOME`: a second install of `praxis` into the same `HOME` fails
as already installed, and a later skill count would read the first copy.

```bash
LOCAL=$(mktemp -d); REMOTE=$(mktemp -d)
HOME=$LOCAL gemini extensions validate <worktree> || echo "validate FAILED"
# A local path asks a folder-trust y/N that --consent does not cover;
# without input it hangs until the timeout.
echo y | HOME=$LOCAL timeout 120 gemini extensions install <worktree> --consent \
  || echo "local install FAILED rc=$?"
# The gallery path: the remote URL at the pushed branch.
HOME=$REMOTE timeout 180 gemini extensions install <repo-url> --ref <branch> --consent \
  || echo "remote install FAILED rc=$?"
for GH in "$LOCAL" "$REMOTE"; do
  HOME=$GH timeout 120 gemini skills list --all > "$GH/skills.log" 2>&1
  grep -c 'Location: .*/extensions/praxis/skills/' "$GH/skills.log"
  # skills only: this must fail in each home
  ls "$GH/.gemini/extensions/praxis/hooks/hooks.json" 2>&1 && echo "hooks.json FOUND in $GH"
done
ls skills/*/SKILL.md | wc -l   # each count above must match this one
```

- A `FAILED` line means that install proved nothing: fix it and rerun in a
  new `HOME`.
- Count `Location:` lines under `extensions/praxis/skills/`, not
  `[Enabled]`: Gemini lists its own built-in skills too. Compare against
  `skills/*/SKILL.md`, not `skills/*/`, since some directories hold no
  SKILL.md.
- The `hooks.json` check runs inside the loop so it reads both homes; a
  check after the loop sees only the last value of `$GH`. A `FOUND` line
  breaks the skills-only claim. The installed `gemini-extension.json` must
  also show the overridden description in both homes.
- **The gallery command without `--ref` installs the latest GitHub release,
  not the default branch.** A packaging fix reaches gallery users only once
  the release PR is merged and the release published. Say so in the PR body
  and merge briefing, keep the plain-URL install as an unverified item, and
  run it again after the release.

## CI downloads

`shellcheck`, `markdownlint` and the Python test job download release
assets from GitHub and sometimes fail with a 5xx. Grep the job log for
`curl: (22)` and the status code before reading the failure as a code
problem, then rerun the failed jobs (`gh run rerun <run-id> --failed`), at
most twice. `--log-failed` prints nothing while the run is still in progress.
