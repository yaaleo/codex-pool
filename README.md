<div align="center">

# 🧵 codex-pool

**Stitch several Codex and Claude Code accounts into one pool.**
Hit a usage limit and it switches accounts and picks up where it left off. Quota that would expire unused gets spent first.
And your 5-hour windows start right on schedule, even with the lid closed.

![Python](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)
![macOS](https://img.shields.io/badge/macOS-launchd-000000?logo=apple&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)
![License](https://img.shields.io/badge/license-MIT-blue)

**English** · [简体中文](README.zh-CN.md)

</div>

---

## 😩 The problem

Codex and Claude Code subscription limits are **per account**: every account gets a rolling 5-hour window plus a weekly cap. If you juggle a few accounts, this probably sounds familiar:

- A task hits the limit halfway through → you switch accounts by hand → you explain the whole task all over again
- You always reach for the first account, so it runs dry while the others sit idle
- The 5-hour window only starts at your **first request**: start work at 10 a.m. and it won't refresh until 3 p.m.

codex-pool automates all three, for any number of Codex and Claude Code accounts. Despite the name, Claude Code is a first-class citizen.

## 🧩 Use only what you need

Every feature works on its own, and the logins you already use can join as they are (`--home default`), so nothing has to move. Want only the early 5-hour countdown? Only a Codex pool? Only a Claude pool? Pick your recipe in [Quick start](#-quick-start).

## 📖 Glossary

| Word | Meaning |
|---|---|
| **seat** | One account, Codex or Claude Code, with its own login folder: `~/.codex-pool/seats/NAME`, your usual `~/.codex` / `~/.claude` (`--home default`), or a folder you pick (`--home PATH`). |
| **shim** | A small stand-in `codex` / `claude` command that sits in front of the real one on your `PATH`. It sends `codex exec` / `codex review` / `claude -p` through the pool and hands everything else to the real CLI untouched. |
| **prime** | Starting a seat's idle 5-hour window early with one tiny request, so the window also refreshes earlier. |
| **cooldown** | After hitting a limit, a seat sits out until its reset time (after a 429, for 2 minutes). `codex-pool reset` clears it by hand. |
| **reserve seat** | A seat added with `--reserve`: it gets tasks only when no other seat of its kind is available. Good for the account you also use in the Claude or ChatGPT app. |

## ✨ What it does

| Feature | What you get |
|---|---|
| 🔁 **Fail over, keep going** | On a usage limit, the seat cools down until its **real** reset time (a 429 cools it down for 2 minutes). The session moves to the next seat and the task continues there with `resume`, so nothing starts over (a `codex review` simply runs again). Works for `codex exec` / `codex review` and `claude -p`. |
| 💬 **Claude Code, interactively** | `codex-pool claude` starts Claude Code on the Claude account with the most quota to spare. Hit a limit mid-chat? Exit, run `codex-pool claude -c`, and the **same conversation** continues on another account. |
| ⚖️ **Quota-aware balancing** | Seats are scored *weekly % left ÷ hours until the weekly reset*. **Quota that's about to expire gets used first**, so your accounts drain together instead of one running empty early. |
| 🛟 **A reserve seat for your apps** | Make the account you also use in the Claude or ChatGPT app a reserve seat (`--reserve`). Tasks reach it only when no other seat of its kind is available, so the app keeps its quota. |
| 🪄 **Invisible to you and your agents** | With the shims installed, `codex exec` / `codex review` and `claude -p` go through the pool, while everything else (the interactive TUIs, `login`, `mcp`…) passes straight to the real CLI. Scripts and agents that call them get the pool for free. |
| ⏰ **Start the clock early** | If a seat's 5-hour window hasn't started yet, codex-pool sends it one tiny request (`Reply with exactly: OK`) so the countdown starts. Codex seats are checked with a **free** quota query first, so running windows are never touched. Claude has no free query, so a Claude seat is pinged once its last known window has ended. |
| 🌙 **On time, lid closed** | With the optional wake schedule, the Mac wakes at 6:00, 12:00 and 17:00 even with the lid closed: the screen stays dark, it's awake for about 45 seconds, then it goes back to sleep. Scheduled priming pauses from 22:00 to 6:00. |
| 🪶 **Featherweight** | No resident process, pure Python standard library, zero dependencies. When nothing is due, the 10-minute tick just checks the clock: 0.07 s, no network. |

## 🧠 How it works

A task that goes through a shim:

```mermaid
flowchart TD
    A["codex exec / claude -p task"] --> S{"shim picks the seat<br/>with the most quota to spare"}
    S --> P["seat A runs the task"]
    P -->|"done"| D["you get the final reply"]
    P -->|"usage limit / 429"| C["seat A cools down<br/>until its real reset time<br/>(after a 429: 2 minutes)"]
    C -->|"session copied over, resumed"| Q["seat B finishes the task"]
    Q --> D
```

The scheduled priming job:

```mermaid
flowchart TD
    T["every 10 minutes, 6:00–22:00<br/>(lid closed: only at the 6 / 12 / 17 o'clock wakes)"] --> R{"any seat due?"}
    R -->|"no: 0.07 s, no network"| Z["wait for the next tick"]
    R -->|"a Codex seat"| Q{"free quota query:<br/>window running?"}
    R -->|"a Claude seat"| P["send one tiny request:<br/>an idle window starts"]
    Q -->|"no"| P
    Q -->|"yes"| N["note the reset time,<br/>check again just after it"]
    P --> N
```

## 🚀 Quick start

**Requirements:** macOS or Linux, Python 3.9+ as `/usr/bin/python3` (on macOS it comes with the Command Line Tools, which `git` needs too), `~/.local/bin` on your `PATH`, and the CLI you want to pool: [Codex CLI](https://github.com/openai/codex) (`npm i -g @openai/codex`, or the copy inside the ChatGPT desktop app) and/or [Claude Code](https://docs.claude.com/en/docs/claude-code) (or the copy inside the Claude desktop app). Scheduled priming and lid-closed wakes are macOS-only (for Linux, see the [FAQ](#-faq)).

**1. Get it**

```bash
git clone https://github.com/yaaleo/codex-pool.git && cd codex-pool
```

**2. Pick your setup.** Each recipe works on its own; combine them freely. Seat names (`main`, `codex2`…) are up to you, and running the same `add` line twice is harmless: it just updates the seat.

### ⏰ A. Just start the 5-hour clock early, for the accounts you already use

```bash
sh install.sh --prime                         # check every 10 minutes (macOS launchd)
codex-pool add main --home default            # your current Codex login (~/.codex)
codex-pool add me --claude --home default     # your current Claude Code login (~/.claude)
codex-pool prime --dry-run                    # see what it would do right now
```

Keep only the lines for the CLIs you use. From now on, between 6:00 and 22:00 while the Mac is awake, whenever one of these accounts has an idle 5-hour window, codex-pool sends it one tiny request so the countdown starts. Optional: to stay on time with the lid closed too, run `sudo sh wake/install.sh`. It wakes the Mac at 6:00, 12:00 and 17:00; booking wakes needs root, which is why it asks for your password ([details](#-priming-and-the-wake-schedule)).

### 🔁 B. Several Codex accounts behind one `codex exec`

```bash
sh install.sh --shim                  # codex exec / codex review now go through the pool
codex-pool add main --home default    # the Codex login you already have, as is
codex-pool add codex2                 # each extra account gets its own seat (its own CODEX_HOME)
codex-pool login codex2               # sign that seat in to its own account
```

Repeat the last two lines for every extra account. A login takes whichever account the browser is signed into, so sign in from a private window ([how](#-logging-in-seats)). Then use `codex exec "…"` exactly as before: each task goes to the seat with the most quota to spare and moves to the next seat if it hits a limit. New Codex seats start out with the settings in your `~/.codex/config.toml` ([what seats share](#-what-a-seat-shares-with-your-usual-setup)).

### 🤝 C. Several Claude Code accounts

```bash
sh install.sh --claude-shim                   # claude -p now goes through the pool
codex-pool add me --claude --home default     # the Claude login you already have, as is
codex-pool add claude2 --claude               # each extra account gets its own seat (its own CLAUDE_CONFIG_DIR)
codex-pool login claude2                      # no browser pops up: paste the link it gives you into a private window
```

Repeat the last two lines for every extra account ([login tips](#-logging-in-seats)). Then:
- run `codex-pool claude` instead of `claude`: Claude Code opens on the account with the most quota to spare;
- hit a limit mid-chat? Quit, then run `codex-pool claude -c`: the same conversation continues on another account;
- `claude -p "…"` (scripts and agents) fails over on its own.

### 🧵 D. All of it

```bash
sh install.sh --shim --claude-shim --prime    # both shims + scheduled priming
sudo sh wake/install.sh                       # lid-closed wakes at 6:00, 12:00, 17:00 (asks for your password)
codex-pool add main --home default            # your usual Codex login
codex-pool add me --claude --home default     # your usual Claude login
codex-pool add codex2 && codex-pool login codex2              # one more Codex account
codex-pool add claude2 --claude && codex-pool login claude2   # one more Claude account
```

Only the two `wake/` scripts need `sudo`; run `install.sh` and every `codex-pool` command as yourself.

There's no limit on seats of either kind. Each seat can switch pieces off: `--no-pool` (never route tasks to it), `--no-prime` (never prime it) or `--reserve` (use it only when no other seat of its kind is available). For example, `codex-pool add me --reserve` if you also use that account in the Claude app. Turn them back with `--pool`, `--prime` and `--no-reserve`.

**3. Check that it works**

```bash
codex-pool status    # every seat, its account, and whether it's available
codex-pool limits    # quota per seat, and which seat gets the next task
```

- **Shims:** if `install.sh` printed an `export PATH=…` line, add it to your shell profile (e.g. `~/.zshrc`) first. Then open a new terminal (or run `hash -r`) and run `type -a codex` / `type -a claude`: the shim (`~/.local/bin/…` or `~/.codex-pool/bin/…`) should be listed first and your real CLI after it. Tasks that go through the pool print `[pool …]` lines on stderr saying which seat ran them.
- **Priming:** `cat ~/.codex-pool/prime_last_run` shows when the scheduled job last ran (every 10 minutes from 6:00 to 22:00, while the Mac is awake); `~/.codex-pool/prime.log` shows what it did. `launchctl print gui/$(id -u)/com.codexpool.prime` shows the job itself.
- **Wakes:** `pmset -g sched | grep codex-pool` lists the wakes that are booked. To try one, run `sudo sh wake/install.sh test 14:30:30` with a time later today, just past a 10-minute mark like the real wakes (and outside 22:00–6:00). Close the lid, open it a few minutes after that time, and `prime_last_run` should show it.
- macOS shows a **"Background Items Added"** notification when the scheduled job or the wake daemon is installed. That's expected.

> 🌐 Output follows your system language (English or Chinese). Pin it with `codex-pool lang en` / `codex-pool lang zh`, or set `CODEX_POOL_LANG`.

> ⬆️ **Upgrading?** Run `git pull`, then `sh install.sh` again with the options you use (for example `sh install.sh --shim --prime`; `--prime` makes the scheduled job pick up your current `PATH`). Seats and logins stay as they are. Run `codex-pool add NAME` once per existing seat to link in [what seats now share](#-what-a-seat-shares-with-your-usual-setup); the shared Codex `config.toml` isn't copied again, so if you want your settings in it, run `cp ~/.codex/config.toml ~/.codex-pool/shared/config.toml`. State from 1.x upgrades itself on the next run: your Codex seats stay exactly as they were, and if the Claude CLI was logged in, it becomes a seat named `claude` (your usual login), so priming carries on as before.

## 🔑 Logging in seats

Each seat should be a different account. A login binds whichever account the browser is signed into, so sign in from a **private window**.

- **Claude seats:** `codex-pool login NAME` doesn't let the browser open by itself. Your everyday browser is probably signed in to your main account, and one click on "Authorize" there would give it to this seat. Instead, the login link is copied to your clipboard (`pbcopy` on macOS; on Linux `wl-copy` under Wayland or `xclip` under X11, if installed) and printed in full in the terminal. Then:
  1. Close all private windows first: in Chrome they share one session, so an old one may still be signed in.
  2. Open a new private window (Chrome: Cmd+Shift+N).
  3. Paste the link and sign in with the account meant for this seat.
  4. If the page shows a code, paste it back into the terminal.

  To let the browser open by itself instead, add `--open-browser`; seats on your usual login (`--home default`) do that by default.
- **Codex seats:** `codex login` opens your default browser. Copy the link it prints into a private window instead, or run `codex-pool login NAME --device-auth` to sign in with a one-time code, which also works on a remote machine. `--device-auth` is for Codex seats only.
- **Check:** `codex-pool status` lists the account behind every seat. If two seats of the same kind are on the same account, `login` warns you right away and `status` keeps warning: one account means one quota.
- **Switching a seat to another account:** just log in again. The old account's cached quota, cooldown and last error are dropped, and so is the seat's prime schedule, so the next prime round checks it from scratch.

## 📟 Commands

| Command | What it does |
|---|---|
| `codex-pool add NAME [--claude] [--home PATH\|default] [--no-share]` | Add a seat: Codex by default, Claude Code with `--claude`. `--home default` uses the login you already have (`~/.codex` / `~/.claude`); `--home PATH` uses a folder of yours. `--no-share` links none of your setup into it ([what seats share](#-what-a-seat-shares-with-your-usual-setup)) |
| `codex-pool add NAME [--no-pool] [--no-prime] [--reserve]` | Per-seat switches, on a new seat or an existing one (no need to repeat `--claude`). Turn them back with `--pool`, `--prime`, `--no-reserve` |
| `codex-pool init NAME… [--config-from FILE]` | Shortcut: add several Codex seats at once. `--config-from` makes FILE the `config.toml` all Codex seats share |
| `codex-pool login NAME [--device-auth] [--open-browser]` | Log a seat in ([tips](#-logging-in-seats)). `--device-auth`: Codex, sign in with a one-time code. `--open-browser`: Claude, let the browser open by itself |
| `codex-pool remove NAME [--delete-login]` | Take a seat out of the pool. `--delete-login` also deletes its folder (logging a Claude seat out first), but never a folder of yours from `--home` |
| `codex-pool status [--check]` | Accounts, cooldowns, disabled seats; warns if one account is logged into two seats. `--check` also asks `codex login status` / `claude auth status` |
| `codex-pool limits [NAME…] [--no-sync]` | Quota for every seat and who gets the next task. Codex: read live from the backend (free, starts no window), and cooldowns are corrected to match (`--no-sync` only looks). Claude: the latest snapshot |
| `codex-pool claude [--seat NAME] [claude args]` | Claude Code on the Claude seat with the most quota to spare (`--seat` picks one yourself). `-c` / `-r ID` bring the conversation along from whichever seat has it |
| `codex-pool run [--claude] [--wait] "task" [-- extra args]` | Run one task on the pool without installing a shim (`-` reads the task from stdin) |
| `codex-pool prime [NAME…] [--dry-run] [--force] [--no-claude]` | Start idle 5-hour windows now. `--dry-run` only says what it would do; `--force` sends even if a window is already running |
| `codex-pool strategy [balance\|order]` | Seat selection: quota-balanced (default) or the order seats were added in |
| `codex-pool lang [auto\|zh\|en]` | Output language: follow the system (default), or pin Chinese / English |
| `codex-pool reset [NAME…]` | Clear cooldown / disabled flags |

`codex-pool --help` lists the commands, and every command has its own `--help` (`codex-pool login --help`, …). Everything after `codex-pool claude` goes to Claude Code, so `codex-pool claude --help` shows Claude Code's own help.

**Exit code `75`** means every seat of that kind is cooling down. `codex-pool limits` shows which seat frees up first, and when. `codex-pool run --wait …` sleeps until then instead of exiting.

| `sh install.sh …` | Adds |
|---|---|
| *(no options)* | the `codex-pool` command (`~/.local/bin/codex-pool`; the program itself is copied to `~/.codex-pool`) |
| `--shim` | `codex exec` / `codex review` go through the pool |
| `--claude-shim` | `claude -p` goes through the pool; interactive `claude` and its subcommands are untouched |
| `--prime` | scheduled priming every 10 minutes (macOS launchd; quiet 22:00–6:00) |
| `--claude` | a plain `claude` command that runs the copy bundled with the Claude desktop app (macOS) |

Options combine (`sh install.sh --shim --claude-shim --prime`), and running it again is safe. The shims go to `~/.local/bin`. If your own `codex` / `claude` is already there, they go to `~/.codex-pool/bin` instead, and the installer prints the `export PATH="…/.codex-pool/bin:$PATH"` line to add to your shell profile (e.g. `~/.zshrc`). Lid-closed wakes are installed separately: `sudo sh wake/install.sh`.

| Environment variable | What it does |
|---|---|
| `CODEX_POOL_ROOT` | Where seats, state and logs live (default `~/.codex-pool`). Set it in your shell profile before you run `install.sh` |
| `CODEX_BIN` | The real `codex`. Default: the first `codex` on your `PATH` that isn't the shim, then the copy inside the ChatGPT app |
| `CLAUDE_BIN` | The real `claude`. Default: the first `claude` on your `PATH` (or in `~/.local/bin`) that isn't the shim, then the copy inside the Claude app |
| `CODEX_POOL_LANG` | `zh` or `en`: overrides the output language |
| `CODEX_POOL_BYPASS` | `1`: the shims hand everything straight to the real CLI (e.g. `CODEX_POOL_BYPASS=1 codex exec …`) |
| `CODEX_POOL_NO_CLIPBOARD` | `1`: Claude logins leave your clipboard alone (the link is still printed) |

The scheduled job doesn't read your shell profile: `sh install.sh --prime` records your `PATH` and `CODEX_POOL_ROOT` for it, plus `CODEX_BIN` / `CLAUDE_BIN` if they're set when you run it.

## ⚖️ Picking a seat: use it or lose it

```
score = weekly % left ÷ hours until the weekly reset
```

| Seat | Weekly left | Resets in | Score | |
|---|---|---|---|---|
| A | 60% | 1 day | **2.50** | ← goes first: resets tomorrow, so anything left is wasted |
| B | 90% | 6 days | 0.62 | |
| C | 30% | 6 days | 0.21 | saved for later |

A few extra rules:
- A seat with less than 15% left in its 5-hour window moves to the back, so tasks aren't forced to switch seats mid-run.
- When scores are close, it sticks with the last seat: fewer switches, warmer cache.
- `resume` prefers the seat that owns the session, unless that seat is nearly out (under 15% of its 5-hour window or 5% of its week).
- **Reserve seats come last of all.** They're picked only when no other seat of their kind is available (cooling down, disabled or logged out). A session that lives on a reserve seat moves to another seat when you resume it. Reserve seats are still primed, and `limits` lists them last in its priority line, marked `(reserve)`.
- `codex-pool strategy order` ignores the score and takes the first available seat in the order you added them instead.
- Cooldowns: a usage limit benches the seat until its real reset time. When the error doesn't say, a Codex seat asks the backend and waits 1 hour if that fails too; a Claude seat can't ask, so it waits 1 hour straight away (`run --limit-cooldown`). A 429 benches the seat for 2 minutes (`run --rate-cooldown`). An expired login disables the seat until you log in again.
- Codex quota is re-read at most every 10 minutes (the query is free and takes about a second). Claude has no free query, so Claude snapshots come from every prime and every pooled task, plus the exact reset time Claude Code writes into a transcript when an interactive session hits a limit.

## 🧳 What a seat shares with your usual setup

Every seat keeps its own login, history and sessions, but picks up your usual configuration, so a pooled `codex` / `claude` behaves like yours.

**Codex seats**
- Codex seats in `~/.codex-pool/seats` share one `config.toml`, `~/.codex-pool/shared/config.toml`. When the first such seat is added, it starts as a copy of your `~/.codex/config.toml`, so models, MCP servers and the rest carry over. It's a copy: later changes for the pool go into the shared file (or replace it with `codex-pool init … --config-from FILE`).
- `AGENTS.md`, `AGENTS.override.md`, `prompts/`, `skills/` and `rules/` are symlinked from `~/.codex`: edit once, and every seat sees it.

**Claude Code seats**
- `CLAUDE.md`, `settings.json`, `keybindings.json`, `agents/`, `commands/`, `skills/`, `output-styles/` and `plugins/` are symlinked from `~/.claude`.
- **MCP servers are not shared.** Claude Code keeps them in each config folder's own `.claude.json`, next to the account. Add them per seat with `CLAUDE_CONFIG_DIR=~/.codex-pool/seats/NAME claude mcp add --scope user …`, or put them in a project's `.mcp.json`, which every seat reads. (`codex-pool claude mcp …` goes to your usual login, not to a seat.)

**Both kinds**
- Only what exists when you run `add` gets linked. Created something since? Run `codex-pool add NAME` again to link it.
- `--no-share` links nothing (Codex seats still use the shared `config.toml`).
- Seats on folders of your own (`--home PATH` or `--home default`) are left exactly as they are.

## 🤝 Claude Code seats in detail

- **Separate logins, shared setup.** Each Claude seat is its own `CLAUDE_CONFIG_DIR` (login, history, sessions), with your setup linked in as described [above](#-what-a-seat-shares-with-your-usual-setup), so every seat behaves like your usual Claude Code.
- **`claude -p` fails over mid-task.** On a usage limit the transcript is copied to the next seat and the task continues there with `--resume`. Text, `json` and `stream-json` output all work; with `stream-json` you see every attempt's events and exactly one final `result`. With `--no-session-persistence` there's no transcript to carry over, so the task starts again on the next seat.
- **Interactive sessions switch accounts when you restart them.** The TUI is yours, so codex-pool never hijacks it mid-chat. When an account runs dry, quit and run `codex-pool claude -c`: the limit is read from the transcript, that seat cools down, and the conversation continues on the next account.
- **The shim is conservative.** Only `claude -p` with text input is pooled. Interactive `claude`, subcommands, `--help`, and `--input-format stream-json` (which can't be replayed) go straight to the real CLI.

## ⏰ Priming and the wake schedule

**How a seat gets primed**
- **Codex seats:** a free quota query shows whether the 5-hour window is running. If it isn't, one `codex exec` starts it (`Reply with exactly: OK`, low reasoning effort, read-only, in an empty folder, nothing saved). A running window is left alone and looked at again just after it resets.
- **Claude seats:** Claude has no free quota query, so a Claude seat is pinged (one line to Haiku, no tools) once its last known window has ended, or the first time round. The reply says when the new window resets, and that's when the seat is looked at again.
- `codex-pool prime --dry-run` shows what it would do right now. `--no-prime` takes a seat out of priming; reserve seats are primed like any other.

**The scheduled job** (`sh install.sh --prime`) is a launchd agent, `com.codexpool.prime`, that runs as you every 10 minutes and does nothing from 22:00 to 6:00. When no seat is due, it only reads its notes: no network.
- It finds `codex` / `claude` through the `PATH` you had when you ran `sh install.sh --prime`, so copies installed with npm, Homebrew and so on are found. Moved them? Run `sh install.sh --prime` again. If `prime.log` still says "codex not found" or "claude not found", pin them: `CODEX_BIN=/path/to/codex CLAUDE_BIN=/path/to/claude sh install.sh --prime`.
- To change the quiet hours, change the `22-6` that follows `--quiet-hours` in `launchd/com.codexpool.prime.plist` (`none` turns them off), then run `sh install.sh --prime` again.
- Errors from the job itself (a Python traceback, say) go to `~/.codex-pool/prime.err.log`.

**Lid-closed wakes** (`sudo sh wake/install.sh`): with the lid closed the Mac sleeps, and so does the job; without wakes, priming simply waits until you open the lid. The wake part is a small root launchd daemon, `com.codexpool.wake`. It runs once an hour and makes sure wakes are booked (`pmset schedule wake`, named `codex-pool`) for the next three days at 06:00:30, 12:00:30 and 17:00:30. A wake only works from sleep, not from a Mac that's shut down.
- **Why those times:** so the morning, midday and afternoon 5-hour windows have already started before you sit down. A window started at 6:00 is fresh again at 11:00.
- **What it does, and what it doesn't:** the root daemon only books wakes, which is the part that needs root. It doesn't run codex-pool, read your seats or touch your accounts. When the Mac wakes, your own scheduled job, running as you, does the priming.
- **Changing the times:** edit the line `for t in 06:00:30 12:00:30 17:00:30` in `wake/com.codexpool.wake.plist`, then run `sudo sh wake/uninstall.sh` and `sudo sh wake/install.sh` (uninstalling first cancels the wakes already booked for the old times).

## 💡 Good to know

- **Pooled sessions live in the seat folders.** A plain `codex resume` or `claude -c` only looks in your usual login, so it misses sessions that ran on other seats. Continue through the pool instead: `codex-pool claude -c` (or `-r ID`) for Claude, `codex exec resume --last "…"` through the shim for Codex.
- **Interactive `codex` is never pooled.** The codex shim only takes `codex exec` / `codex review`; the TUI, `codex login`, `codex mcp` and the rest run on your usual `~/.codex`. For an interactive Claude session on the pool, use `codex-pool claude`.
- **`[pool …]` lines go to stderr**, so stdout carries only what the CLI itself prints (for `codex exec`, the final reply), and scripts that parse it keep working.
- **Bypass the pool for one command:** `CODEX_POOL_BYPASS=1 codex exec …` or `CODEX_POOL_BYPASS=1 claude -p …`.

## 🧹 Uninstall

Every piece comes off on its own.

| To remove | Run |
|---|---|
| one seat | `codex-pool remove NAME` (its login folder stays). Add `--delete-login` to delete the folder too; a Claude seat is logged out first, and folders of yours from `--home` are never deleted |
| one feature for one seat | `codex-pool add NAME --no-pool` or `--no-prime` |
| the codex shim | `grep -q codex-pool-shim ~/.local/bin/codex && rm ~/.local/bin/codex` (or the same with `~/.codex-pool/bin/codex`) |
| the claude shim | `grep -q codex-pool-claude-shim ~/.local/bin/claude && rm ~/.local/bin/claude` (or the same with `~/.codex-pool/bin/claude`) |
| the `claude` command from `--claude` | `grep -q claude-cli-wrapper ~/.local/bin/claude && rm ~/.local/bin/claude` |
| scheduled priming | `launchctl bootout gui/$(id -u)/com.codexpool.prime; rm -f ~/Library/LaunchAgents/com.codexpool.prime.plist` |
| lid-closed wakes | `sudo sh wake/uninstall.sh` (also cancels the wakes already booked) |
| everything except your seats | `sh uninstall.sh`: the `codex-pool` command, both shims, the `claude` command from `--claude` and the scheduled job. `~/.codex-pool` (seat logins, sessions) stays, so reinstalling picks up where you left off |
| everything | `sh uninstall.sh --purge`: the same, plus it logs out the Claude seats it created and deletes `~/.codex-pool`. Your usual `~/.codex` / `~/.claude` logins are never touched. The wake daemon is separate; `uninstall.sh` reminds you if it's still installed |

Uninstalling never deletes the folder you cloned. Remove it yourself when you're done, after `sudo sh wake/uninstall.sh` (that script lives in it). If you added the `export PATH="…/.codex-pool/bin:$PATH"` line for a shim, take it out of your shell profile too.

## 📊 Measured

| Question | Result |
|---|---|
| Does checking Codex quota start the window? | **No.** An idle window's reset time simply slides forward with each query |
| Cost of one Codex prime | ~17k input tokens (mostly cache hits), 5 output tokens; the dashboard still shows 100% left |
| Cost of one Claude prime | Haiku with a replaced system prompt: ~600 input tokens, 4 output tokens |
| Idle check | 0.07 s, ~18 MB, no network |
| Lid-closed scheduled wake | Awake ~45 s; checks finish within 2 s; no visible battery drain |
| Quota refresh | 3 Codex seats queried in parallel in ~1 s; checking 45 Claude transcripts for limit hits takes 3 ms |

## 🛠 How it was built

This project grew step by step out of one long conversation with [Claude Code](https://claude.com/claude-code). Every stage is preserved in the commit history and tags (`v0.1` → `v2.0.1`), including the wrong turn along the way (early commit messages are in Chinese):

| Version | What changed |
|---|---|
| v0.1 | First cut: multiple seats, automatic failover, cross-account `resume` |
| v0.2 | Seats that aren't logged in are skipped |
| v0.3 | Detect "workspace out of credits". ⚠️ Assumed quota was shared across the whole workspace, so every seat in it was cooled down together |
| v0.4 | **Correction:** testing showed two members of the same workspace have independent quotas, so limits are per member. Now only the seat that hit the limit cools down, and the new `limits` command reads real usage and reset times from the backend |
| v0.5 | `limits` shows "% left", matching the Codex app |
| v0.6 | The shim: `codex exec` / `review` go through the pool; scheduler core rewritten |
| v0.7 | `prime`: send one line to start an idle 5-hour window |
| v0.8 | Lid-friendly: skip when offline, time-boxed runs, a sharper "has this window started?" check |
| v0.9 | Next check scheduled from real reset times; quiet hours; Claude Code CLI added |
| v0.10 | Lid-closed wakes (`wake/`: a small root job books wakes at 6:00, 12:00 and 17:00); windows due within a few minutes are waited for and handled together |
| v0.11 | Seats primed in parallel to fit inside the ~45 s lid-closed wake |
| v0.12 | Handled within seconds of a reset; sleep is held off only for the few seconds of network work |
| v0.13 | Quota-aware seat balancing |
| v1.0 | Packaging: README, one-step install / uninstall, the launchd template for scheduled priming |
| v1.1 | Bilingual output: English or Chinese, following the system language (`codex-pool lang` to pin) |
| v2.0 | **Generalized.** Any number of Codex *and* Claude Code seats; every feature usable on its own (`add` / `remove`, `--home default`, `--no-pool`, `--no-prime`); Claude pooling: `claude -p` failover with session handoff, the `codex-pool claude` launcher with `-c` across accounts, the claude shim. 1.x state upgrades automatically |
| v2.0.1 | **Safer logins, reserve seats, fewer setup surprises.** Claude logins no longer open your everyday browser: the link goes to the clipboard and the terminal for a private window (`--open-browser` keeps the old way). Logging a seat into an account another seat already uses warns right away, and logging in again clears the old account's quota, cooldown and prime schedule. `add --reserve` keeps a seat for when no other seat is available, e.g. the account you use in the apps, and changing an existing seat with `add` no longer needs `--claude`. New Codex seats inherit `~/.codex/config.toml` and link `AGENTS.md`, prompts, skills and rules; Claude seats also link `keybindings.json` and `plugins/`. The scheduled job records your `PATH` (and `CODEX_BIN` / `CLAUDE_BIN` / `CODEX_POOL_ROOT`), and a missing codex / claude is reported as such instead of as "offline" / "not logged in". The codex shim, like the claude shim, now falls back to `~/.codex-pool/bin` when `~/.local/bin` holds your own CLI; `uninstall.sh --purge` logs out the Claude seats it created; the wake scripts' comments point to the right paths |

## ❓ FAQ

<details>
<summary><b>Where are my logins stored? Are they uploaded anywhere?</b></summary>

Each seat has its own directory, `~/.codex-pool/seats/<seat>/` (a `CODEX_HOME` or a `CLAUDE_CONFIG_DIR`), unless you pointed it elsewhere with `--home`. Codex keeps its credentials in `auth.json` there; Claude Code keeps a separate login for each config directory (on macOS, in the Keychain). codex-pool has no server and sends nothing anywhere itself: it only runs the `codex` / `claude` commands already on your computer.
</details>

<details>
<summary><b>Does it work on Linux?</b></summary>

The pool itself (failover, resume, balancing, both shims, the Claude launcher, logins) only needs the Python standard library and Unix file locks, so it works on Linux too; Claude logins copy the link with `wl-copy` or `xclip` if one is installed. Scheduled priming and lid-closed wakes use macOS launchd / pmset; on Linux, run `codex-pool prime --auto` every 10 minutes from cron or a systemd timer (set `CODEX_BIN` / `CLAUDE_BIN` there if it can't find the CLIs).
</details>

<details>
<summary><b>My <code>~/.local/bin/claude</code> (or <code>codex</code>) is my own install. Will the shims overwrite it?</b></summary>

No. If that file isn't ours, the shim goes to `~/.codex-pool/bin/` instead, and the installer prints the one-line `PATH` change that puts it in front. The shim always finds and runs your real CLI underneath.
</details>

<details>
<summary><b>Can I keep using one of these accounts in the Claude or ChatGPT app?</b></summary>

Yes. Make its seat a reserve seat (`codex-pool add NAME --reserve`): the pool only sends it tasks when no other seat of its kind is available, and it's still primed. codex-pool never changes which account the desktop apps themselves use.
</details>

<details>
<summary><b>Does starting windows early give me more quota?</b></summary>

No. The weekly cap doesn't change; your 5-hour windows just start, and refresh, earlier. If you usually hit the weekly cap first, it won't help much.
</details>

## ⚠️ Disclaimer

This project is not affiliated with OpenAI or Anthropic. Use it only with accounts you legitimately hold, and follow each service's terms. Rotating between accounts or sending automated requests may not be allowed under some terms of service. Judge for yourself; use at your own risk.

## 📄 License

[MIT](LICENSE)
