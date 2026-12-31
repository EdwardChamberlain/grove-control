# Agent instructions

Instructions for AI coding agents (Claude Code, Codex and others) working in
this repository. `CLAUDE.md` only points here, so this is the one agent file.

Anything a human contributor would also need (setup, branching model, commit
style, code style, testing, CI, coverage floors, PRs) lives in
[CONTRIBUTING.md](CONTRIBUTING.md). Read it before you start; this file only
adds what is specific to agents.

## GitHub is the source of truth

- **Work to an issue.** The issue captures intent and the PR captures the
  implementation, so find the issue before you start and link it from the PR
  (`Fixes #123`). If you are asked to do a task that has no issue, raise one
  first (the problem, the scope, what is out of scope and what done looks
  like), assign it to the user, and tell them, so the work is tracked and meets
  the assigned-issue rule in [Before You Start](CONTRIBUTING.md#before-you-start).
- **Keep state on GitHub.** Decisions, findings and follow-ups belong in the
  issue, the PR description or PR comments, not only in chat or local files,
  which are lost when the session ends. Raise an issue for anything out of scope
  that you notice. If GitHub and your notes disagree, GitHub wins.

## Pre-v1: build the best product, not the most compatible one

Grove Control is pre-v1. We have very little commitment to legacy behaviour, and
users are expected to move to the latest supported way of working. Every legacy
path is code we must read, test and maintain, so the default answer to "should
we keep supporting the old way?" is no.

- **No legacy support.** Do not write code, fallbacks, shims, adapters or
  decisions to keep old data models, database schemas, file formats, API shapes,
  config keys or working methods alive. Change the model and update the callers,
  tests and docs. Remove a legacy path only when the issue covers it; otherwise raise
  an issue for it. Schema, migration and auth changes
  still need approval first (see [When to stop and ask](#when-to-stop-and-ask)).
  Dropping a legacy path never means leaving users stranded: when a change to
  the schema, a file format or stored data affects existing installs, ship a
  migration that carries their data forward, so they can upgrade and keep
  working. Migrate once and have the code support only the new shape; do not
  keep a legacy read path alongside it.
  Record any user-visible breaking change in the changelog so users know what to
  update.
- **Be explicit about what changes for users.** When you drop a supported
  pathway or change a workflow or interaction, say so plainly in the issue, the
  PR description (tick "Breaking change" in the template and, under Additional
  Notes, say what stopped working and what to do instead) and the changelog
  entry. Never remove or change user-facing behaviour silently or as a side
  effect of a refactor.
- **Expect current tools, used correctly.** Assume users run the latest version
  of their tools (for example an up-to-date slicer) and set them up properly
  (materials, profiles and so on). Do not add workarounds for outdated versions
  or misconfiguration. Validate input and fail with a clear, actionable message
  instead of guessing.
- **Follow industry practice.** Support the mainstream tools and conventional
  workflows people already use, not a niche or custom toolchain, and do not
  require users to adopt a bespoke way of working. If a design only suits us,
  reconsider it. Orca Slicer and Bambu Studio are examples of the mainstream
  tools we mean.
- **One canonical way per action.** For each thing a user might want to do,
  build a single, clear, supported method. Do not add alternative routes, modes
  or options for the same outcome.
- **Simple, general rules.** Behaviour should follow one clear rule a user can
  state in a sentence (for example "prints are dispatched in the order they were
  queued"), not a stack of exceptions, modes and conditions. Do not add special
  cases for particular filaments, printers, vendors or files; if something does
  not fit, find a better general rule that covers the whole class. If you cannot
  explain the behaviour simply, the design is wrong.
- **MVP and no bloat.** Build the smallest useful version. Avoid niche features
  and speculative flexibility. Prefer clear, reliable, testable code over clever
  or configurable code, and apply the
  [Product Direction](CONTRIBUTING.md#product-direction) questions.

## Branch names

Name branches `<agent>/<type>/<short-kebab-summary>`, where `<agent>` is the
agent responsible for the work: `claude/` for Claude, `codex/` for Codex, and so
on. Use your own name, never another agent's. Types and the summary format are
in [Branch Naming](CONTRIBUTING.md#branch-naming).

```text
claude/feat/spool-usage-chart
claude/scratch/mqtt-reconnect-investigation
codex/fix/queue-bulk-delete-403
```

Never use random or generated names such as `claude/trusting-edison-11syu7`. If
the environment assigns a branch name you cannot change, use it and put the
description in the PR title instead.

## Pull requests

Every change follows the same order: issue → draft PR → independent review →
fix the findings → mark the PR ready → maintainer review and merge.

- **The agent** raises the issue (if there is none), implements the solution,
  opens the draft PR, gets the independent review, fixes its findings and marks
  the PR ready.
- **The maintainer** reviews the ready PR and merges it.
- Open every PR as a draft. This replaces the "not a draft" rule for human
  contributors in
  [Opening the Pull Request](CONTRIBUTING.md#opening-the-pull-request).
- Mark the PR ready when you believe it is ready for human review: the work in
  the issue is complete, the posted [review](#code-review) covers every change
  and its findings are dealt with, any review comments from people are
  addressed, CI is green and there are no conflicts with `dev`.
- A ready PR should expect to be merged if the maintainer is satisfied with it,
  so do not leave known work outstanding. If it stops being ready (more changes
  are needed, CI fails or it conflicts with `dev`), convert it back to draft
  before you do anything else.
- Approve or merge a PR only when the user has explicitly asked you to do so for
  that PR. Consent for one PR does not carry over to the next.

## Code review

Never review your own work. You wrote it, so you will tend to see what you meant
rather than what is there. Have an independent subagent do a first-pass review
before a human steps in. A single reviewer and a single pass is enough; this is
the start of the review process, not the end of it.

- **When:** push your branch, open the draft PR, have it reviewed and post the
  review on it. Review again whenever you push a commit after the last reviewed
  one. A merge of the base branch that Git completed on its own does not count;
  one with hand-resolved conflicts or other edits does
  (`git show --remerge-diff --format= <sha>` prints nothing for a clean merge).
  Review the whole branch diff against
  `origin/dev`, not only the latest commit. A PR is ready for a human only when
  the latest posted review covers every change since `dev` that `dev` does not
  already have.
- **Use a fresh subagent.** Start it with no shared context (do not fork
  yourself) and make it read-only. If your tooling has no subagents, say so and
  ask the user how to get an independent review instead of reviewing it
  yourself.
- **Brief it neutrally.** Give it only the issue URL (it reads the issue
  itself), the branch and base, and a pointer to this file and
  [CONTRIBUTING.md](CONTRIBUTING.md) as the standard to review against,
  including the Pre-v1 rules above and the
  [Product Direction](CONTRIBUTING.md#product-direction) questions. Do not hand
  it your reasoning, your justifications or a list of things you think are fine,
  and do not ask it to confirm the work is good.
- **Keep it on topic, with evidence.** The review covers only this diff and what
  it affects: correctness bugs, missing or weak tests, scope beyond the issue,
  legacy paths or special cases, and breaking changes that are not called out.
  Every finding must give the `file:line`, what is wrong, and a concrete failure
  scenario or the rule it breaks. Drop style preferences, speculation and
  anything that cannot be backed up. "No findings" is a valid result.
- **Separate product questions.** Whether something belongs in the product is
  the maintainer's decision, not the reviewer's. The reviewer checks the diff
  against the issue's scope (including its "Out of scope" list) and the Product
  Direction questions. Where the change adds behaviour, options or complexity
  the issue did not call for, it lists these under "Questions for a human"
  instead of ruling on them, and does not guess at intent the issue leaves
  unstated. If the issue is too vague to judge scope, that is itself a question
  for a human.
- **Post the review on GitHub.** The subagent is read-only, so post its
  review verbatim as a PR comment, headed "Automated first-pass review
  (independent subagent), commit `<sha>`" and followed by any attribution footer your instructions require. Do not summarise it or leave
  findings out. Post each re-review as a new comment. This is the evidence that the
  review happened and is how it is traced.
- **Act on the findings.** Verify each one before acting on it. Fix what is
  valid. If you disagree with a finding, reply on the PR with why rather than
  dropping it silently. Raise an issue for valid findings that are out of scope,
  and link the review comment's "Questions for a human" from the PR description
  under Additional Notes (link, do not copy) so the maintainer sees them.
- **The subagent review is not an approval.** It does not replace the user or a
  maintainer reviewing the PR, and the rule on approving and merging above still
  applies.

## Before you push

Work through the [pre-push checklist](CONTRIBUTING.md#pre-push-checklist) and
write commit messages in the [conventional style](CONTRIBUTING.md#commit-messages).
The items agents most often miss:

- **Changelog:** add a bullet under `## Unreleased` in `CHANGELOG.md` for any
  user-visible change ([Changelog](CONTRIBUTING.md#changelog)).
- **User-facing strings:** add each new string to every locale file, never
  hardcode visible text ([i18n](CONTRIBUTING.md#internationalization-i18n)).
- **Independent review:** once the draft PR is open, have a subagent review the
  pushed branch, post the review on the PR and fix the findings before you take
  it out of draft (see [Code review](#code-review)).

## When to stop and ask

Ask the user before you:

- lower a coverage floor, add a coverage exclusion, or skip, disable or delete a
  test to get a check passing;
- change CI workflows (`.github/workflows/`), release tooling, `VERSION`, or
  the security-advisory allowances;
- add, remove or upgrade a dependency;
- change the database schema or migrations, or the authentication and
  permission model;
- add a compatibility path, special case or niche feature (say what it
  supports, why, and what it would cost to maintain);
- do anything destructive or hard to reverse: force-pushing a branch you did
  not create, deleting branches or data, rewriting shared history;
- expand the scope beyond what was asked, or when the request conflicts with
  something in these docs.

If a request is ambiguous in a way that changes what you would build, ask
instead of guessing.

Always ask when you can see a better route than the one requested, or when a
design choice is open (a migration, a schema change, a breaking change, whether
to keep or drop legacy behaviour). Do not steer around a design choice, or pick
the cheaper path, to avoid asking. The goal is better software, not more
autonomous working.
