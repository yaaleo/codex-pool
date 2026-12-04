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

Every feature works on its own. A **seat** is one account: a Codex seat or a Claude Code seat, each with its own login directory. Your existing login can be a seat too (`--home default`), so nothing has to move.

| You want… | Recipe |
|---|---|
| ⏰ **Just the early 5-hour countdown**, for the accounts you already use | `sh install.sh --prime`<br>`codex-pool add me --claude --home default`<br>`codex-pool add mycodex --home default` |
| 🔁 **Several Codex accounts** behind one `codex exec` | `sh install.sh --shim`<br>`codex-pool init seat1 seat2 seat3`<br>`codex-pool login seat1` (and so on) |
| 🤝 **Several Claude accounts** stitched together | `sh install.sh --claude-shim`<br>`codex-pool add personal --claude --home default`<br>`codex-pool add work --claude && codex-pool login work`<br>`codex-pool claude` |
| 🧵 **All of it** | mix and match: there's no limit on seats of either kind |

Per seat you can also opt out of pieces: `--no-pool` (never route tasks to it) and `--no-prime` (never prime it).

## ✨ What it does

| | |
|---|---|
| 🔁 **Fail over, keep going** | On a usage limit or a 429, the seat cools down until the **real** reset time reported by the backend. The session file moves to the next seat and the task continues there with `resume`. Nothing starts over. Works for `codex exec` / `codex review` and `claude -p`. |
| 💬 **Claude Code, interactively** | `codex-pool claude` starts Claude Code on the Claude account with the most quota left. Hit a limit mid-chat? Exit, run `codex-pool claude -c`, and the **same conversation** continues on another account. |
| ⚖️ **Quota-aware balancing** | Seats are scored *weekly % left ÷ hours until the weekly reset*. **Quota that's about to expire gets used first**, so your accounts drain together instead of one running empty early. |
| 🪄 **Invisible to you and your agents** | With the shims installed, `codex exec` / `codex review` and `claude -p` go through the pool, while everything else (the interactive TUIs, `login`, `mcp`…) passes straight to the real CLI. Scripts and agents that call them get the pool for free. |
| ⏰ **Start the clock early** | If a seat's 5-hour window hasn't started yet, codex-pool sends a single `Reply with exactly: OK` to start it. Windows that are already running are never touched; Codex seats are checked with a **free** quota query first. |
| 🌙 **On time, lid closed** | Wakes the Mac at 6:00, 12:00 and 17:00. The screen stays dark, the Mac is awake for about 45 seconds, then it goes back to sleep. Nothing runs between 22:00 and 6:00. |
| 🪶 **Featherweight** | No resident daemon, pure Python standard library, zero dependencies. When nothing is due, the 10-minute tick just checks the clock: 0.07 s, no network. |

## 🧠 How it works

```mermaid
flowchart LR
    A["codex exec / claude -p task"] --> S{"shim"}
    S -->|"pick the seat with the most quota to spare"| P["seat A"]
    P -->|"done"| D["print the final reply"]
    P -->|"usage limit / 429"| C["seat A cools down until its real reset time"]
    C -->|"copy the session + resume"| Q["seat B carries on"]
    Q --> D
```

```mermaid
flowchart LR
    T["every 10 minutes<br/>(lid closed: wake at 6 / 12 / 17)"] --> R{"any window due?"}
    R -->|"no: done in 0.07 s"| Z["back to sleep"]
    R -->|"yes"| Q["check the window"]
    Q -->|"already counting"| N["note the reset time, check back then"]
    Q -->|"not started"| P["send one line, clock starts"]
```

## 🚀 Quick start

You'll need:
- Python 3.9+ (preinstalled on macOS) and `~/.local/bin` on your `PATH`
- For Codex seats: [Codex CLI](https://github.com/openai/codex) (`npm i -g @openai/codex`, or the copy bundled with the ChatGPT desktop app)
- For Claude seats: [Claude Code](https://docs.claude.com/en/docs/claude-code) (or the copy bundled with the Claude desktop app)

```bash
git clone https://github.com/yaaleo/codex-pool.git && cd codex-pool
sh install.sh --shim --claude-shim   # the codex-pool command + both shims (each one is optional)

codex-pool add seat1                 # a Codex seat with its own CODEX_HOME
codex-pool add seat2
codex-pool add work --claude         # a Claude Code seat with its own CLAUDE_CONFIG_DIR
codex-pool add me --claude --home default   # your current Claude login, as is
codex-pool login seat1               # browser login: use a private window and a different account per seat
codex-pool login seat2
codex-pool login work

codex-pool limits                    # quota, priority, and which seat gets the next task
codex exec "fix the typos in the README"   # then just use codex / claude as usual
claude -p "summarize CHANGELOG.md"
codex-pool claude                    # interactive Claude Code on the account with the most quota
```

To start 5-hour windows ahead of time (macOS):

```bash
sh install.sh --prime                # check every 10 min; send one line only when a window is due and idle
sudo sh wake/install.sh              # also wake on time at 6:00 / 12:00 / 17:00 with the lid closed
codex-pool prime --dry-run           # see what it would do right now
```

> 🌐 Output follows your system language (English or Chinese). Pin it with `codex-pool lang en` / `codex-pool lang zh`, or set `CODEX_POOL_LANG`.

> ⬆️ **Upgrading from 1.x?** Pull and run `sh install.sh` again. Your state upgrades itself on the next run: your Codex seats stay exactly as they were, and if the Claude CLI was logged in, it becomes a seat named `claude` (your usual login), so priming carries on as before.

## 📟 Commands

| Command | What it does |
|---|---|
| `codex-pool add NAME [--claude] [--home PATH\|default] [--no-pool] [--no-prime]` | Add a seat: Codex by default, Claude Code with `--claude`. Run it again to change the options |
| `codex-pool init NAME…` | Shortcut: add several Codex seats at once |
| `codex-pool login NAME [--device-auth]` | Log a seat in |
| `codex-pool remove NAME [--delete-login]` | Take a seat out of the pool (never deletes your own directories) |
| `codex-pool status [--check]` | Accounts, cooldowns, disabled seats; warns if one account is logged into two seats |
| `codex-pool limits [NAME…]` | Quota for every seat and who gets the next task. Codex: read live from the backend (free, starts no window). Claude: the latest snapshot |
| `codex-pool claude [--seat NAME] [claude args]` | Claude Code on the Claude seat with the most quota. `-c` / `-r ID` bring the conversation along from whichever seat has it |
| `codex-pool run [--claude] "task" [-- extra args]` | Run one task on the pool without installing a shim |
| `codex-pool prime [NAME…] [--dry-run] [--no-claude]` | Start idle 5-hour windows early |
| `codex-pool strategy [balance\|order]` | Seat selection: quota-balanced (default) or the order seats were added in |
| `codex-pool lang [auto\|zh\|en]` | Output language: follow the system (default), or pin Chinese / English |
| `codex-pool reset [NAME…]` | Clear cooldown / disabled flags |

| `sh install.sh …` | Adds |
|---|---|
| *(no options)* | the `codex-pool` command |
| `--shim` | `codex exec` / `codex review` go through the pool |
| `--claude-shim` | `claude -p` goes through the pool; interactive `claude` and its subcommands are untouched |
| `--prime` | scheduled priming every 10 minutes (macOS launchd; quiet 22:00–6:00) |
| `--claude` | a plain `claude` command that runs the copy bundled with the Claude desktop app (macOS) |

Exit code `75` means every seat of that kind is cooling down. Run `codex-pool limits` to see which seat frees up first, and when.

## ⚖️ Picking a seat: use it or lose it

```
score = weekly % left ÷ hours until the weekly reset
```

| Seat | Weekly left | Resets in | Score | |
|---|---|---|---|---|
| A | 60% | 1 day | **2.50** | ← goes first: resets tomorrow, so anything left is wasted |
| B | 90% | 6 days | 0.63 | |
| C | 30% | 6 days | 0.21 | saved for later |

A few extra rules:
- A seat with less than 15% left in its 5-hour window moves to the back, so tasks aren't forced to switch seats mid-run.
- When scores are close, it sticks with the last seat: fewer switches, warmer cache.
- `resume` prefers the seat that owns the session.
- Codex quota is re-read at most every 10 minutes (the query is free and takes about a second). Claude has no free query, so Claude snapshots come from every prime and every pooled task, plus the exact reset time Claude Code writes into a transcript when an interactive session hits a limit.

## 🤝 Claude Code seats in detail

- **Separate logins, shared setup.** Each Claude seat is its own `CLAUDE_CONFIG_DIR` (login, history, sessions). Your `CLAUDE.md`, `settings.json`, `agents/`, `commands/`, `skills/` and `output-styles/` are symlinked from `~/.claude`, so every seat behaves like your usual Claude Code. Opt out with `--no-share`.
- **`claude -p` fails over mid-task.** On a usage limit the transcript is copied to the next seat and the task continues there with `--resume`. Text, `json` and `stream-json` output all work; with `stream-json` you see every attempt's events and exactly one final `result`.
- **Interactive sessions switch accounts when you restart them.** The TUI is yours, so codex-pool never hijacks it mid-chat. When an account runs dry, quit and run `codex-pool claude -c`: the limit is read from the transcript, that seat cools down, and the conversation continues on the next account.
- **The shim is conservative.** Only `claude -p` with text input is pooled. Interactive `claude`, subcommands, `--help`, and `--input-format stream-json` (which can't be replayed) go straight to the real CLI.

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

This project grew step by step out of one long conversation with [Claude Code](https://claude.com/claude-code). Every stage is preserved in the commit history and tags (`v0.1` → `v2.0`), including the wrong turn along the way (early commit messages are in Chinese):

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
| v0.10 | Plays well with scheduled wakes: windows due within a few minutes are waited for and handled together |
| v0.11 | Seats primed in parallel to fit inside the ~45 s lid-closed wake |
| v0.12 | Handled within seconds of a reset; sleep is held off only for the few seconds of network work |
| v0.13 | Quota-aware seat balancing |
| v1.0 | Packaging: README, one-step install / uninstall, launchd templates, lid-closed wake |
| v1.1 | Bilingual output: English or Chinese, following the system language (`codex-pool lang` to pin) |
| v2.0 | **Generalized.** Any number of Codex *and* Claude Code seats; every feature usable on its own (`add` / `remove`, `--home default`, `--no-pool`, `--no-prime`); Claude pooling: `claude -p` failover with session handoff, the `codex-pool claude` launcher with `-c` across accounts, the claude shim. 1.x state upgrades automatically |

## ❓ FAQ

<details>
<summary><b>Where are my logins stored? Are they uploaded anywhere?</b></summary>

Each seat has its own directory, `~/.codex-pool/seats/<seat>/` (a `CODEX_HOME` or a `CLAUDE_CONFIG_DIR`), unless you pointed it elsewhere with `--home`. Codex keeps its credentials in `auth.json` there; Claude Code keeps a separate login for each config directory (on macOS, in the Keychain). Nothing leaves your machine: there's no server, and codex-pool only runs the `codex` / `claude` commands already on your computer.
</details>

<details>
<summary><b>Does it work on Linux?</b></summary>

The pool itself (failover, resume, balancing, both shims, the Claude launcher) only needs the Python standard library and Unix file locks, so it works on Linux too. Scheduled priming and lid-closed wakes use macOS launchd / pmset; on Linux, run `codex-pool prime --auto` every 10 minutes from cron or a systemd timer.
</details>

<details>
<summary><b>How do I bypass the pool for one command? How do I uninstall?</b></summary>

Bypass once: `CODEX_POOL_BYPASS=1 codex exec ...` or `CODEX_POOL_BYPASS=1 claude -p ...`

Uninstall: `sh uninstall.sh` removes the commands, shims and scheduled job but keeps your seat logins; add `--purge` to delete those too. Remove the lid-closed wake with `sudo sh wake/uninstall.sh`.
</details>

<details>
<summary><b>My <code>~/.local/bin/claude</code> is the official Claude Code install. Will <code>--claude-shim</code> overwrite it?</b></summary>

No. If that file isn't ours, the shim goes to `~/.codex-pool/bin/claude` instead, and the installer prints the one-line `PATH` change that puts it in front. The shim always finds and runs your real `claude` underneath.
</details>

<details>
<summary><b>Does starting windows early give me more quota?</b></summary>

No. The weekly cap doesn't change; your 5-hour windows just start, and refresh, earlier. If you usually hit the weekly cap first, it won't help much.
</details>

## ⚠️ Disclaimer

This project is not affiliated with OpenAI or Anthropic. Use it only with accounts you legitimately hold, and follow each service's terms. Rotating between accounts or sending automated requests may not be allowed under some terms of service. Judge for yourself; use at your own risk.

## 📄 License

[MIT](LICENSE)
