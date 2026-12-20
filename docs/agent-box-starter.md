# Agent Box Starter: `hc`, Claude Code or Antigravity, and Routines

This is the quick start for running agents on an always-on Linux box, such as
a mini PC running Ubuntu. Your agents stay alive when your laptop lid closes,
survive heavy builds without taking each other down, run scheduled routines
through the operating system instead of in-session loops, and can move between
Claude Code, Google Antigravity (`agy`) and Codex without rewiring.

[`machine-setup.md`](machine-setup.md) explains the full model: accounts,
backups, hardening and updates. This page is the hands-on path for one
business's agents.

Replace every placeholder such as `<admin>`, `<agent-user>`, `<host>`,
`<workspace>`, `<role>` and `<slug>` with your own names.

---

## 1. Accounts: one admin, one agent account per business

The box has two kinds of Linux account, as
[`machine-setup.md`](machine-setup.md#admin-account-and-agent-accounts)
describes:

- **Your admin account (`<admin>`)** is the only one with `sudo`. It installs
  system packages, creates users and runs the few root steps below.
- **One agent account per business (`<agent-user>`)** runs that business's
  agents. It never has `sudo`. Everything from Section 2 on runs as this
  account, and each business repeats it in its own account.

Running a single business? Still give its agents their own account, apart from
your admin account.

Do these root steps once per agent account, from the admin account:

1. **Tailscale:** install it and sign in, so you can reach the box from your
   laptop or phone without opening router ports. Use Tailscale as the network
   only and log in with OpenSSH, key only, not Tailscale's own SSH feature
   (see [machine setup](machine-setup.md)).
2. **User lingering:** keep the agent account's background services running
   after everyone disconnects:

   ```bash
   sudo loginctl enable-linger <agent-user>
   loginctl show-user <agent-user> -p Linger
   ```

   > **Why this matters:** By default, Linux stops a user's `systemd --user`
   > manager when their last session closes. Without `Linger=yes`, closing your
   > terminal kills the account's `hc` server, every running agent and every
   > user timer.

3. **Lower swap aggressiveness (`vm.swappiness=10`)**, once for the whole box,
   so active agent memory stays in RAM while swap stays available as a safety
   net:

   ```bash
   printf 'vm.swappiness=10\n' | sudo tee /etc/sysctl.d/99-agent-box-swap.conf >/dev/null
   sudo sysctl --system
   sysctl vm.swappiness
   ```

   > **Why this matters:** Ubuntu's default `vm.swappiness=60` pushes idle
   > agent processes into swap early, which makes attaching and tool calls feel
   > sluggish. `10` keeps sessions responsive without turning swap off.

Inside the agent account, install `mise` for runtimes and agent CLIs, so Node,
Python and the CLIs live under that account's `~/.local/share/mise` instead of
fighting system package versions.

Work in the agent account through a real login (SSH in as `<agent-user>`, or
`machinectl shell <agent-user>@` from the admin account), so its
`systemd --user` manager and D-Bus session are set up. `sudo -u` alone does not
give you either.

---

## 2. Persistent agent runtime with `herdr-core` (`hc`)

`herdr-core` (`hc`) keeps your terminals and coding agents running in the
background, so you can disconnect, switch devices and pick up the same session
later.

### Install and verify `hc`

Install the `hc` binary (through your package manager, a release download, or
`hc update` once installed), then verify it from a **clean login shell** in the
agent account, not from inside an already running coding agent:

```bash
hc --version
hc server status
```

> **Why this matters:** Starting a fresh `hc` core from inside an existing
> coding agent can leak that agent's environment variables into every terminal
> `hc` later starts. In `hc 0.1.23`, `hc server restart` keeps running programs
> alive and **reuses the core's existing environment** (the `hc-hold-*.service`
> unit stays). To refresh the core's environment, stop and start it
> (`hc server stop`, then `hc server start` from a clean login shell) instead of
> `hc server restart`.

### Start a persistent named role

Give each long-lived agent a short lowercase role name (`<role>`, 1 to 32
characters of `a-z`, `0-9`, `-`, `_`) and start it in the background:

```bash
hc run --bg --keep --no-parent --name <role> --cwd /home/<agent-user>/<workspace> -- claude
```

What each flag does:

- `--bg`: start the terminal and return your prompt straight away.
- `--keep`: keep the terminal recoverable if its program exits or the server
  parks and restarts.
- `--no-parent`: detach it from your current shell, so it is a standing role
  and not a child of your session.
- `--name <role>`: a stable name you can attach to or wake from timers.
- `--cwd <path>`: start the agent in the workspace it owns.

### Attach from any terminal, laptop or phone

The terminal lives on `<host>`, so you can reach it from anywhere with
OpenSSH over your tailnet (or from a Herdr client):

```bash
# List live terminals
hc ls

# Attach (press Ctrl+\ to detach without stopping the agent)
hc attach <role>

# Watch read-only, without typing or resizing the pane
hc attach --observe <role>

# Print the current screen plus 50 lines of scrollback
hc read <role> --lines 50
```

> **Tip:** `Ctrl+\` detaches and leaves the agent running. Don't use `Ctrl+C`
> or `/exit` unless you mean to interrupt or stop the agent.

### Coordinating agents from scripts or sibling roles

`hc` has structured commands for checking status and passing messages without
`sleep` loops:

```bash
# Live address, foreground process and state (idle | done | working | blocked)
hc get <role> --json

# Type a prompt only when the agent is idle (`--` before the target keeps dash-leading text safe)
hc send --if idle -- <address> "Check git status and summarize open changes."

# Wait until a terminal finishes its current turn
hc wait <role>

# Read the result
hc read <role> --lines 80
```

Two rules for automation:

1. **Use `hc get <role> --json`, not `hc ls --json`, before sending.**
   `hc ls --json` is a summary; `hc get` gives the live terminal address (such
   as `t3`), the foreground process and the exact state.
2. **Strip `HC_*` variables in automated callers.** A script or timer that
   inherits `HC_*` variables (`HC_SCOPE`, `HC_TERMINAL_ID`,
   `HC_TERMINAL_SOCKET`) makes `hc` treat the call as coming from a parent
   terminal and add parent tags or notifications. systemd's
   `UnsetEnvironment=` does **not** expand wildcards, so list the names in
   full (for example
   `UnsetEnvironment=HC_SCOPE HC_TERMINAL_ID HC_TERMINAL_SOCKET HC_TERMINAL HC_SESSION`),
   or clear them in the wrapper script.

---

## 3. OOM protection: never lose every agent to one heavy build

> **Why this matters:** `herdr-core` holds every terminal inside one transient
> systemd unit (`hc-hold-<hash>.service`). `hc` sets `OOMPolicy=continue`, but
> that only covers the kernel OOM killer. On current Ubuntu, **`systemd-oomd`**
> watches the whole `user@<uid>.service` tree and kills an entire leaf cgroup
> when memory pressure stays high. If one heavy `npm test`, browser suite or
> build runs inside `hc-hold` and spikes memory, `systemd-oomd` can kill every
> standing agent at once.

The fix has two halves. **Install both.**

### Half 1: deprioritize `hc-hold` with a systemd drop-in

In the agent account, create a prefix drop-in so `systemd-oomd` avoids
`hc-hold-<hash>.service` when sibling scopes exist:

```bash
install -d -m 0700 ~/.config/systemd/user/hc-hold-.service.d
cat <<'EOF' > ~/.config/systemd/user/hc-hold-.service.d/10-oom.conf
[Service]
ManagedOOMPreference=avoid
EOF
chmod 0644 ~/.config/systemd/user/hc-hold-.service.d/10-oom.conf
systemctl --user daemon-reload
```

Two details:

- **When it takes effect:** in `hc 0.1.23`, `hc server restart` keeps the
  existing `hc-hold-*.service` unit, so it does **not** apply the drop-in. The
  unit has to be recreated, by a planned `hc server stop` and `hc server start`
  or by a reboot. Don't stop a live `hc` core unattended: stopping it parks
  `--keep` terminals and ends the rest.
- **systemd 259 runtime gotcha:** `systemctl --user set-property --runtime
  <unit> ManagedOOMPreference=avoid` on a running unit updates systemd's
  record *without* writing the kernel's `user.oomd_avoid` cgroup attribute. Use
  the drop-in above, and check the attribute after the next planned stop and
  start or reboot (Section 7, check 5).

### Half 2: run heavy builds, tests and short-lived lanes in their own scope

`ManagedOOMPreference=avoid` only protects standing roles if heavy work runs in
**separate sibling scopes** that `systemd-oomd` can kill first. If `hc-hold` is
the only large cgroup, it is still the one killed.

Wrap heavy work in `systemd-run --user --scope` with a memory cap:

```bash
# A heavy build or test suite in its own 4 GiB scope
systemd-run --user --scope -p MemoryMax=4G -p ManagedOOMPreference=none \
  --unit="hc-lane-test-suite-$$" -- npm test

# A short-lived coding lane started through hc, with its memory outside hc-hold
hc run --bg --name lane-<slug> --cwd /home/<agent-user>/<workspace> -- \
  systemd-run --user --scope -p MemoryMax=4G -p ManagedOOMPreference=none \
  --unit="hc-lane-<slug>-$$" -- claude
```

The command runs in `hc-lane-<slug>-<pid>.scope` with `MemoryMax=4G` and no
OOM protection. Its terminal stays attached to `hc`, while its memory lives in
a separate leaf cgroup that can be killed on its own.

**Rule of thumb:** keep standing roles (your main assistant or orchestrator)
directly inside `hc-hold`, so they get the `avoid` protection. Wrap short-lived
workers, heavy builds and browser or test runners in their own scope.

---

## 4. Claude Code with Remote Control today, Antigravity (`agy`) or Codex later

### Today: Claude Code inside `hc` with Remote Control

Start your main Claude Code role inside `hc`:

```bash
hc run --bg --keep --no-parent --name assistant --cwd /home/<agent-user>/<workspace> -- claude
```

Then reach the same live session whichever way suits you:

- **Claude Remote Control:** turn on Remote Control inside the Claude session
  to follow and reply from your phone or browser.
- **Any terminal over SSH:** `ssh <agent-user>@<host> -t hc attach assistant`.
- **The Herdr app (desktop or mobile):** connect to `<agent-user>@<host>` with
  OpenSSH over your tailnet to see the account's named roles side by side.

When you close your laptop or change networks, the process on `<host>` never
notices.

### Later: moving a role to Antigravity (`agy`) or Codex

The lasting parts (the `hc` role name, the workspace folder, OOM scopes and
timers) live **outside** the model CLI, so moving a role to another CLI needs
no other change.

A name belongs to one live terminal at a time, so retire the current one first,
at a quiet moment when the role isn't mid-task. This ends that agent's session;
its CLI keeps its own history if you want to resume it later.

```bash
hc kill <role>   # end the current program
hc rm <role>     # free the name

# Same workspace, same role name, different CLI
hc run --bg --keep --no-parent --name <role> --cwd /home/<agent-user>/<workspace> -- agy
# or:
hc run --bg --keep --no-parent --name <role> --cwd /home/<agent-user>/<workspace> -- codex
```

`hc attach <role>`, `hc read <role>` and every timer that wakes `<role>` keep
working unchanged.

### Antigravity on Linux: D-Bus session and unlocked keyring

On Linux, `agy` can store its sign-in in the Secret Service keyring (such as
`gnome-keyring`). That needs **both** an active user D-Bus session
(`XDG_RUNTIME_DIR` and `DBUS_SESSION_BUS_ADDRESS`) **and** an unlocked keyring.
When a respawned shell, SSH command or `hc` terminal runs without
`DBUS_SESSION_BUS_ADDRESS`, `agy` has been seen falling back to empty file
storage and looking signed out, though its sign-in is still in the keyring.

Check both variables before starting `hc` or `agy`:

```bash
printf 'XDG_RUNTIME_DIR=%s\nDBUS_SESSION_BUS_ADDRESS=%s\n' \
  "${XDG_RUNTIME_DIR:-MISSING}" "${DBUS_SESSION_BUS_ADDRESS:-MISSING}"
```

Expected on Ubuntu:

- `XDG_RUNTIME_DIR=/run/user/<uid>`
- `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/<uid>/bus`

`loginctl enable-linger` alone does **not** unlock the keyring. Headless SSH
logins and sessions after a reboot still need a PAM keyring unlock or an
explicit unlock before `agy` can read its sign-in. Don't clear
`XDG_RUNTIME_DIR` or `DBUS_SESSION_BUS_ADDRESS` (for example with `env -i`) in
shells that start `agy`, and start `hc` from a session where D-Bus is active
and the keyring is unlocked.

---

## 5. Routines that survive restarts: `systemd --user` timers

### Why not schedule inside the agent

It is tempting to schedule recurring work inside the agent, with Claude's
`/loop` or `CronCreate` or a chat bot framework. Avoid that for anything you
rely on:

- **In-session schedules die with the session.** A CLI upgrade, crash, OOM
  kill, reboot or fresh restart wipes them silently unless someone re-arms them.
- **Quota pauses break them.** When the model hits a limit, an in-session
  scheduler spins against the limit or drops the job.
- **They tie you to one CLI.** A Claude `/loop` doesn't follow the role to
  `agy` or Codex.

A `systemd --user` timer keeps the schedule in Linux. It costs no tokens while
idle, survives reboots, shows in `systemctl --user list-timers`, and wakes
whichever CLI currently runs `<role>`.

### A wake script and a timer

1. Save a small wake script as `~/.local/bin/wake-role` in the agent account.
   Create the folder first on a fresh account:

   ```bash
   install -d -m 0755 ~/.local/bin
   ```


   ```sh
   #!/bin/sh
   # wake-role ROLE PROMPT_FILE STOP_FILE: type the prompt into ROLE when it is ready.
   # Exit 75 means "skipped on purpose": paused, busy, not an agent, or gone.
   set -u
   role=$1 prompt=$2 stop=$3
   hc=$HOME/.local/bin/hc
   [ -x "$hc" ] || { echo "wake-role: $hc not found" >&2; exit 1; }
   if [ -e "$stop" ] || [ -L "$stop" ]; then exit 75; fi
   if [ ! -f "$prompt" ] || [ -L "$prompt" ]; then
     echo "wake-role: prompt file is missing or a link" >&2; exit 1
   fi
   # Never pass a parent terminal's identity to hc.
   for v in $(env | sed -n 's/^\(HC_[A-Za-z0-9_]*\)=.*/\1/p'); do unset "$v"; done

   # Print "<address> <state>" only for a live agent named ROLE that is ready for input.
   ready() {
     "$hc" get "$1" --json 2>/dev/null | python3 -c '
   import json, re, sys
   try:
       d = json.load(sys.stdin)
   except ValueError:
       sys.exit(1)
   state = (d.get("status") or {}).get("state")
   program = (d.get("foreground") or {}).get("name", "")
   if (d.get("state") == "live" and d.get("name") == sys.argv[1]
           and re.fullmatch(r"t[0-9][0-9a-z]{0,7}", d.get("address", ""))
           and program not in ("", "sh", "bash", "zsh", "dash", "fish")
           and state in ("idle", "done")):
       print(d["address"], state)
   else:
       sys.exit(1)' "$role"
   }

   found=$(ready "$role") || exit 75
   addr=${found% *} state=${found#* }
   text=$(cat "$prompt")
   if [ "$state" = idle ]; then
     "$hc" send --if idle -- "$addr" "$text" >/dev/null || exit 75
   else
     # hc send can't wait for "done" itself, so check once more just before sending.
     ready "$addr" >/dev/null || exit 75
     "$hc" send -- "$addr" "$text" >/dev/null || exit 75
   fi
   ```

   ```bash
   chmod 0755 ~/.local/bin/wake-role
   ```

   The script only types into a live agent that is `idle` or `done`. Claude
   Code, Codex and `agy` sit in `done` after their first turn. A role that is
   working, blocked, gone, or has dropped back to a bare shell is skipped with
   exit `75`. For `idle`, `hc send --if idle` makes the check and the send one
   step. For `done` they are two steps: the script checks again just before
   sending, which narrows the gap but can't close it, so a turn that starts in
   between can still receive the prompt.

2. Write a short, single-purpose prompt file. Its text is typed straight into
   the agent, so make it readable and writable by the agent account only:

   ```bash
   install -d -m 0700 ~/.local/state/routines/prompts
   cat <<'EOF' > ~/.local/state/routines/prompts/morning-brief.txt
   Run your morning check: review git status, open PRs and failed user timers, then write a 5-line summary.
   EOF
   chmod 0600 ~/.local/state/routines/prompts/morning-brief.txt
   ```

3. Add a service and a timer:

   ```bash
   cat <<'EOF' > ~/.config/systemd/user/wake-morning-brief.service
   [Unit]
   Description=Wake the assistant role for the morning brief

   [Service]
   Type=oneshot
   Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
   TimeoutStartSec=2min
   UnsetEnvironment=HC_SCOPE HC_TERMINAL_ID HC_TERMINAL_SOCKET HC_TERMINAL HC_SESSION
   ExecStart=%h/.local/bin/wake-role assistant %h/.local/state/routines/prompts/morning-brief.txt %h/.local/state/routines/STOP
   SuccessExitStatus=75
   EOF

   cat <<'EOF' > ~/.config/systemd/user/wake-morning-brief.timer
   [Unit]
   Description=Morning brief, weekdays at 08:00

   [Timer]
   OnCalendar=Mon..Fri *-*-* 08:00:00

   [Install]
   WantedBy=timers.target
   EOF

   systemd-analyze --user verify ~/.config/systemd/user/wake-morning-brief.service ~/.config/systemd/user/wake-morning-brief.timer
   systemctl --user daemon-reload
   systemctl --user enable --now wake-morning-brief.timer
   ```

   `SuccessExitStatus=75` means a skipped tick (paused, busy or gone) doesn't
   show as a timer failure. systemd's user `PATH` leaves out `~/.local/bin`, so
   the unit sets it.

4. Inspect, pause or remove routines at any time:

   ```bash
   # Timers and their next run
   systemctl --user list-timers 'wake-*'

   # Pause future wakes, then resume
   touch ~/.local/state/routines/STOP
   rm -f ~/.local/state/routines/STOP

   # Remove a routine
   systemctl --user disable --now wake-morning-brief.timer
   rm ~/.config/systemd/user/wake-morning-brief.{service,timer}
   systemctl --user daemon-reload
   ```

The STOP file pauses future wakes only. It doesn't cancel a wake already
running or stop a turn in progress. Moving `assistant` from Claude to `agy`
needs no timer change, because the timer wakes the role by name.

---

## 6. Optional: a calmer control surface (Steer preview)

With Sections 1 to 5 running, the box is complete. You don't need another
interface to get real work done.

When you want something calmer than raw terminal panes on your phone or
browser, **Steer** is designed to sit on top of `hc` and your timers without
replacing either:

- **Decision cards:** agents send a short card when they need an approval, a
  taste call or a priority, and keep working quietly otherwise.
- **A deck for quiet times:** when no decision is waiting, Steer shows short
  prompts and reminders you can upvote, downvote and tune.
- **Mobile notifications** only when a role is really waiting on you.

Steer is being packaged as a standalone release, so you can add it later
without changing your `hc` roles, workspaces or timers.

---

## 7. Day-1 checks and troubleshooting

Run these checks in the agent account once the box is set up. None of them
changes settings or restarts agents. Check 4 starts a short test scope and
removes it again; the others only read.

### Checks

1. **Lingering is on:**
   ```bash
   loginctl show-user "$USER" -p Linger
   ```
   *Good:* `Linger=yes`.

2. **Memory and swappiness:**
   ```bash
   sysctl vm.swappiness && free -h
   ```
   *Good:* `vm.swappiness = 10`, swap configured, plenty of RAM available.

3. **The `hc` server and named roles are live:**
   ```bash
   hc server status && hc ls
   hc get <role> --json
   ```
   *Good:* the server is running, and `<role>` has a live `t...` address, a
   non-shell foreground process and state `idle` or `done`.

4. **Per-lane memory scopes work:**
   ```bash
   systemd-run --user --scope -q -p MemoryMax=256M -p ManagedOOMPreference=none \
     --unit="hc-lane-oom-verify-$$" -- python3 -c '
   import os
   cg = open("/proc/self/cgroup").read().strip().split(":", 2)[2]
   p = "/sys/fs/cgroup" + cg
   print("cgroup:", p)
   print("memory.max:", open(p + "/memory.max").read().strip())
   print("xattrs:", {k: os.getxattr(p, k) for k in os.listxattr(p)})
   '
   ```
   *Good:* `cgroup` ends in `/app.slice/hc-lane-oom-verify-<pid>.scope` (not
   `hc-hold-*.service`), `memory.max` is `268435456`, and `xattrs` doesn't
   include `user.oomd_avoid`.

5. **`hc-hold` OOM preference is active** (check after your next planned
   `hc server stop` and `start`, or a reboot):
   ```bash
   unit=$(systemctl --user list-units --type=service --state=running --no-legend 'hc-hold-*.service' | awk 'NR==1{print $1}')
   systemctl --user show "$unit" -p DropInPaths -p ManagedOOMPreference -p ControlGroup
   cg=$(systemctl --user show "$unit" -p ControlGroup --value)
   python3 -c "import os, sys; p='/sys/fs/cgroup'+sys.argv[1]; print({k: os.getxattr(p, k) for k in os.listxattr(p)})" "$cg"
   ```
   *Good:* `DropInPaths` lists `.../hc-hold-.service.d/10-oom.conf`,
   `ManagedOOMPreference=avoid`, and the attributes include
   `{'user.oomd_avoid': b'1'}`.

6. **Routine units pass `systemd-analyze`:**
   ```bash
   systemd-analyze --user verify ~/.config/systemd/user/wake-*.service ~/.config/systemd/user/wake-*.timer
   ```
   *Good:* exits `0` with no errors.

7. **Routines are scheduled and running cleanly:**
   ```bash
   systemctl --user list-timers 'wake-*'
   journalctl --user -u 'wake-*' -n 20 --no-pager
   ```
   *Good:* each timer shows a `NEXT` time, and recent runs show no unit
   failures.

### Common problems

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| Every agent died when you closed SSH | `Linger=no` on the agent account | From the admin account, run `sudo loginctl enable-linger <agent-user>` and check `Linger=yes`. |
| `agy` says you are signed out in a respawned terminal | Missing D-Bus variables (`XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS`), or a locked keyring (`Linger=yes` alone doesn't unlock it) | Keep both variables, unlock the Secret Service keyring (PAM or an explicit unlock), and start `hc` from an active D-Bus user session. |
| `systemctl --user show` says `ManagedOOMPreference=avoid`, but `hc-hold` was still OOM-killed | `hc-hold-*.service` hasn't been recreated since you added `10-oom.conf` (`hc server restart` keeps it), or heavy builds weren't in their own scope | Check the kernel attribute (check 5) after a planned `hc server stop` and `start` or a reboot, and wrap builds and short-lived lanes in `systemd-run --user --scope -p MemoryMax=4G`. |
| A timer fired and the agent didn't get the prompt | `wake-role` skipped with exit `75`: the role was working or blocked, the STOP file existed, the role wasn't running, or the terminal had dropped to a bare shell | Check `hc get <role> --json` (`state`, `status.state`, `foreground.name`), the STOP file, and `journalctl --user -u wake-<slug>.service -n 10`. |
| A timer shows `failed` with exit 127 or "hc not found" | `hc` isn't at `~/.local/bin/hc`, or the unit has no `PATH` | Install `hc` there, or edit the `hc=` line in `wake-role`, and keep `Environment=PATH=...` in the unit. |
| Automated `hc send` adds unexpected parent tags or messages | The caller inherited `HC_*` variables (`HC_SCOPE`, `HC_TERMINAL_ID`, `HC_TERMINAL_SOCKET`) | List the names in full in systemd's `UnsetEnvironment=` (it doesn't expand wildcards), or unset every `HC_*` variable in the wrapper script. |
