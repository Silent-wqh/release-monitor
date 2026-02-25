# Project guidance (keep this file small)

## Important
When you are going to create commits, edit commit messages, prepare PR titles for squash merges, or work on releases/changelog/semver:
- Invoke the skill: "Atomic commits + Conventional Commits (scope required)"
- Follow its commit splitting and message rules strictly.

## Branching + merge
- Work on branches: feature/*, fix/*, refactor/*
- Merge to main using Squash merge; PR title must be a valid Conventional Commit subject.

## Validation (edit to your repo’s real command)
Before committing, run a minimal validation path (e.g. dry-run mode):
- python -m watcher --dry-run
