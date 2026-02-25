---
name: Atomic commits + Conventional Commits (scope required)
description: Enforce atomic commits and strict Conventional Commits with required scopes for this repo. Use when making commits, preparing PR titles for squash merges, or setting up release notes/semver automation.
---

# Skill: Atomic commits + Conventional Commits (scope required)

## When to use this skill (Required)
Invoke this skill whenever you:
- create or edit commits
- craft PR titles (squash merge)
- prepare release notes / changelog / version bumps
- restructure work into reviewable steps

## Workflow (Required)
1) Work on a branch:
   - feature/<topic> | fix/<topic> | refactor/<topic>
2) Produce atomic commits on the branch (rules below).
3) Open a PR.
4) Merge to main using Squash merge only.
   - PR title MUST follow the commit message spec (it becomes the squash commit subject).

## Atomic commit definition (Required)
A commit is atomic if it:
- implements ONE behavior change (one logical purpose)
- keeps repo usable:
  - at minimum, the main execution path runs (or a dry-run mode runs) without immediate crash
- does not mix unrelated concerns (feature + refactor + docs)

### Mandatory separation (Never mix in same commit)
- state schema / persistence changes (scope: state)
- retry/backoff/timeout policy changes (scope: retry)
- scheduling changes (scope: scheduler / launchd / cron)
- notification delivery changes (scope: bark)
- logging format/storage changes (scope: log)

### Suggested split patterns
- Step 1: introduce APIs/skeleton without behavior change -> refactor(<scope>)
- Step 2: implement behavior -> feat(<scope>) or fix(<scope>)
- Step 3: add reliability (retry/timeout/backoff) -> feat(retry) or fix(retry)
- Step 4: add docs -> docs(<scope>)

## Commit message spec (Strict / Required)
Format:
<type>(<scope>): <imperative summary>

### type (MUST be one of)
feat | fix | refactor | perf | docs | test | chore

### scope (REQUIRED, MUST be one of)
github | bark | scheduler | launchd | cron | retry | state | log | cli | core

### subject rules
- imperative mood: add/handle/detect/avoid/refactor/document
- <= 72 chars preferred
- no trailing period
- describe WHAT, not WHY

### breaking changes
If change breaks CLI behavior or state format compatibility:
<type>(<scope>)!: <summary>

## Commit body (Recommended; Required for risky changes)
Use this template for changes affecting daemon behavior, scheduling, state schema, retries:
Why:
How:
Risk:

## Examples (Good)
- feat(github): check latest release via GitHub API
- fix(retry): backoff on transient HTTP failures
- feat(bark): send notification with version and release URL
- fix(state): recover from corrupted JSON state file
- feat(launchd): generate plist for hourly schedule
- docs(cli): document config and launchd setup
- refactor(core): split watcher into github/state/notifier modules

## Examples (Bad)
- update stuff
- feat: add watcher                  (missing scope)
- feat(github) add watcher           (wrong separator)
- fix(state): and also refactor log  (mixed concerns)

## PR rules (Required)
- PR title MUST match commit subject format.
- PR description MUST include:
  - What changed (1–3 bullets)
  - How to validate (commands)
  - Risks / rollback notes (if any)
