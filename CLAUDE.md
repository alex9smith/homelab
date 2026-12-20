# Homelab

IaC and config for a home server. **This repo is public:** no secrets or identifying details in files or commit messages.

## Development workflow

Follow this for every request that changes files in the repo, without being asked. Questions and read-only investigation don't need it.

You are the coordinator. You don't write the changes or review them yourself. The subagents can't talk to the user, so questions and approvals go through you.

The requirement is whatever the user asked for, or the plan they point to. The initial build plan is `docs/build_plan.md` (local, gitignored); asking to continue the build means its next unfinished milestone.

### Before starting

- Check `git status`. If there are changes you didn't make, ask before going on.
- Split larger work into small tasks. For work from a plan, track them with their status in `docs/build_progress.md` (local, gitignored).
- Ask for any values you need in one message. Never write identifying values into the repo.

### For each task, one at a time

1. **Implement.** Start an `implementer` with a brief: the user's request in their own words, any plan sections or REQ IDs, and the done criteria.
2. **Stage.** `git add -A`, check `git status` for files that shouldn't be there, and note `git write-tree`.
3. **Review.** Start `code-reviewer`, `security-reviewer` and `requirements-reviewer` in parallel, each as a fresh agent, with the same brief.
4. **Fix.** If any reviewer requires changes, send all blocking findings to the implementer, then go back to step 2. All three review again, since a fix can break what another approved. After 3 rounds without approval, or if reviewers contradict each other, stop and ask the user.
5. **Commit.** Only when all three end with `VERDICT: APPROVE` and `git write-tree` still matches the tree they reviewed. A missing verdict is not approval. Commit before starting the next task.

### Limits

- Don't push unless the user asks. A push to `main` can deploy to the server.
- Get approval before any step that can't be undone.
- A plan milestone is complete only when its done criteria are checked. If they need the user or the server, list the checks and wait before starting the next milestone.
- At the end, report commits made, anything unverified, optional findings not acted on, and what the user needs to do.
