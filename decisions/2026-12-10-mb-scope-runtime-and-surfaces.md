---
type: decision
date: 2026-12-10
status: accepted
topic: what mb owns once a terminal runtime and an agent platform exist
linked_decisions:
  - decisions/2026-05-01-mb-cli-vs-agent-workflows-boundary.md
linked_docs:
  - docs/agent-box-starter.md
participants: [Devon, Claude]
tags: [product-boundary, agents, machine, scope]
---

# mb Scope: Business Tools

## Decision

`mb` owns business tools: the business CLI and its business skills, covering
repo shape, validation, status, bets and pushes, checkpoints, provider reads,
books and sites. It reports its own version in `mb doctor --json`
(`update.installed`) so an agent platform can check that every machine is
current. `mb update` keeps updating Main Branch itself. `mb start` (the
business router) and `mb usage` stay for now and are reviewed with the
measured-use check below.

`mb` does not build what a runtime or the owner's surface already provides:

- **Running agents is the terminal runtime's job.** On the reference setup that
  is `herdr-core` (`hc`): launch, kept terminals, messaging, restart and reboot
  recovery. `mb` builds no launcher or recovery. `mb agent up` is frozen and
  will be retired.
- **Agents belong to the agent platform.** Agent identity and memory (role
  cards and their loader), routines, the agents' own skills, and what the owner
  sees (fleet views, dashboards, the daily pulse, alarms and decision cards)
  belong to the agent platform the owner uses. `mb card`, `mb fleet`,
  `mb dashboard`, `mb pulse` and `mb automation` are frozen and will be
  retired. `mb role` and its session hook stay supported until the agent
  platform's loader has replaced them. `mb` may emit business facts as JSON for
  that platform or a watcher to read.
- **Secrets belong to a secret manager.** `mb connect` stays supported until
  kept commands read credentials from the environment, which any secret
  manager can fill (for example 1Password's `op run`). Then it is retired.
- **Updating the machine is the operator's job.** apt, Ubuntu Pro or macOS
  updates and mise belong to the machine's own tools. `mb machine update` is
  frozen and will be retired. `mb machine doctor` stays while its checks do not
  duplicate the agent platform's own doctor.
- **Operating the machine is the operator's job.** Watchers, routines, health
  checks and hosting stay with whoever runs the box. Patterns worth sharing
  come back into Main Branch as docs and skills.

## Why

The 1 May boundary already ruled out a daemon, scheduler or chat client. On
6 Nov, agent launch, recovery and machine updates moved into `mb` because nothing else owned
them. A dedicated terminal runtime and an owner surface now do that work every
day. Building the same thing in `mb` would duplicate them and tie `mb` to one
machine's setup. `mb` stays installable and useful for someone with neither.

## What Happens Next

- Frozen commands get no new features. Fixes are for security only. Their help
  text says where each job is going; what they print when run is unchanged.
- Kept commands learn to read credentials from the environment before
  `mb connect` is retired, and role cards keep working until the agent
  platform's loader has replaced the session hook.
- Use of every top-level command is measured for two weeks. Frozen commands,
  and any other command with no use, are then deprecated with a run-time
  notice for one release and removed in the next. Each removal is announced in
  the CHANGELOG.
- Machine doctor checks that name a specific runtime are made runtime-neutral
  when that code is next touched.
- This narrows the 1 May boundary decision: "runtime adapter wiring" there now
  means installing skills and hooks for a runtime, not launching or
  supervising agents.
