<div align="center">

# 🧵 codex-pool

**Stitch several Codex seats into one pool.**
Hit a usage limit and it switches seats and picks up where it left off. Quota that would expire unused gets spent first.
And your 5-hour windows start right on schedule, even with the lid closed.

![Python](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)
![macOS](https://img.shields.io/badge/macOS-launchd-000000?logo=apple&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)
![License](https://img.shields.io/badge/license-MIT-blue)

**English** · [简体中文](README.zh-CN.md)

</div>

---

## 😩 The problem

Codex subscription limits are **per person**: every account gets a rolling 5-hour window plus a weekly cap. If you juggle a few seats, this probably sounds familiar:

- A task hits the limit halfway through → you switch accounts by hand → you explain the whole task all over again
- You always reach for the first account, so it runs dry while the others sit idle, and then you're squeezed into whatever's left
- The 5-hour window only starts at your **first request**: start work at 10 a.m. and it won't refresh until 3 p.m.

codex-pool automates all three.

## ✨ What it does

| | |
|---|---|
| 🔁 **Fail over, keep going** | On a usage limit or a 429, the seat cools down until the **real** reset time reported by the backend. The task's session file moves to the next seat and continues with `resume`. Nothing starts over. |
| ⚖️ **Quota-aware balancing** | Each seat is scored *weekly % left ÷ hours until the weekly reset*. **Quota that's about to expire gets used first**, so your seats drain together instead of one running empty early. |
| 🪄 **Invisible to you and your agents** | With the shim installed, `codex exec` / `codex review` go through the pool, and every other subcommand passes straight to the real codex. Tools like Claude Code that call codex get the pool for free. |
| ⏰ **Start the clock early** | If a seat's 5-hour window hasn't started yet, codex-pool sends a single `Reply with exactly: OK` to start it. Windows that are already running are never touched. Codex seats are checked with a **free** quota query first. The Claude Code CLI is supported too. |
| 🌙 **On time, lid closed** | Wakes the Mac at 6:00, 12:00 and 17:00. The screen stays dark, the Mac is awake for about 45 seconds, then it goes back to sleep. Nothing runs between 22:00 and 6:00. |
| 🪶 **Featherweight** | No resident daemon, pure Python standard library, zero dependencies. When nothing is due, the 10-minute tick just checks the clock: 0.07 s, no network. |

## 🧠 How it works

```mermaid
flowchart LR
    A["codex exec task"] --> S{"shim"}
    S -->|"pick the highest-scoring seat"| P["seat A"]
    P -->|"done"| D["print the final reply"]
    P -->|"usage limit / 429"| C["seat A cools down until its real reset time"]
    C -->|"move session file + resume"| Q["seat B carries on"]
    Q --> D
```

```mermaid
flowchart LR
    T["every 10 minutes<br/>(lid closed: wake at 6 / 12 / 17)"] --> R{"any window due?"}
    R -->|"no: done in 0.07 s"| Z["back to sleep"]
    R -->|"yes"| Q["free quota query"]
    Q -->|"already counting"| N["note the reset time, check back then"]
    Q -->|"not started"| P["send one line, clock starts"]
```

## 🚀 Quick start

You'll need:
- [Codex CLI](https://github.com/openai/codex): `npm i -g @openai/codex`, or the copy bundled with the ChatGPT desktop app
- Python 3.9+ (preinstalled on macOS)
- `~/.local/bin` on your `PATH`

```bash
git clone https://github.com/yaaleo/codex-pool.git && cd codex-pool
sh install.sh --shim                 # install codex-pool and route codex exec through the pool

codex-pool init seat1 seat2 seat3    # one isolated CODEX_HOME per seat
codex-pool login seat1               # browser login: use a private window and a different account per seat
codex-pool login seat2
codex-pool login seat3

codex-pool limits                    # quota, priority, and which seat the next task will use
codex exec "fix the typos in the README"   # then just use codex as usual
```

To start 5-hour windows ahead of time (macOS):

```bash
sh install.sh --prime                # check every 10 min; send one line only when a window is due and idle
sudo sh wake/install.sh              # also wake on time at 6:00 / 12:00 / 17:00 with the lid closed
codex-pool prime --dry-run           # see what it would do right now
```

> 🌐 Output follows your system language (English or Chinese). Pin it with `codex-pool lang en` / `codex-pool lang zh`, or set `CODEX_POOL_LANG`.

## 📟 Commands

| Command | What it does |
|---|---|
| `codex-pool init seat1 seat2 …` | Create seats |
| `codex-pool login seatN [--device-auth]` | Log a seat in |
| `codex-pool status [--check]` | Accounts, cooldowns, disabled seats; warns if one account is logged into two seats |
| `codex-pool limits` | Read real quota from the backend (without starting any window), fix up cooldowns, show priority |
| `codex-pool run "task" [-- codex exec args]` | Run a task without the shim |
| `codex-pool prime [seat…\|claude] [--dry-run]` | Start idle 5-hour windows early |
| `codex-pool strategy [balance\|order]` | Seat selection: quota-balanced (default) or fixed order |
| `codex-pool lang [auto\|zh\|en]` | Output language: follow the system (default), or pin Chinese / English |
| `codex-pool reset [seat…]` | Clear cooldown / disabled flags |

Exit code `75` means every seat is cooling down. Run `codex-pool limits` to see which seat frees up first, and when.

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
- Quota snapshots refresh at most every 10 minutes (the query is free and takes about a second).

## 📊 Measured

| Question | Result |
|---|---|
| Does checking quota start the window? | **No.** An idle window's reset time simply slides forward with each query |
| Cost of one Codex prime | ~17k input tokens (mostly cache hits), 5 output tokens; the dashboard still shows 100% left |
| Cost of one Claude prime | Haiku with a replaced system prompt: ~600 input tokens, 4 output tokens |
| Idle check | 0.07 s, ~18 MB, no network |
| Lid-closed scheduled wake | Awake ~45 s; checks finish within 2 s; no visible battery drain |
| Quota refresh | 3 seats queried in parallel in ~1 s; helper processes exit immediately |

## 🛠 How it was built

This project grew step by step out of one long conversation with [Claude Code](https://claude.com/claude-code). Every stage is preserved in the commit history and tags (`v0.1` → `v1.0`), including the wrong turn along the way (commit messages are in Chinese):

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

## ❓ FAQ

<details>
<summary><b>Where are my logins stored? Are they uploaded anywhere?</b></summary>

Each seat has its own `CODEX_HOME`; credentials live in `~/.codex-pool/seats/<seat>/auth.json` and never leave your machine. There's no server: codex-pool only runs the `codex` / `claude` commands already on your computer.
</details>

<details>
<summary><b>Does it work on Linux?</b></summary>

The pool itself (failover, resume, balancing, the shim) only needs the Python standard library and Unix file locks, so it works on Linux too. Scheduled priming and lid-closed wakes use macOS launchd / pmset; on Linux, run `codex-pool prime --auto` every 10 minutes from cron or a systemd timer.
</details>

<details>
<summary><b>How do I bypass the pool for one command? How do I uninstall?</b></summary>

Bypass once: `CODEX_POOL_BYPASS=1 codex exec ...`

Uninstall: `sh uninstall.sh` keeps your seat logins; add `--purge` to delete those too. Remove the lid-closed wake with `sudo sh wake/uninstall.sh`.
</details>

<details>
<summary><b>Does starting windows early give me more quota?</b></summary>

No. The weekly cap doesn't change; your 5-hour windows just start, and refresh, earlier. If you usually hit the weekly cap first, it won't help much.
</details>

## ⚠️ Disclaimer

This project is not affiliated with OpenAI or Anthropic. Use it only with accounts and seats you legitimately hold, and follow each service's terms. Rotating between accounts or sending automated requests may not be allowed under some terms of service. Judge for yourself; use at your own risk.

## 📄 License

[MIT](LICENSE)
