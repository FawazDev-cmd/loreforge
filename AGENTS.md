# LoreForge agent instructions

Before substantive work, read these files in order:

1. [Project context](docs/agent/PROJECT_CONTEXT.md)
2. [Current task](docs/agent/CURRENT_TASK.md)
3. [Decisions](docs/agent/DECISIONS.md)
4. [Change log](docs/agent/CHANGELOG.md)

- Verify the repository root, branch, full HEAD SHA, and `git status --short --branch`. Inspect the relevant source, configuration templates, and tests before editing. Reconcile stale notes against current source and the user's instructions.
- Work within the authorized scope on a feature branch. Preserve existing work and avoid unrelated changes. Keep `main` untouched. Never reset, force-push, or discard someone else's changes. Commit, push, or deploy only with explicit authorization.
- Never expose secrets, credentials, personal information, or private data in tracked files, reports, or tool output. Use public templates such as `.env.example` for configuration names. Keep local environment values and machine-specific settings out of tracked context.
- Preserve reproducibility. Record the exact revision, dependency and model versions, input provenance, commands, and meaningful run settings for measurements. Keep verified observations, proposed choices, and unknowns distinct. Never fabricate labels, results, or validation.
- Run validation appropriate to the authorized change. Review the scoped diff and report what ran, what passed, and what remains unverified. After verified changes, update `CURRENT_TASK.md` and `CHANGELOG.md`; record durable decisions in `DECISIONS.md` when they change.
- Report concise plain-English summaries with technical evidence. Include relevant file paths, commands or checks, observed outcomes, and any blockers or assumptions.
