# Docs

Main Branch is the system of record for businesses run with AI agents. Agents
run the work. You keep the business record and the keys: plain files in a
folder you own, saved with your approval. Session logs show what an agent did.
The business record shows what you decided.

Nothing publishes, spends, contacts a customer, or changes an account without
your say. This folder holds the references, contracts, plans, evidence, and
examples behind that, for owners and for coding agents.

Public product truth lives here. Per-event narratives live in `decisions/`,
and the changelog lives in `../CHANGELOG.md`.

## Start with your business

1. [Set up your business folder](beginner-setup.md).
2. [Follow a working day](working-day.md), from an owner question to a saved lesson the next session reads.
3. [Use the four operating loops](operator-loops.md) to see what a task needs next.

Check [runtime compatibility](compatibility.md) before choosing a production
workflow. Codex supports the daily loop; bet, ads, organic, site, and books
routes remain read-only planning.

For product principles and direction, read [ethos](ethos.md) and the
[roadmap](roadmap.md). Use the task references below when you need them.
Contributors should follow [the engine route](#contributing-to-the-engine).

## Set up or repair a folder

- [`beginner-setup.md`](beginner-setup.md) — install, first run, first decision.
- [`migrating.md`](migrating.md) — moving an older Main Branch layout forward.
- [`compatibility.md`](compatibility.md) — supported OS, runtime, and adapter matrix.
- [`repo-visibility-rubric.md`](repo-visibility-rubric.md) — public vs private repo guidance.

## Run business tasks

- [A working day](working-day.md): follow one question through a decision, approval, save, and the next morning.
- [`operator-loops.md`](operator-loops.md) — how operator work moves through Sense, Decide, Ship, Reflect.
- [`content-strategy.md`](content-strategy.md) — layered content, distribution, channel, account, person, push, and results model.
- [`playbooks.md`](playbooks.md) — reusable operating recipes and run records.
- [`offer-sharpening.md`](offer-sharpening.md) — the loop for making an offer clearer, more believable, and truer to the operator's voice.
- [`scheduled-data-sync.md`](scheduled-data-sync.md) — how to keep business data fresh on a schedule.
- [`usage.md`](usage.md) — `mb usage`: read local snapshots of your agents' weekly usage.
- [`role-cards.md`](role-cards.md) — role cards: tell each restarted agent what it is for (Claude Code and Codex).
- [`books.md`](books.md) — bookkeeping safety, hledger, and the private ledger vault model.
- [`library.md`](library.md) — `mb library`: what media exists, where, and whether a use is cleared.
- [`books-workflow.md`](books-workflow.md) — the statement-anchored books protocol inside a private hledger books repo.
- [`business-connections.md`](business-connections.md) — when to use frontmatter links, inline links, tags, data refs, or context.
- [`markdown-link-conventions.md`](markdown-link-conventions.md) — markdown and link rules.
- [`source-ingestion.md`](source-ingestion.md) — manifest-first privacy rail for transcripts, authenticated sources, and provider exports.
- [`issue-drafting.md`](issue-drafting.md) — privacy-safe `mb issue` flow.
- [`connect.md`](connect.md) — credentials: keys in the business's 1Password agent vault, read for one command with `op-exec run` (`mb connect` is retired).
- [`google.md`](google.md) — `mb google`: read-only Search Console and GA4 reads with the repo's Google sign-in.
- [`connection-model.md`](connection-model.md) — why agents use secrets without seeing them.
- [`feedback.md`](feedback.md) — `mb feedback`: log mb friction and self-logged refusals locally, roll them up weekly.
- [`session-excavation.md`](session-excavation.md) — turn transcripts, chat exports, and session logs into prioritized public-safe follow-ups.

## Machines that run your agents

- [Read-only checks](read-only-checks.md) — `mb machine doctor`, `mb machine update` (draft), and the `mb-homelab-*` skills: inspect the computer, install nothing, change no settings.
- [`machine-setup.md`](machine-setup.md) — an always-on box for your agents: concepts, machine picks, Ubuntu and Omarchy, first week.
- [`agent-box-starter.md`](agent-box-starter.md) — quick start inside one business's agent account: `hc`, memory protection for heavy builds, routines on systemd timers.

## Inspect schemas and contracts

- [`architecture/system-map.md`](architecture/system-map.md) — Mermaid-powered visual index of the Main Branch system, boundaries, and source docs.
- [`system-architecture.md`](system-architecture.md) — repo shapes, business primitives, boundaries, and schemas.
- [`business-file-contracts.md`](business-file-contracts.md) — what a useful business record must contain before an agent routes work from it.
- [`json-output-contract.md`](json-output-contract.md) — `mb --json` envelope.
- [`data-source-registry.md`](data-source-registry.md) — `type: data_source` records.
- [`child-repo-descriptors.md`](child-repo-descriptors.md) — `.mainbranch/repo.json`.
- [`fleet.md`](fleet.md) — `mb fleet`: read-only status of every site across your hubs.
- [`agent-policy.md`](agent-policy.md) — `agents.json` fields, the card rule, and what `mb agent check` proves and does not.
- [`checks-and-review-model.md`](checks-and-review-model.md) — local + CI + agent checks.
- [`delivery-truth.md`](delivery-truth.md) — acceptance ≠ delivery: message ids, delivery_state, webhook + reconcile, page on failure.
- [`provider-mutation-contract.md`](provider-mutation-contract.md) — preview → approve → apply → verify for external-account writes; sanitized plans, minimal scope, no private rows in git.
- [`operating-principles.md`](operating-principles.md) — the twelve principles, the decision rule, and the subagent operating contract.
- [`traffic-reconciliation.md`](traffic-reconciliation.md) — counting humans, not crawlers: the three layers, the crawler tell, the recipe.
- [`claude-code-invocation-contract.md`](claude-code-invocation-contract.md) — supported Claude Code path.
- [`release-simulations.md`](release-simulations.md) — release simulation manifest contract.

## Contributing to the engine

- [`agent-cold-start.md`](agent-cold-start.md) — public read order and progressive discovery contract for agents.
- [`oss-operating-checklist.md`](oss-operating-checklist.md) — public release / contributor checklist.
- [`dependency-choices.md`](dependency-choices.md) — adopted rails and dependency policy.
- [`supply-chain-policy.md`](supply-chain-policy.md) — PyPI publishing, GitHub Actions, dependency, and post-compromise rules.
- [`claude-code-runtime-dogfood.md`](claude-code-runtime-dogfood.md) — manual runtime smoke runbook.
- [`release-agent-contract.md`](release-agent-contract.md) — protocol for agents running release-bearing validation.
- [`post-release-alignment.md`](post-release-alignment.md) — post-release sweep, parallel work lanes, AI review ritual.
- [`agent-writing-style.md`](agent-writing-style.md) — writing rubric for agent-facing docs and reviews.
- [`google-ads-gtm-conversion-rubric.md`](google-ads-gtm-conversion-rubric.md) — paid-traffic conversion rubric.
- [`onboarding-progress.md`](onboarding-progress.md) — saved setup progress for runtime and tool authors.

## Product plans

- [`prd/`](prd/) — versioned PRDs (`v0-*.md`).
- [`prd/v0-7-machine-doctor.md`](prd/v0-7-machine-doctor.md) — design for `mb machine doctor`: manifest, check registry, JSON and exit codes. `mb machine doctor` reads a manifest (`--manifest`, or `/etc/mainbranch/machine.json`) but still reports incomplete verification.
- [`prd/v0-8-budget-view.md`](prd/v0-8-budget-view.md) — design for the read-only agent usage view; `mb usage` now ships it.
- Earlier PRDs: [`v0-2-agent-workflow-and-evals`](prd/v0-2-agent-workflow-and-evals.md) and [`v0-2-first-run-daily-briefing`](prd/v0-2-first-run-daily-briefing.md).

## Evidence

- [`reports/`](reports/) — dated dogfood, smoke, and review reports (`YYYY-MM-DD-*.md`) still linked from current docs; completed ones are in the archive.

## Examples and samples

- [`examples/`](examples/) — example fixtures and samples.

## Historical writing

[Archived docs](archive/index.md) retain superseded guidance with a reason and
a pointer to its replacement. They are not current operating instructions.
Completed evidence reports are archived there. Reports still linked from
decisions or current docs, and product decisions, keep their historical
locations.

## Naming convention

Under `docs/`:

- Markdown filenames are **lowercase kebab-case** by default.
- Filenames should name the document's job clearly enough that a fresh agent
  can classify it from the path. If a short product noun is ambiguous, make the
  title explicit, for example `Bookkeeping (mb books)`.
- The only all-caps exception under `docs/` is `docs/README.md`.
- Files under `docs/reports/` may begin with `YYYY-MM-DD-` (dated evidence).
- Files under `docs/prd/` use versioned lowercase names like
  `v0-3-agent-checkpoints.md`.
- Files under `docs/examples/` follow the default lowercase kebab-case rule.

Root-level conventional files keep their conventional uppercase form
(`README.md`, `CHANGELOG.md`, `LICENSE`, `CONTRIBUTING.md`, `SECURITY.md`,
`SUPPORT.md`, `AGENTS.md`, `CLAUDE.md`, `CODE_OF_CONDUCT.md`).

A lightweight check in `scripts/check.sh` fails when a new non-conventional
all-caps Markdown file appears under `docs/`.

## Categories at a glance

| Kind | Location | Example |
|---|---|---|
| Durable reference | `docs/*.md` | `docs/ethos.md` |
| Index | `docs/README.md` | this file |
| Architecture map | `docs/architecture/` | `docs/architecture/system-map.md` |
| Planned product shape | `docs/prd/` | `docs/prd/v0-3-agent-checkpoints.md` |
| Evidence and dogfood | `docs/reports/` | `docs/reports/2026-05-08-v0-3-11-release-transcript-review.md` |
| Examples and samples | `docs/examples/` | `docs/examples/grok-8-researched-brief.md` |
| Per-event narrative | `../decisions/` (outside `docs/`) | `decisions/2026-05-11-repo-setup-visibility-and-checks-model.md` |
| Public release log | `../CHANGELOG.md` | n/a |
