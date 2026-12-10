---
type: decision
date: 2026-12-10
status: accepted
topic: what mb owns once a terminal runtime and an owner surface exist
linked_decisions:
  - decisions/2026-05-01-mb-cli-vs-agent-workflows-boundary.md
linked_docs:
  - docs/agent-box-starter.md
participants: [Devon, Claude]
tags: [product-boundary, agents, machine, scope]
---

# mb Scope: Business Tools, Role Data and Machine Updates

## Decision

`mb` owns three things:

1. **Business tools.** The business CLI and its skills: repo shape, validation,
   status, bets and pushes, checkpoints, the credential vault, provider reads,
   books and sites.
2. **Role data.** Role cards and agent roster rows, kept as portable data in
   the business repo (`mb role`). A runtime reads them; `mb` does not run them.
3. **Machine updates.** One command for anyone running an agent machine, with
   apt and Ubuntu Pro or macOS plus mise underneath (`mb machine update`), and
   the read-only `mb machine doctor`.

`mb` does not build what a runtime or the owner's surface already provides:

- **Running agents is the terminal runtime's job.** On the reference setup that
  is `herdr-core` (`hc`): launch, kept terminals, messaging, restart and reboot
  recovery. `mb` builds no launcher or recovery. `mb agent up` is frozen and
  will be retired.
- **What the owner sees is the owner surface's job.** Fleet views, dashboards,
  the daily pulse and alarms belong to whatever decision surface the owner
  uses. `mb fleet`, `mb dashboard`, `mb pulse` and `mb automation` are frozen.
  `mb` may emit business facts as JSON for that surface or a watcher to read.
- **Operating the machine is the operator's job.** Watchers, routines, health
  checks and hosting stay with whoever runs the box. Patterns worth sharing
  come back into Main Branch as docs and skills.

## Why

The 1 May boundary already ruled out a daemon, scheduler or chat client. On
6 Nov, agent launch and recovery moved into `mb` because nothing else owned
them. A dedicated terminal runtime and an owner surface now do that work every
day. Building the same thing in `mb` would duplicate them and tie `mb` to one
machine's setup. `mb` stays installable and useful for someone with neither.

## What Happens Next

- Frozen commands get no new features. Fixes are for security only.
- Use of every top-level command is measured for two weeks. Commands with no
  use are deprecated with a notice for one release, then removed. Each removal
  is announced in the CHANGELOG.
- Machine doctor checks that name a specific runtime are made runtime-neutral
  when that code is next touched.
