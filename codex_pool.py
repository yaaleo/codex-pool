#!/usr/bin/env python3
"""codex-pool: stitch several Codex and Claude Code accounts ("seats") into one pool.

Every feature is optional, use only what you need:
  pool    tasks go to the seat with the most quota to spare and move to the next seat when one hits
          a limit (codex exec / review through the codex shim; claude -p through the claude shim)
  prime   start idle 5-hour windows early with a one-line request (scheduled: install.sh --prime)
  limits  every seat's quota at a glance
  delegate  a Claude session hands a big task to another Claude seat and gets back only a short report

  codex-pool add NAME [--claude] [--home PATH|default] [--no-pool] [--no-prime] [--reserve]
  codex-pool init seat1 seat2 ...                      shortcut: add several Codex seats
  codex-pool login NAME [--device-auth] [--open-browser]
  codex-pool remove NAME | status | limits
  codex-pool run [--claude] "task" [-- extra args]     run one task on the pool
  codex-pool claude [claude args]                      Claude Code on the Claude seat with the most quota
  codex-pool delegate [--review] [--resume ID] "brief" another Claude seat does the task; prints a short report
  codex-pool prime [NAME...] [--dry-run]               start idle 5-hour windows
  codex-pool strategy [balance|order] | lang [auto|zh|en] | reset [NAME...]
  codex-pool reserve-usual [claude|codex] [on|off]     keep the seat your usual login is on in reserve
  codex-pool fallback [codex|claude] [on|off|ORDER]    when a model stays at capacity, hand the task to the other provider
  codex-pool shim ... / claude-shim ...                what ~/.local/bin/codex and ~/.local/bin/claude call

Scheduling (balance, the default): among seats of the right kind that aren't cooling down, prefer the
highest "weekly % left / hours until the weekly reset", so quota that would expire unused goes first and
the seats drain together. Seats nearly out of their 5-hour window go last; resume prefers the seat that
owns the session. Reserve seats (add --reserve, e.g. the account you also use in an app) guard their
5-hour window: they join the balancing with their score x 0.5, and while their 5-hour window has under
50% left they are kept for you, used only when no other seat of their kind is available. With
reserve-usual on for a kind, any seat on the same account as your usual login (~/.claude.json /
~/.codex/auth.json) is a reserve seat too, and that follows the login when it switches accounts.
Usage limit / 429 -> that seat cools down and the task resumes on the next seat (the session file is
copied over); 401 / expired login -> the seat is disabled until you log in again.

Model at capacity ("Selected model is at capacity", Claude's 529 Overloaded) is the provider being busy, not
the seat's quota: no cooldown, no seat switch. The same seat retries the same model after 30, 60, 90 and
120 s, resuming the same session. Still busy after that (about 5 minutes) -> the task goes to the other
provider (Codex -> a Claude seat on opus; Claude, delegate included -> a Codex seat) with a short handoff
note, since a session can't cross providers. Permissions only ever get stricter, each provider gets a task
at most once, and a receiver that is busy too retries twice (after 30 and 60 s), then gives up. Tasks
whose output or limits can't carry over (a JSON event stream, --worktree, --max-turns...) only retry.
Claude receivers get Read / Grep / Glob, plus Edit / Write under acceptEdits when the source can write.
Bash is disabled, and the receiver lists checks for the caller to run. Web tools require live web search.

Logging in a Claude seat doesn't let the browser open by itself (one click there would bind whatever
account it is signed in to): the login link goes to the clipboard and the terminal, to paste into a
private window. --open-browser, and seats on your usual login (--home default), keep the old way.

Delegate: a Claude session runs `codex-pool delegate "brief"` and another Claude seat (picked like any
pooled task) does the work with acceptEdits and Bash, except that git push / commit / tag, gh, sudo,
rm -rf and publishing or messaging commands are always denied. stdout gets only its short report and a
summary line; the full run goes to $CODEX_POOL_ROOT/delegate-logs/. A delegate can't delegate again.

Environment: CODEX_POOL_ROOT (default ~/.codex-pool), CODEX_BIN / CLAUDE_BIN (the real CLIs),
CODEX_POOL_LANG (zh / en), CODEX_POOL_BYPASS=1 (the shims pass everything straight through),
CODEX_POOL_NO_CLIPBOARD=1 (Claude logins leave the clipboard alone), CODEX_POOL_DELEGATE_MODEL /
CODEX_POOL_DELEGATE_EFFORT (delegate's defaults: opus / max), CODEX_POOL_BUSY_WAITS (seconds between
busy retries, default 30,60,90,120), CODEX_POOL_NO_FALLBACK=1 (busy tasks only retry, never change
provider), CODEX_POOL_FALLBACK_CLAUDE_MODEL (the model a Claude seat takes over with; default opus).
"""
import argparse
import base64
import contextlib
import datetime as dt
import fcntl
import json
import math
import os
import plistlib
import queue
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from fnmatch import fnmatchcase
from pathlib import Path

ROOT = Path(os.environ.get("CODEX_POOL_ROOT", str(Path.home() / ".codex-pool"))).expanduser()
SEATS_DIR = ROOT / "seats"
SHARED_DIR = ROOT / "shared"
STATE_FILE = ROOT / "state.json"
LOCK_FILE = ROOT / "state.lock"
APP_BUNDLED_CODEX = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"


def _lang_code(v):
    v = str(v or "").strip().lower()
    if v in ("", "auto", "c", "posix") or v.startswith("c."):
        return None
    return "zh" if v.startswith("zh") else "en"


def detect_lang():
    """输出语言：CODEX_POOL_LANG > `codex-pool lang` 的设置 > LC_ALL / LC_MESSAGES / LANG > macOS 系统语言 > 英文。"""
    got = _lang_code(os.environ.get("CODEX_POOL_LANG"))
    if not got:
        with contextlib.suppress(Exception):
            got = _lang_code(json.loads(STATE_FILE.read_text()).get("lang"))
    for k in ("LC_ALL", "LC_MESSAGES", "LANG"):
        got = got or _lang_code(os.environ.get(k))
    if not got and sys.platform == "darwin":
        with contextlib.suppress(Exception):
            with open(Path.home() / "Library/Preferences/.GlobalPreferences.plist", "rb") as f:
                got = _lang_code((plistlib.load(f).get("AppleLanguages") or [""])[0])
    return got or "en"


UI_LANG = detect_lang()


def T(zh, en):
    """按当前输出语言挑一句。"""
    return zh if UI_LANG == "zh" else en


CODEX, CLAUDE = "codex", "claude"  # 两种席位
STATE_VERSION = 2
EXIT_ALL_COOLING = 75  # EX_TEMPFAIL：所有席位都在冷却
MIN_COOLDOWN = 60
RESET_MARGIN = 30
DEFAULT_RESUME_PROMPT = T(
    "上一轮因为账号用量限制被中断了。请检查当前工作区状态，从中断的地方继续完成原任务，不要重复已完成的步骤。",
    "The previous turn was interrupted by an account usage limit. Check the current state of the workspace and "
    "continue the original task from where it stopped. Don't repeat steps that are already done.",
)
BUSY_RESUME_PROMPT = T(
    "上一轮因为模型满了（服务繁忙）被中断了。请检查当前工作区状态，从中断的地方继续完成原任务，不要重复已完成的步骤。",
    "The previous turn was interrupted because the model was at capacity. Check the current state of the workspace "
    "and continue the original task from where it stopped. Don't repeat steps that are already done.",
)
BUSY_WAITS = (30, 60, 90, 120)  # 模型满了：同一席位重试前各等几秒，一共约 5 分钟（CODEX_POOL_BUSY_WAITS 可改）


def busy_waits():
    """busy 时同一席位重试前各等几秒：CODEX_POOL_BUSY_WAITS（逗号分隔，比如 "0,0"），没设或写错就用 BUSY_WAITS。"""
    v = os.environ.get("CODEX_POOL_BUSY_WAITS")
    if v is not None:
        try:
            waits = tuple(float(x) for x in v.split(",")) if v.strip() else ()
            # 秒数还得落在平台 sleep 可表示的范围内。
            if all(math.isfinite(w) and 0 <= w <= 2**31 - 1 for w in waits):
                return waits
        except ValueError:
            pass
        log(T("CODEX_POOL_BUSY_WAITS 无效，使用默认重试间隔",
              "Invalid CODEX_POOL_BUSY_WAITS; using the default retry delays"))
    return BUSY_WAITS


def fmt_dur(secs):
    return T(f"{secs / 60:.0f} 分钟", f"{secs / 60:.0f} min") if secs >= 90 else T(f"{secs:.0f} 秒", f"{secs:.0f} s")


# 模型满了（服务商那边忙，不是账号额度）。要先认它：这些说法不能被当成撞线 / 限流 / 登录失效
BUSY_RE = re.compile(r"at capacity|server_is_overloaded|server is overloaded|\bcapacity (?:is )?unavailable\b|\boverloaded\b",
                     re.I)
# API Error: 529 {… "overloaded_error" …} / API Error: Repeated 529 Overloaded errors / API Error: 529 status code (no body)
CLAUDE_BUSY_RE = re.compile(r"API Error:?\D{0,20}\b529\b|overloaded_error|\boverloaded\b", re.I)

# 额度是按成员算的（实测同一工作空间的两个成员用量各自独立），所以只冷却撞线的那个席位
LIMIT_RE = re.compile(
    r"usage limit|usage_limit|out of credits|credits?_depleted|refill|purchase more credits|quota", re.I
)
RATE_RE = re.compile(r"\b429\b|too many requests|rate.?limit", re.I)
AUTH_RE = re.compile(
    r"\b401\b|unauthorized|refresh.?token|log ?in again|sign in again|not logged in|re-?authenticat|token (has )?expired",
    re.I,
)
# Claude Code 撞线时的说法：You've hit your 5-hour limit · resets 2pm (America/Chicago) / Claude AI usage limit reached|<epoch>
CLAUDE_LIMIT_RE = re.compile(r"hit your .{0,20}limit|usage limit|limit reached|usage_limit_reached|out of extra usage", re.I)
CLAUDE_AUTH_RE = re.compile(r"invalid api key|run /login|oauth token|authentication_error|\b401\b|not logged in", re.I)


def log(msg):
    print(f"[pool {time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def fmt_ts(ts):
    return dt.datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


SHIM_MARKER = b"codex-pool-shim"
CLAUDE_SHIM_MARKER = b"codex-pool-claude-shim"


def _is_shim(path, marker=SHIM_MARKER):
    try:
        with open(path, "rb") as f:
            return marker in f.read(4096)
    except OSError:
        return False


CODEX_MISSING = T("找不到 codex：装一下 `npm i -g @openai/codex`，或设 CODEX_BIN=/path/to/codex"
                  "（定时任务里找不到的话，重新运行 sh install.sh --prime）",
                  "codex not found: install it with `npm i -g @openai/codex`, or set CODEX_BIN=/path/to/codex "
                  "(if only the scheduled job can't find it, re-run sh install.sh --prime)")


def codex_path():
    """真正的 codex（跳过我们自己放在 PATH 上的 codex 包装），找不到返回 None。"""
    b = os.environ.get("CODEX_BIN")
    if b:
        return b if os.path.exists(b) else None
    for d in os.environ.get("PATH", "").split(os.pathsep):
        c = os.path.join(d, "codex")
        if os.path.isfile(c) and os.access(c, os.X_OK) and not _is_shim(c):
            return c
    return APP_BUNDLED_CODEX if os.path.exists(APP_BUNDLED_CODEX) else None


def codex_bin():
    b = codex_path()
    if not b:
        sys.exit(CODEX_MISSING)
    return b


# ---------------- 席位：Codex 或 Claude，各用自己的配置目录（CODEX_HOME / CLAUDE_CONFIG_DIR） ----------------

_CFG = None  # 席位名 -> {"provider", "home"}；每次进出 locked_state() 都会同步一次


def _sync_cfg(st):
    global _CFG
    # 整体换一个新字典：预热时几个线程同时在读，不能让它们看到清空了一半的
    _CFG = {n: {"provider": s.get("provider", CODEX), "home": s.get("home")}
            for n, s in (st.get("seats") or {}).items()}


def seat_cfg(name):
    if _CFG is None:
        with contextlib.suppress(Exception):
            _sync_cfg(json.loads(STATE_FILE.read_text()))
    return (_CFG or {}).get(name) or {"provider": CODEX, "home": None}


def provider(name):
    return seat_cfg(name)["provider"]


def is_default_home(name):
    return seat_cfg(name).get("home") == "default"


def seat_home(name):
    """席位的配置目录。home 是 "default" 时就是你平时的登录（~/.codex 或 ~/.claude）。"""
    h = seat_cfg(name).get("home")
    if h == "default":
        return Path.home() / (".claude" if provider(name) == CLAUDE else ".codex")
    return Path(h).expanduser() if h else SEATS_DIR / name


def seat_env(name):
    if provider(name) == CLAUDE:
        env = claude_env()
        if is_default_home(name):
            env.pop("CLAUDE_CONFIG_DIR", None)
        else:
            env["CLAUDE_CONFIG_DIR"] = str(seat_home(name))
        return env
    env = os.environ.copy()
    env["CODEX_HOME"] = str(seat_home(name))
    # 环境里的 API key 会盖过席位自己的 ChatGPT 登录，去掉
    for k in ("OPENAI_API_KEY", "CODEX_API_KEY"):
        env.pop(k, None)
    return env


def seat_names(st, kind=None, flag=None):
    """按添加顺序列出席位；kind 只要 codex / claude，flag 只要 pool / prime 开着的（默认都开）。"""
    out = []
    for n in st["order"]:
        s = st["seats"].get(n, {})
        if (kind is None or s.get("provider", CODEX) == kind) and (flag is None or s.get(flag, True)):
            out.append(n)
    return out


def login_file(kind, home=None):
    """登录信息在哪个文件。home 是 None 表示你平时的登录：~/.claude.json（在 ~/.claude 外面）或 ~/.codex/auth.json；
    别的配置目录（CLAUDE_CONFIG_DIR / CODEX_HOME）是目录里的 .claude.json / auth.json。"""
    if kind == CLAUDE:
        return Path.home() / ".claude.json" if home is None else Path(home) / ".claude.json"
    return Path(home or Path.home() / ".codex") / "auth.json"


def seat_login_file(name):
    """席位的登录文件；--home default 的席位和你平时的登录是同一个文件。"""
    return login_file(provider(name), None if is_default_home(name) else seat_home(name))


def read_claude_account(f):
    """.claude.json 里登录的账号（oauthAccount），没登录返回 None。不用起进程，很快。"""
    with contextlib.suppress(Exception):
        return json.loads(Path(f).read_text()).get("oauthAccount") or None
    return None


def claude_account(name):
    """Claude 席位登录的账号，没登录返回 None。"""
    return read_claude_account(seat_login_file(name))


# ---------------- 状态文件（带文件锁，可多个任务并发跑） ----------------

def migrate(st):
    """1.x 的状态文件升级到 2.0：原来的席位都是 Codex；1.x 默认也会预热命令行 Claude（你平时的登录），
    所以把它加成一个叫 claude 的席位，行为不变。"""
    if st.get("version") == STATE_VERSION:
        return
    for n in st["order"]:
        st["seats"].setdefault(n, {}).setdefault("provider", CODEX)
    if st["order"] and "claude" not in st["seats"]:
        with contextlib.suppress(Exception):
            if json.loads((Path.home() / ".claude.json").read_text()).get("oauthAccount"):
                st["seats"]["claude"] = {"provider": CLAUDE, "home": "default"}
                st["order"].append("claude")
    st["version"] = STATE_VERSION


@contextlib.contextmanager
def locked_state():
    ROOT.mkdir(parents=True, exist_ok=True)
    with open(LOCK_FILE, "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            st = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
        except json.JSONDecodeError:
            st = {}
        st.setdefault("order", [])
        st.setdefault("seats", {})
        migrate(st)
        _sync_cfg(st)
        yield st
        _sync_cfg(st)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, indent=2, ensure_ascii=False))
        os.replace(tmp, STATE_FILE)


def pool_has(kind):
    """池子里有没有这种进池子的席位。只读、不加锁（状态文件是整体替换写入的），shim 每次调用都要看，越轻越好。"""
    with contextlib.suppress(Exception):
        st = json.loads(STATE_FILE.read_text())
        seats = st.get("seats") or {}
        return any((seats.get(n) or {}).get("provider", CODEX) == kind and (seats.get(n) or {}).get("pool", True)
                   for n in st.get("order", []))
    return False


def logged_in(name):
    if provider(name) == CLAUDE:
        return claude_account(name) is not None
    return (seat_home(name) / "auth.json").exists()


def usable(st, name):
    return logged_in(name) and not st["seats"].get(name, {}).get("disabled")


LIMITS_TTL = 600   # 额度快照多久刷新一次（查询免费，约 1-2 秒）
STICKY = 0.85      # 上一个任务用的席位，分数不比最好的差 15% 以上就接着用（少来回切换，缓存更热）
LOW_5H = 15        # 5 小时窗口剩不到这么多 %，往后放（快撞线了，免得跑一半被迫换席位）
LOW_WEEK = 5       # 每周剩不到这么多 %，resume 也不回原席位
RESERVE_KEEP_5H = 50  # 备用席位的 5 小时窗口剩不到这么多 %，就留给你（同类的其它席位都用不了时才用）
RESERVE_FACTOR = 0.5  # 备用席位参加按额度平衡时，分数乘这个数


def seat_limits(st, name, now):
    """缓存里的额度快照；过了重置时间的窗口当作满的。返回 (5小时剩%, 每周剩%, 每周重置时间)。"""
    lim = st["seats"].get(name, {}).get("limits") or {}
    h_left, w_left, w_reset = lim.get("h_left"), lim.get("w_left"), lim.get("w_reset")
    if lim.get("h_reset") and lim["h_reset"] <= now:
        h_left = 100
    if w_reset and w_reset <= now:
        w_left, w_reset = 100, w_reset + 7 * 86400
    return h_left, w_left, w_reset


def seat_score(st, name, now):
    """越大越该先用：每周剩余 % ÷ 离每周重置的小时数（用不完就作废的先用）。不知道额度的当作满的。"""
    h_left, w_left, w_reset = seat_limits(st, name, now)
    if w_left is None:
        w_left, w_reset = 100, now + 7 * 86400
    hours = max(1.0, ((w_reset or now + 7 * 86400) - now) / 3600)
    score = w_left / hours
    if h_left is not None and h_left < LOW_5H:
        score *= 0.2
    return score


def seat_low(st, name, now):
    h_left, w_left, _ = seat_limits(st, name, now)
    return (h_left is not None and h_left < LOW_5H) or (w_left is not None and w_left < LOW_WEEK)


LAST_KEY = {CODEX: "last_seat", CLAUDE: "last_claude_seat"}


def ready_seats(st, now, kind=CODEX):
    return [n for n in seat_names(st, kind, "pool")
            if usable(st, n) and st["seats"].get(n, {}).get("cooldown_until", 0) <= now]


_USUAL = {}  # 你平时的登录是哪个账号：种类 -> 身份 or None。一个命令里只读一次


def usual_identity(kind):
    """你平时的登录（~/.claude.json 或 ~/.codex/auth.json）现在是哪个账号，读法和 --home default 的席位一模一样。
    选席位时是在状态锁里调的，所以只读一次文件、不起进程，结果在这个进程里一直沿用。"""
    if kind not in _USUAL:
        _USUAL[kind] = identity_at(kind, login_file(kind))
    return _USUAL[kind]


def email_key(ident):
    """拿来比对账号的邮箱（不分大小写）。没登录、读不出邮箱（"?"）、API key 登录都返回 None，什么都不匹配。"""
    e = str((ident or {}).get("email") or "").strip().lower()
    return e if "@" in e else None


def on_usual_account(name):
    """席位登录的是不是你平时的登录那个账号（按邮箱比；--home default 的席位本来就是）。读不出来的一律不算。"""
    with contextlib.suppress(Exception):  # 登录文件坏了也不能让选席位出错：当它不是
        key = email_key(usual_identity(provider(name)))
        return key is not None and email_key(read_identity(name)) == key
    return False


def reserve_usual_on(st, kind):
    """codex-pool reserve-usual：这一类席位的备用跟不跟随你平时的登录（默认不跟随）。"""
    return bool((st.get("reserve_usual") or {}).get(kind))


def usual_reserve(st, name):
    """reserve-usual 开着时，进池子、和你平时的登录同一个账号的席位自动算备用：你平时的登录换了账号，备用跟着换。"""
    s = st["seats"].get(name, {})
    return bool(reserve_usual_on(st, s.get("provider", CODEX)) and s.get("pool", True) and on_usual_account(name))


def usual_reserve_seats(st, kind):
    """和你平时的登录同一个账号、进池子的 kind 席位（reserve-usual 打开时它们自动当备用）。"""
    return [n for n in seat_names(st, kind, "pool") if on_usual_account(n)]


def is_reserve(st, name):
    """备用席位保护的是 5 小时窗口（比如你在 App 里要用的那个号）：照样参加按额度平衡，分数乘 RESERVE_FACTOR；
    5 小时窗口剩不到 RESERVE_KEEP_5H % 时先留给你（见 seat_plan）。
    手动设的（add --reserve），或者 reserve-usual 开着时和你平时的登录同一个账号的。"""
    return bool(st["seats"].get(name, {}).get("reserve")) or usual_reserve(st, name)


def reserve_5h_low(st, name, now):
    """最近一次知道的 5 小时窗口剩不到 RESERVE_KEEP_5H %。不知道的不算；过了重置时间的当作 100%（seat_limits）。"""
    h_left = seat_limits(st, name, now)[0]
    return h_left is not None and h_left < RESERVE_KEEP_5H


def seat_plan(st, now, kind=CODEX, exclude=()):
    """怎么选席位：返回 (候选, 最终分数, 留给你的备用席位, 席位 -> 是不是备用)。
    候选是能用的席位，但备用席位的 5 小时窗口剩不到 RESERVE_KEEP_5H % 时先留给你，不算候选；一个候选都没有时
    （非备用的都用不了，备用的又都不到这个数），退回到能用的备用席位，这是最后的办法。
    分数 = seat_score（每周额度先平衡），备用席位再乘 RESERVE_FACTOR。pick_seat 和 limits 都按这个来。
    exclude 里的席位当作用不了（delegate --review 要换一个席位）。"""
    ready = [n for n in ready_seats(st, now, kind) if n not in exclude]
    reserve = {n: is_reserve(st, n) for n in ready}
    kept = [n for n in ready if reserve[n] and reserve_5h_low(st, n, now)]
    cands = [n for n in ready if n not in kept]
    if not cands:
        cands, kept = kept, []
    scores = {n: seat_score(st, n, now) * (RESERVE_FACTOR if reserve[n] else 1) for n in cands}
    return cands, scores, kept, reserve


def pick_seat(st, now, preferred=None, kind=CODEX, exclude=()):
    cands, scores, _, reserve = seat_plan(st, now, kind, exclude)
    if not cands:
        return None
    if preferred in cands and not seat_low(st, preferred, now):
        return preferred  # resume：回到会话原来的席位（它得是候选：留给你的备用席位不回，会话会搬过去）
    if st.get("strategy", "balance") == "order":
        return min(cands, key=lambda n: reserve[n])  # 按添加顺序，备用席位排在其它席位后面
    best = max(cands, key=lambda n: scores[n])  # 分数一样时按添加顺序
    last = st.get(LAST_KEY[kind])
    if last in cands and last != best and scores[last] >= STICKY * scores[best]:
        return last
    return best


def limits_summary(res):
    snap = (res or {}).get("rateLimits") or {}
    wins = [w for w in (snap.get("primary"), snap.get("secondary")) if w]
    short = next((w for w in wins if (w.get("windowDurationMins") or 0) <= 360), {})
    week = next((w for w in wins if (w.get("windowDurationMins") or 0) > 360), {})

    def left(w):
        u = w.get("usedPercent")
        return None if u is None else max(0, 100 - u)

    return {"at": int(time.time()), "h_left": left(short), "h_reset": short.get("resetsAt"),
            "w_left": left(week), "w_reset": week.get("resetsAt")}


def remember_limits(results):
    """把查到的额度记进状态文件，选席位时用。查询失败的也记下尝试时间，免得每次都卡在查询上。"""
    now = time.time()
    with locked_state() as st:
        for name, res in results.items():
            s = st["seats"].setdefault(name, {})
            s["limits_tried"] = int(now)
            if res:
                s["limits"] = limits_summary(res)


def claude_limits_summary(windows):
    """Claude 的 rate_limit_event（unifiedWindows）换成和 Codex 一样的快照格式。utilization 是 0~1。"""
    def left(w):
        u = w.get("utilization")
        return None if not isinstance(u, (int, float)) else max(0, round(100 - u * 100))

    fh, sd = windows.get("five_hour") or {}, windows.get("seven_day") or {}
    return {"at": int(time.time()), "h_left": left(fh), "h_reset": _epoch(fh.get("resetsAt")),
            "w_left": left(sd), "w_reset": _epoch(sd.get("resetsAt"))}


def remember_claude_limits(name, windows):
    if not windows:
        return
    snap = claude_limits_summary(windows)
    with locked_state() as st:
        st["seats"].setdefault(name, {})["limits"] = snap


def refresh_limits_if_stale():
    """只刷 Codex 席位：查询免费。Claude 没有免费的查询接口，靠预热和跑任务时顺带拿到的数据。"""
    with locked_state() as st:
        if st.get("strategy", "balance") != "balance":
            return
        now = time.time()
        stale = [n for n in seat_names(st, CODEX, "pool") if usable(st, n) and now - max(
            (st["seats"].get(n, {}).get("limits") or {}).get("at", 0),
            st["seats"].get(n, {}).get("limits_tried", 0)) > LIMITS_TTL]
    if not stale:
        return
    results = {}
    threads = [threading.Thread(target=lambda n=n: results.__setitem__(n, read_rate_limits(n, timeout=8)))
               for n in stale]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    remember_limits(results)


def earliest_ready(st, kind=CODEX, exclude=()):
    ts = [st["seats"].get(n, {}).get("cooldown_until", 0) for n in seat_names(st, kind, "pool")
          if usable(st, n) and n not in exclude]
    return min(ts) if ts else None


# ---------------- 限流识别 & 解析恢复时间 ----------------

def classify(msg):
    """codex 的报错归类：busy（模型满了）/ limit / rate / auth / other。busy 最先认。"""
    if not msg:
        return "other"
    if BUSY_RE.search(msg):
        return "busy"
    if LIMIT_RE.search(msg):
        return "limit"
    if RATE_RE.search(msg):
        return "rate"
    if AUTH_RE.search(msg):
        return "auth"
    return "other"


_UNIT_SECS = {"ms": 0.001, "d": 86400, "h": 3600, "m": 60, "s": 1}


def parse_reset(msg, now=None):
    """从 codex 的报错里抠出恢复时间，返回 epoch 秒；抠不到返回 None。

    见过的写法：'... or try again at 3:45 PM.' / 'try again at Dec 5th, 2026 3:45 PM.' /
    'Please try again in 1h 20m' / 'try again in 2 hours 13 minutes'
    """
    if not msg:
        return None
    now = now or time.time()
    text = msg.replace(" ", " ").replace("\xa0", " ")

    m = re.search(r"try again in ([^.\n]+(?:\.\d+[^.\n]*)?)", text, re.I)
    if m:
        total = 0.0
        for num, unit in re.findall(
            r"(\d+(?:\.\d+)?)\s*(ms|d(?:ays?)?|h(?:ours?|rs?)?|m(?:in(?:ute)?s?)?|s(?:ec(?:ond)?s?)?)\b",
            m.group(1),
            re.I,
        ):
            u = unit.lower()
            total += float(num) * _UNIT_SECS["ms" if u == "ms" else u[0]]
        if total > 0:
            return now + total

    m = re.search(r"try again at (.+?)(?:\.\s|\.?\s*$)", text, re.I)
    if m:
        s = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", m.group(1).strip())
        s = re.sub(r"\s+at\s+", " ", s)
        s = re.sub(r"\s+", " ", s)
        today = dt.datetime.fromtimestamp(now)
        for fmt, kind in (
            ("%I:%M %p", "time"),
            ("%H:%M", "time"),
            ("%b %d, %Y %I:%M %p", "full"),
            ("%B %d, %Y %I:%M %p", "full"),
            ("%b %d %I:%M %p", "noyear"),
            ("%d %b %Y %H:%M", "full"),
            ("%Y-%m-%d %H:%M", "full"),
        ):
            try:
                t = dt.datetime.strptime(s, fmt)
            except ValueError:
                continue
            if kind == "time":
                t = today.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
                if t.timestamp() <= now:
                    t += dt.timedelta(days=1)
            elif kind == "noyear":
                t = t.replace(year=today.year)
                if t.timestamp() <= now:
                    t = t.replace(year=today.year + 1)
            return t.timestamp()
    return None


# ---------------- 会话文件搬家（让另一个席位能 resume） ----------------

def find_rollout(home, thread_id):
    for base in ("sessions", "archived_sessions"):
        d = Path(home) / base
        if d.is_dir():
            hits = sorted(d.rglob(f"rollout-*{thread_id}.jsonl"), key=lambda p: p.stat().st_mtime)
            if hits:
                return hits[-1]
    return None


def copy_rollout(src_home, dst_home, thread_id):
    src = find_rollout(src_home, thread_id)
    if not src:
        return False
    rel = src.relative_to(Path(src_home))
    dst = Path(dst_home) / "sessions" / Path(*rel.parts[1:])
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def all_seat_names():
    """所有 Codex 席位（找会话文件用）。"""
    with contextlib.suppress(Exception):
        st = json.loads(STATE_FILE.read_text())
        return [n for n in st.get("order", []) if (st.get("seats", {}).get(n) or {}).get("provider", CODEX) == CODEX]
    return []


def ensure_rollout(thread_id, home):
    """把各席位里最新的那份会话文件搬到 home，让这个席位能 resume / fork 它。"""
    best = None
    for n in all_seat_names():
        f = find_rollout(seat_home(n), thread_id)
        if f and (best is None or f.stat().st_mtime > best[1].stat().st_mtime):
            best = (seat_home(n), f)
    if best and Path(best[0]) != Path(home):
        mine = find_rollout(home, thread_id)
        if not mine or mine.stat().st_mtime < best[1].stat().st_mtime:
            copy_rollout(best[0], home, thread_id)
    return best is not None


def newest_thread(cwd=None):
    """所有席位里最近的会话（可按工作目录过滤），对应 `resume --last`。"""
    want = os.path.realpath(cwd) if cwd else None
    best = None
    for n in all_seat_names():
        d = seat_home(n) / "sessions"
        if not d.is_dir():
            continue
        for f in d.rglob("rollout-*.jsonl"):
            try:
                with open(f) as fh:
                    meta = json.loads(fh.readline()).get("payload") or {}
            except Exception:
                continue
            if want and os.path.realpath(meta.get("cwd") or "") != want:
                continue
            if best is None or f.stat().st_mtime > best[0]:
                best = (f.stat().st_mtime, meta.get("id"))
    return best[1] if best else None


# ---------------- 查询额度（codex app-server 的只读方法 account/rateLimits/read） ----------------

def read_rate_limits(name, timeout=40):
    """返回后端给这个席位的用量快照（dict），失败返回 None。"""
    b = codex_path()
    if not b:
        return None
    try:
        p = subprocess.Popen([b, "app-server"], env=seat_env(name), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
    except OSError:
        return None
    lines = queue.Queue()

    def reader():
        for l in p.stdout:
            lines.put(l)
        lines.put(None)  # 进程退出了，别傻等到超时

    threading.Thread(target=reader, daemon=True).start()
    deadline = time.time() + timeout

    def send(obj):
        p.stdin.write(json.dumps(obj) + "\n")
        p.stdin.flush()

    def wait(req_id):
        while True:
            line = lines.get(timeout=max(1, deadline - time.time()))
            if line is None:
                raise EOFError("app-server exited")
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == req_id:
                return msg

    try:
        send({"id": 1, "method": "initialize",
              "params": {"clientInfo": {"name": "codex-pool", "version": "0.1"}}})
        wait(1)
        send({"method": "initialized"})
        send({"id": 2, "method": "account/rateLimits/read", "params": {"excludeResetCreditDetails": True}})
        return wait(2).get("result")
    except Exception:
        return None
    finally:
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()


def limits_verdict(res):
    """(能不能用: True/False/None, 恢复时间 epoch 或 None)"""
    if not res:
        return None, None
    snap = res.get("rateLimits") or {}
    credits = snap.get("credits") or {}
    windows = [w for w in (snap.get("primary"), snap.get("secondary")) if w]
    full = [w["resetsAt"] for w in windows if (w.get("usedPercent") or 0) >= 100 and w.get("resetsAt")]
    il = snap.get("individualLimit") or {}
    if snap.get("spendControlReached") and il.get("resetsAt"):
        full.append(il["resetsAt"])
    allowed = res.get("ordinaryUsageAllowed")
    if allowed is None and windows:
        allowed = not full
    if allowed is None:
        return None, None
    usable = bool(allowed or credits.get("hasCredits") or credits.get("unlimited"))
    return usable, (max(full) if full and not usable else None)


def fmt_window(w):
    """和 Codex App 的用量面板一致，显示剩余百分比。"""
    if not w:
        return "-"
    used = w.get("usedPercent")
    pct = f"{max(0, 100 - used)}%" if isinstance(used, int) else "?"
    left = T(f"剩 {pct}", f"{pct} left")
    reset = T(f"，{fmt_ts(w['resetsAt'])} 重置", f", resets {fmt_ts(w['resetsAt'])}") if w.get("resetsAt") else ""
    return f"{left}{reset}"


def fmt_credits(c):
    if not c:
        return "-"
    if c.get("unlimited"):
        return T("不限", "unlimited")
    return str(c.get("balance") or 0) if c.get("hasCredits") else "0"


def fmt_left(left, reset):
    pct = "?" if left is None else f"{left}%"
    return T(f"剩 {pct}", f"{pct} left") + (T(f"，{fmt_ts(reset)} 重置", f", resets {fmt_ts(reset)}") if reset else "")


def claude_view(st, name, now):
    """Claude 席位记下的额度快照（过了重置时间的窗口当作满的）：(5h剩, 5h重置, 周剩, 周重置, 记录时间) 或 None。"""
    lim = st["seats"].get(name, {}).get("limits")
    if not lim:
        return None
    h_left, h_reset, w_left, w_reset = lim.get("h_left"), lim.get("h_reset"), lim.get("w_left"), lim.get("w_reset")
    if h_reset and h_reset <= now:
        h_left, h_reset = 100, None
    if w_reset and w_reset <= now:
        w_left, w_reset = 100, None
    return h_left, h_reset, w_left, w_reset, lim.get("at")


def cmd_limits(a):
    with locked_state() as st:
        names = a.seats or list(st["order"])
        unknown = [n for n in names if n not in st["seats"]]
        kinds = {n: st["seats"].get(n, {}).get("provider", CODEX) for n in names}
    if unknown:
        sys.exit(T(f"没有这些席位：{', '.join(unknown)}", f"No such seats: {', '.join(unknown)}"))
    codex_names = [n for n in names if kinds[n] == CODEX]
    claude_names = [n for n in names if kinds[n] == CLAUDE]
    if codex_names and not codex_path():
        print(CODEX_MISSING, file=sys.stderr)
    results = {}
    threads = [threading.Thread(target=lambda n=n: results.__setitem__(n, read_rate_limits(n)))
               for n in codex_names if logged_in(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    remember_limits(results)
    for n in claude_names:
        if logged_in(n):
            scan_claude_transcripts(n)  # 交互式会话里撞线的记录也算上

    nw = max([8] + [len(n) for n in names])
    ww = 22 if UI_LANG == "zh" else 30
    now = time.time()
    with locked_state() as st:
        for name in codex_names:
            if not logged_in(name):
                print(f"{name:{nw}s} {T('未登录', 'not logged in')}")
                continue
            res = results.get(name)
            if not res:
                print(f"{name:{nw}s} {T('查询失败（网络或登录问题）', 'query failed (network or login problem)')}")
                continue
            snap = res.get("rateLimits") or {}
            can_use, reset = limits_verdict(res)
            hit = snap.get('rateLimitReachedType') or '?'
            verdict = T("可用", "available") if can_use else T(f"已撞上限（{hit}）", f"limit reached ({hit})")
            print(f"{name:{nw}s} {T('5小时', '5h')} {fmt_window(snap.get('primary')):{ww}s} "
                  f"{T('每周', 'week')} {fmt_window(snap.get('secondary')):{ww}s} "
                  f"{T('空间额度', 'credits')} {fmt_credits(snap.get('credits')):4s} → {verdict}")
            if a.no_sync:
                continue
            s = st["seats"].setdefault(name, {})
            if can_use is False and reset:
                s["cooldown_until"] = reset + RESET_MARGIN
                s["last_error"] = f"rateLimits: {snap.get('rateLimitReachedType')}"
                print(f"{'':{nw}s} └ {T('冷却设为到', 'cooling down until')} {fmt_ts(s['cooldown_until'])}")
            elif can_use and s.get("cooldown_until", 0) > now:
                s.pop("cooldown_until", None)
                s.pop("last_error", None)
                print(f"{'':{nw}s} └ {T('后端显示可用，已解除冷却', 'backend says available, cooldown cleared')}")
        for name in claude_names:
            if not logged_in(name):
                print(f"{name:{nw}s} {T('未登录', 'not logged in')}")
                continue
            s = st["seats"].get(name, {})
            cool = s.get("cooldown_until", 0) > now
            verdict = T(f"冷却到 {fmt_ts(s.get('cooldown_until', 0))}", f"cooling until {fmt_ts(s.get('cooldown_until', 0))}") \
                if cool else T("可用", "available")
            v = claude_view(st, name, now)
            if not v:
                print(f"{name:{nw}s} " + T("还没有额度数据（Claude 没有免费的查询接口，预热或跑过任务后就有）",
                                           "no quota data yet (Claude has no free quota query; it shows up after a "
                                           "prime or a task)") + f" → {verdict}")
                continue
            h_left, h_reset, w_left, w_reset, at = v
            print(f"{name:{nw}s} {T('5小时', '5h')} {fmt_left(h_left, h_reset):{ww}s} "
                  f"{T('每周', 'week')} {fmt_left(w_left, w_reset):{ww}s} "
                  + T(f"（{fmt_ts(at or now)} 的数据）", f"(as of {fmt_ts(at or now)})") + f" → {verdict}")
    with locked_state() as st:
        now = time.time()
        strat = st.get("strategy", "balance")
        for kind, label in ((CODEX, "Codex"), (CLAUDE, "Claude")):
            if not any(kinds.get(n) == kind for n in names) or not seat_names(st, kind, "pool"):
                continue
            cands, scores, kept, reserve = seat_plan(st, now, kind)  # 和 pick_seat 用同一套规则
            if strat == "balance" and len(cands) > 1:
                mark = T(f"（备用 ×{RESERVE_FACTOR:g}）", f" (reserve ×{RESERVE_FACTOR:g})")
                print(T(f"{label} 优先级（每周剩余% ÷ 离每周重置的小时数，越大越先用）：",
                        f"{label} priority (weekly % left ÷ hours to the weekly reset, highest first): ") +
                      "  ".join(f"{n} {scores[n]:.2f}" + (mark if reserve[n] else "")
                                for n in sorted(cands, key=lambda n: -scores[n])))
            for n in kept:
                h_left = seat_limits(st, n, now)[0]
                print(T(f"{label} 备用席位 {n} 留给你：5小时剩 {h_left}% < {RESERVE_KEEP_5H}%",
                        f"{label} reserve seat {n} kept for you: 5h {h_left}% < {RESERVE_KEEP_5H}%"))
            nxt = pick_seat(st, now, kind=kind)
            print(T(f"新的 {label} 任务会先用：{nxt or '（没有可用席位）'}",
                    f"Next {label} task goes to: {nxt or '(no seat available)'}")
                  + ("" if strat == "balance" else T("（order 规则：按顺序）", " (order rule: in sequence)")))


# ---------------- prime：给还没开始计时的 5 小时窗口发一个极小任务，让它开始倒计时 ----------------

PRIME_PROMPT = "Reply with exactly: OK"
PRIME_LOG = ROOT / "prime.log"


def plog(msg):
    line = f"[{time.strftime('%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    with contextlib.suppress(OSError), open(PRIME_LOG, "a") as f:
        f.write(line + "\n")


def window_started(w, now):
    """5 小时窗口是否已经在计时。没开始的窗口，后端给的重置时间总是「现在 + 窗口长度」（每查一次往后挪）。"""
    if not w:
        return None
    reset, mins = w.get("resetsAt"), w.get("windowDurationMins")
    if reset and reset <= now:
        return False  # 已经过了重置时间，这个窗口结束了
    if (w.get("usedPercent") or 0) > 0:
        return True
    if not reset or not mins:
        return None
    return (now + mins * 60) - reset > 30  # 没开始的窗口实测误差不到 1 秒


def query_with_retry(names, tries=3, gap=20):
    """并行查额度；刚从睡眠唤醒时网络可能还没好，全部失败就等一会儿再试。"""
    results = {}
    for i in range(tries):
        todo = [n for n in names if not results.get(n)]
        threads = [threading.Thread(target=lambda n=n: results.__setitem__(n, read_rate_limits(n))) for n in todo]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if all(results.get(n) for n in names) or i == tries - 1:
            break
        time.sleep(gap)
    return results


def prime_seat(name, effort, model=None, tries=2, gap=20):
    """在这个席位上跑一次极小的 codex exec。返回 (成功?, 说明)。"""
    workdir = ROOT / "prime-workdir"  # 空目录：没有 AGENTS.md、没有代码，上下文最小
    workdir.mkdir(parents=True, exist_ok=True)
    cmd = [codex_bin(), "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
           "-c", f'model_reasoning_effort="{effort}"', "-C", str(workdir)]
    if model:
        cmd += ["-m", model]
    cmd.append(PRIME_PROMPT)
    why = "?"
    for i in range(tries):
        try:
            p = subprocess.run(cmd, env=seat_env(name), stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, timeout=120)
            out, rc = p.stdout, p.returncode
        except subprocess.TimeoutExpired:
            out, rc = "", -1
        usage, err = None, None
        for line in out.splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "turn.completed":
                usage = ev.get("usage") or {}
            elif ev.get("type") == "turn.failed":
                err = (ev.get("error") or {}).get("message") or err
            elif ev.get("type") == "error" and not str(ev.get("message", "")).startswith("Reconnecting"):
                err = ev.get("message") or err
        if usage is not None and rc == 0:
            ti, tc, to = (usage.get(k, "?") for k in ("input_tokens", "cached_input_tokens", "output_tokens"))
            return True, T(f"tokens 输入 {ti}（缓存 {tc}） 输出 {to}", f"tokens: {ti} in ({tc} cached), {to} out")
        why = err or T(f"codex 退出码 {rc}", f"codex exit code {rc}")
        if classify(why) in ("limit", "auth"):
            break  # 撞上限 / 登录失效，重试没用
        if i < tries - 1:
            time.sleep(gap)
    return False, why[:300]


PRIME_STATE = ROOT / "prime_state.json"  # 每个席位下次什么时候再看：{"seat1": {"next_check": epoch, "note": "..."}}
RETRY_LATER = 1800  # 查不到 / 发送失败：半小时后再试
RESET_SLACK = 10  # 重置时间过后多等几秒再去看
LOOKAHEAD = 540  # 定时检查每 10 分钟一次：下一次检查之前（留 1 分钟余量）会到期的，就等到那一刻再处理，
                 # 这样每个窗口都在刷新后十几秒内被处理


def load_prime_state():
    try:
        return json.loads(PRIME_STATE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_prime_state(ps):
    tmp = PRIME_STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(ps, indent=2, ensure_ascii=False))
    os.replace(tmp, PRIME_STATE)


def schedule(ps, name, ts, note):
    ps[name] = {"next_check": int(max(ts, time.time() + 30)), "note": note}  # 至少 30 秒后，绝不原地打转


def in_quiet_hours(spec, now_dt):
    """spec 形如 "22-6"：22:00 到次日 6:00 之间不跑。"""
    if not spec or spec == "none":
        return False
    a, b = (int(x) for x in spec.split("-"))
    h = now_dt.hour
    return (h >= a or h < b) if a > b else (a <= h < b)


# ---- 命令行 Claude ----

def claude_bin():
    """真正的 claude（跳过我们自己的 claude shim）。"""
    b = os.environ.get("CLAUDE_BIN")
    if b:
        return b if os.path.exists(b) else None
    for d in os.environ.get("PATH", "").split(os.pathsep) + [str(Path.home() / ".local/bin")]:
        c = os.path.join(d, "claude")
        if os.path.isfile(c) and os.access(c, os.X_OK) and not _is_shim(c, CLAUDE_SHIM_MARKER):
            return c
    base = APP_CLAUDE_BASE  # Claude App 自带的那份
    found = sorted(base.glob("*/*/claude.app/Contents/MacOS/claude"),
                   key=lambda p: [int(x) if x.isdigit() else 0 for x in p.relative_to(base).parts[0].split(".")])
    return str(found[-1]) if found else None


APP_CLAUDE_BASE = Path.home() / "Library/Application Support/Claude/claude-code"


def interactive_env(env, real):
    """交互式启动 / 原样转交时用：Claude App 自带的那份由 App 负责更新，别让它自己更新；其他装法照常自动更新。"""
    if str(real).startswith(str(APP_CLAUDE_BASE)):
        env["DISABLE_AUTOUPDATER"] = "1"
    elif "DISABLE_AUTOUPDATER" not in os.environ:
        env.pop("DISABLE_AUTOUPDATER", None)
    return env


def claude_env():
    env = os.environ.copy()
    # 只用命令行自己的订阅登录：别让 API key 计费，也别被外层 Claude 会话的环境带偏
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDECODE",
              "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(k, None)
    env["DISABLE_AUTOUPDATER"] = "1"
    return env


def claude_auth_status(name):
    """claude auth status 的结果（dict），给 status --check 用。"""
    b = claude_bin()
    if not b:
        return None
    try:
        p = subprocess.run([b, "auth", "status"], env=seat_env(name), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=30)
        return json.loads(p.stdout)
    except Exception:
        return None


def _epoch(v):
    if isinstance(v, str):
        with contextlib.suppress(ValueError):
            return dt.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
        return None
    if isinstance(v, (int, float)):
        return v / 1000 if v > 1e12 else v
    return None


def ping_claude(name, model):
    """在这个 Claude 席位上发一句极短的话（换掉默认系统提示、不带工具）。
    返回 (成功?, 说明, 5小时窗口重置时间 or None, 各窗口用量)。"""
    workdir = ROOT / "prime-workdir"
    workdir.mkdir(parents=True, exist_ok=True)
    cmd = [claude_bin(), "-p", "--output-format", "stream-json", "--verbose", "--model", model,
           "--system-prompt", "Reply with exactly: OK", "--tools", "", "--no-session-persistence",
           "--disable-slash-commands", "--strict-mcp-config", "--setting-sources", "", "OK?"]
    try:
        p = subprocess.run(cmd, env=seat_env(name), cwd=workdir, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=120)
        out, err, rc = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired:
        return False, T("超时", "timed out"), None, {}
    reset, result, infos, windows = None, None, [], {}
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "rate_limit_event":
            info = ev.get("rate_limit_info") or {}
            infos.append(info)
            wins = dict(info.get("unifiedWindows") or {})  # 各窗口都在这里；外层只是"最紧的那个"
            if info.get("rateLimitType") and info["rateLimitType"] not in wins:
                wins[info["rateLimitType"]] = info
            for k, wv in wins.items():
                windows[k] = wv
            r = _epoch((wins.get("five_hour") or {}).get("resetsAt"))
            reset = r or reset
        elif ev.get("type") == "result":
            result = ev
    if result and not result.get("is_error") and rc == 0:
        u = result.get("usage") or {}
        cost = result.get("total_cost_usd")
        ti, tr, tw, to = (u.get("input_tokens", "?"), u.get("cache_read_input_tokens", 0),
                          u.get("cache_creation_input_tokens", 0), u.get("output_tokens", "?"))
        info = T(f"tokens 输入 {ti}（读缓存 {tr}，写缓存 {tw}） 输出 {to}",
                 f"tokens: {ti} in ({tr} cache read, {tw} cache write), {to} out")
        if isinstance(cost, (int, float)):
            info += T(f"，按 API 价约 ${cost:.5f}", f", ~${cost:.5f} at API prices")
        for k, label in (("five_hour", T("5小时", "5h")), ("seven_day", T("每周", "week"))):
            wv = windows.get(k) or {}
            util, r = wv.get("utilization"), _epoch(wv.get("resetsAt"))
            if isinstance(util, (int, float)):
                pct = max(0, round(100 - util * 100))
                info += T(f"；{label} 剩 {pct}%", f"; {label} {pct}% left") + \
                    (T(f"，{fmt_ts(r)} 重置", f", resets {fmt_ts(r)}") if r else "")
        if not reset and infos:
            info += T("；限额事件 ", "; rate-limit events ") + json.dumps(infos, ensure_ascii=False)[:300]
        return True, info, reset, windows
    why = (result or {}).get("result") or (err.strip().splitlines() or [T(f"claude 退出码 {rc}", f"claude exit code {rc}")])[-1]
    return False, str(why)[:300], reset, windows


# ---- 主流程 ----

def prime_codex(names, ps, a, start):
    now = time.time()
    if not codex_path():  # 别报成"没联网"：说清楚是找不到 codex
        plog(CODEX_MISSING + T("；Codex 席位 6 小时后再看", "; checking the Codex seats again in 6 hours"))
        for n in names:
            schedule(ps, n, now + 6 * 3600, T("找不到 codex", "codex not found"))
        return 1
    results = query_with_retry(names, tries=2 if a.auto else 3, gap=15)
    remember_limits(results)
    if not any(results.get(n) for n in names):
        plog(T("Codex 席位都查不到额度（多半没联网，比如刚从睡眠醒来），半小时后再试",
               "Couldn't read quota for any Codex seat (probably offline, e.g. just woke from sleep); retrying in 30 min"))
        for n in names:
            schedule(ps, n, now + RETRY_LATER, T("查不到额度", "quota unavailable"))
        return 1
    todo = []
    for n in names:
        res = results.get(n)
        snap = (res or {}).get("rateLimits") or {}
        w = snap.get("primary")
        usable, reset = limits_verdict(res)
        started = window_started(w, now)
        if not res:
            plog(f"{n}: " + T("查不到额度（其他席位能查到，说明网络是通的），照样尝试启动",
                              "quota unavailable (other seats answered, so the network is up); trying anyway"))
            todo.append(n)
        elif usable is False:
            plog(f"{n}: " + T(f"已撞上限，跳过（5小时 {fmt_window(w)}）", f"limit reached, skipping (5h {fmt_window(w)})"))
            schedule(ps, n, (reset or now + 3600) + RESET_SLACK, T("已撞上限", "limit reached"))
        elif started and not a.force:
            plog(f"{n}: " + T(f"窗口已在计时，{fmt_ts(w['resetsAt'])} 重置后再看",
                              f"window already running; checking again after it resets at {fmt_ts(w['resetsAt'])}"))
            schedule(ps, n, w["resetsAt"] + RESET_SLACK, T("窗口在计时", "window running"))
        else:
            how = T("已在计时，但 --force", "already running, but --force") if started else T("未开始", "not started")
            act = T("（dry-run，不启动）", "(dry run, not starting)") if a.dry_run else T("启动", "starting")
            plog(f"{n}: " + T(f"窗口{how} → {act}", f"window {how} → {act}"))
            todo.append(n)
    if a.dry_run or not todo:
        return 0
    rc, sent = 0, []
    # 几个席位同时发：合盖时定时唤醒只醒 45 秒左右，要在这段时间里做完
    with ThreadPoolExecutor(max_workers=len(todo)) as ex:
        outcomes = list(ex.map(lambda n: (n, *prime_seat(n, a.effort, a.model)), todo))
    for n, ok, info in outcomes:
        plog(f"{n}: " + (T("已发送：", "sent: ") if ok else T("失败：", "failed: ")) + info)
        if ok:
            sent.append(n)
            continue
        rc = 1
        schedule(ps, n, time.time() + RETRY_LATER, T("发送失败：", "send failed: ") + info[:80])
        if classify(info) == "auth":
            with locked_state() as st:
                st["seats"].setdefault(n, {})["disabled"] = True
    if sent:
        time.sleep(3)  # 给后端一点时间记账
        after = query_with_retry(sent, tries=2, gap=10)
        remember_limits(after)
        for n in sent:
            snap = (after.get(n) or {}).get("rateLimits") or {}
            w = snap.get("primary") or {}
            plog(f"{n}: " + T(f"现在 5小时 {fmt_window(w)}；每周 {fmt_window(snap.get('secondary'))}",
                              f"now 5h {fmt_window(w)}; week {fmt_window(snap.get('secondary'))}"))
            schedule(ps, n, (w.get("resetsAt") or time.time() + 5 * 3600) + RESET_SLACK, T("刚启动", "just started"))
    return rc


def prime_claude(name, ps, a):
    """一个 Claude 席位：到时间了就发一句话（Claude 没法免费查窗口有没有在计时，只能按上次拿到的重置时间来）。"""
    now = time.time()
    if not claude_bin():
        plog(f"{name}: " + T("找不到 claude（设 CLAUDE_BIN=/path/to/claude；定时任务里找不到的话，重新运行 "
                             "sh install.sh --prime），6 小时后再看",
                             "claude not found (set CLAUDE_BIN=/path/to/claude; if only the scheduled job can't find "
                             "it, re-run sh install.sh --prime); checking again in 6 hours"))
        schedule(ps, name, now + 6 * 3600, T("找不到 claude", "claude not found"))
        return 1
    if not logged_in(name):
        plog(f"{name}: " + T(f"命令行 Claude 没登录（运行 codex-pool login {name}），6 小时后再看",
                             f"Claude CLI not logged in (run codex-pool login {name}); checking again in 6 hours"))
        schedule(ps, name, now + 6 * 3600, T("未登录", "not logged in"))
        return 0
    if a.dry_run:
        plog(f"{name}: " + T("到时间了 → （dry-run，不发）", "due → (dry run, not sending)"))
        return 0
    ok, info, reset, windows = ping_claude(name, a.claude_model)
    remember_claude_limits(name, windows)
    if not ok:
        plog(f"{name}: " + T("失败：", "failed: ") + info)
        schedule(ps, name, (reset or now + RETRY_LATER) + RESET_SLACK, T("失败：", "failed: ") + info[:80])
        if classify_claude(info) == "auth":
            with locked_state() as st:
                st["seats"].setdefault(name, {})["disabled"] = True
        return 1
    if reset:
        fresh = abs(reset - (now + 5 * 3600)) < 300
        plog(f"{name}: " + T(f"已发送：{info}；5小时窗口{'刚启动' if fresh else '本来就在计时'}，{fmt_ts(reset)} 重置",
                             f"sent: {info}; 5h window {'just started' if fresh else 'was already running'}, "
                             f"resets {fmt_ts(reset)}"))
        schedule(ps, name, reset + RESET_SLACK, T("刚启动", "just started") if fresh else T("窗口在计时", "window running"))
    else:
        plog(f"{name}: " + T(f"已发送：{info}；但没拿到重置时间，1 小时后再看",
                             f"sent: {info}; but got no reset time, checking again in 1 hour"))
        schedule(ps, name, now + 3600, T("没拿到重置时间", "no reset time"))
    return 0


def sleep_until(ts):
    """按真实时间等：中途 Mac 睡着的话，醒来后按墙上时间算，不会多等。"""
    while (left := ts - time.time()) > 0:
        time.sleep(min(left, 15))


@contextlib.contextmanager
def stay_awake():
    """只在真正联网干活的这几秒里别让 Mac 闲置睡眠；等待期间不挡，不影响日常使用（合盖睡眠本来就挡不住）。"""
    p = None
    with contextlib.suppress(OSError):  # -w：万一本进程意外退出，caffeinate 也跟着结束
        p = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield
    finally:
        if p:
            p.terminate()


@contextlib.contextmanager
def prime_lock():
    ROOT.mkdir(parents=True, exist_ok=True)
    with open(ROOT / "prime.lock", "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        yield


def prime_round(a, codex_all, claude_all, auto):
    """处理此刻已经到期的席位。返回 (退出码, 最新的计划)。"""
    with prime_lock():
        ps = load_prime_state()
        now = time.time()

        def due(n, free_query):  # Codex 查询不花 token，手动运行时总是现查；Claude 没法白查，只按记下的重置时间来
            if a.force or (free_query and not auto):
                return True
            return ps.get(n, {}).get("next_check", 0) <= now

        codex_due = [n for n in codex_all if due(n, True)]
        claude_due = [n for n in claude_all if due(n, False)]
        if not auto:
            for n in [n for n in codex_all + claude_all if n not in codex_due + claude_due]:
                e = ps.get(n, {})
                plog(f"{n}: " + T(f"{e.get('note', '')}，{fmt_ts(e['next_check'])} 再看",
                                  f"{e.get('note', '')}; next check {fmt_ts(e['next_check'])}"))
        rc = 0
        if codex_due or claude_due:
            t0 = time.time()
            # 所有席位同时进行：合盖时定时唤醒只醒 45 秒左右
            with stay_awake(), ThreadPoolExecutor(max_workers=1 + len(claude_due)) as ex:
                futs = ([ex.submit(prime_codex, codex_due, ps, a, t0)] if codex_due else []) + \
                       [ex.submit(prime_claude, n, ps, a) for n in claude_due]
                for f in futs:
                    rc |= f.result()
            if not a.dry_run:
                save_prime_state(ps)
                plog(T(f"（本次检查用时 {time.time() - t0:.0f} 秒）", f"(this check took {time.time() - t0:.0f} s)"))
        return rc, ps


def cmd_prime(a):
    if a.auto and in_quiet_hours(a.quiet_hours, dt.datetime.now()):
        return 0
    with locked_state() as st:
        targets = a.seats or seat_names(st, flag="prime")
        unknown = [n for n in targets if n not in st["seats"]]
        kinds = {n: st["seats"].get(n, {}).get("provider", CODEX) for n in targets}
        disabled = {n for n, s in st["seats"].items() if s.get("disabled")}
    if unknown:
        sys.exit(T(f"没有这些席位：{', '.join(unknown)}（codex-pool status 可以看有哪些）",
                   f"No such seats: {', '.join(unknown)} (see codex-pool status)"))
    codex_all = [n for n in targets if kinds[n] == CODEX and logged_in(n) and n not in disabled]
    claude_all = [] if a.no_claude else [n for n in targets if kinds[n] == CLAUDE and n not in disabled]
    if not a.auto:
        return prime_round(a, codex_all, claude_all, auto=False)[0]

    # 定时任务：先处理已到期的；下次定时检查之前还会到期的，等到那一刻再处理
    start = time.time()
    with contextlib.suppress(OSError):
        (ROOT / "prime_last_run").write_text(time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
    rc = 0
    for _ in range(30):  # 保险：一次最多处理 30 轮
        r, ps = prime_round(a, codex_all, claude_all, auto=True)
        rc |= r
        # 包括刚才那一轮进行期间到期的（next_check 已经过了的会立刻再来一轮）
        pending = [ps[n]["next_check"] for n in codex_all + claude_all
                   if n in ps and ps[n].get("next_check", 0) <= start + LOOKAHEAD]
        if not pending or a.dry_run:
            break
        sleep_until(min(pending) + 1)
        if in_quiet_hours(a.quiet_hours, dt.datetime.now()):
            break
    return rc


# ---------------- 跑一次 codex exec ----------------

def render_item(item):
    t = item.get("type")
    if t == "command_execution":
        print(f"  $ {item.get('command', '')}  (exit {item.get('exit_code')})", file=sys.stderr, flush=True)
    elif t == "file_change":
        paths = ", ".join(c.get("path", "?") for c in item.get("changes", []))
        print(f"  ✎ {paths}", file=sys.stderr, flush=True)


def run_codex(cmd, env, raw, verbose, final_only=False, sink=None):
    """final_only：中间的 agent 消息打到 stderr，只把最后一条留给调用方打到 stdout（和 codex exec 的习惯一致）。
    sink：每一行输出都原样交给它（接力给 delegate 时，记进 delegate 的日志）。"""
    p = subprocess.Popen(
        cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, bufsize=1,
    )
    err_tail = deque(maxlen=50)

    def drain_stderr():
        for line in p.stderr:
            err_tail.append(line.rstrip("\n"))
            if verbose:
                sys.stderr.write(line)

    th = threading.Thread(target=drain_stderr, daemon=True)
    th.start()

    res = {"thread_id": None, "failed": None, "last_error": None, "last_message": None}
    try:
        for line in p.stdout:
            if sink:
                sink(line)
            if raw:
                sys.stdout.write(line)
                sys.stdout.flush()
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = ev.get("type")
            if t == "thread.started":
                res["thread_id"] = ev.get("thread_id")
            elif t == "turn.failed":
                res["failed"] = (ev.get("error") or {}).get("message") or "turn.failed"
            elif t == "error":
                m = ev.get("message") or ""
                if not m.startswith("Reconnecting"):
                    res["last_error"] = m
            elif t == "item.completed" and not raw:
                item = ev.get("item") or {}
                if item.get("type") == "agent_message" and item.get("text"):
                    if final_only:
                        if res["last_message"]:
                            print(res["last_message"], file=sys.stderr, flush=True)
                    else:
                        print(item["text"], flush=True)
                    res["last_message"] = item["text"]
                else:
                    render_item(item)
        rc = p.wait()
    except KeyboardInterrupt:
        p.terminate()
        p.wait()
        raise
    th.join(timeout=2)
    res["rc"] = rc
    res["stderr"] = "\n".join(err_tail)
    return res


def strip_flag(args, flag):
    return [a for a in args if a != flag]


def has_option(opts, *names):
    return any(o.partition("=")[0] in names for o in opts)


def opt_value(opts, *names):
    for i, o in enumerate(opts):
        if o in names and i + 1 < len(opts):
            return opts[i + 1]
        for n in names:
            if n.startswith("--") and o.startswith(n + "="):
                return o.split("=", 1)[1]
    return None


def opt_all(opts, *names):
    """要一个值的选项写了几次，就把几个值都拿出来（--add-dir a --add-dir b）。"""
    out = []
    for i, o in enumerate(opts):
        if o in names and i + 1 < len(opts):
            out.append(opts[i + 1])
        out += [o.split("=", 1)[1] for n in names if n.startswith("--") and o.startswith(n + "=")]
    return out


def multi_values(opts, *names):
    """可变长选项（-i a b、--add-dir a b、--allowedTools x y）的全部取值，写了几次都算上；也认 --名字=值。"""
    out, i = [], 0
    while i < len(opts):
        o = opts[i]
        i += 1
        if o in names:
            while i < len(opts) and not opts[i].startswith("-"):
                out.append(opts[i])
                i += 1
        else:
            out += [o.split("=", 1)[1] for n in names if n.startswith("--") and o.startswith(n + "=")]
    return out


def codex_config(opts, key):
    """-c / --config 里某个键的值（去掉引号）；没写返回 None，写了几次取最后一次。"""
    val = None
    for i, o in enumerate(opts):
        kv = opts[i + 1] if o in ("-c", "--config") and i + 1 < len(opts) else \
            o.split("=", 1)[1] if o.startswith("--config=") else ""
        k, eq, v = kv.partition("=")
        if eq and k.strip() == key:
            val = v.strip().strip("'\"")
    return val


def sub_thread_id(sub, opts):
    """resume / fork 指向的会话 id（--last 换成全池最新的那个）。"""
    args = list(sub[1:])
    if "--last" in args:
        cwd = None if "--all" in args else (opt_value(opts, "-C", "--cd") or os.getcwd())
        return newest_thread(cwd)
    return next((x for x in args if re.fullmatch(r"[0-9a-fA-F-]{32,36}", x)), None)


def owner_seat(thread_id):
    """会话文件最新版在哪个席位。"""
    best = None
    for n in all_seat_names():
        f = find_rollout(seat_home(n), thread_id)
        if f and (best is None or f.stat().st_mtime > best[1]):
            best = (n, f.stat().st_mtime)
    return best[0] if best else None


def prepare_sub(sub, home, opts):
    """resume / fork 要的会话文件可能在别的席位里：先搬过来；--last 换成全池最新的那个会话。"""
    if sub[0] not in ("resume", "fork"):
        return list(sub)
    args = list(sub[1:])
    if "--last" in args:
        cwd = None if "--all" in args else (opt_value(opts, "-C", "--cd") or os.getcwd())
        tid = newest_thread(cwd)
        if tid:
            args = [tid] + [x for x in args if x != "--last"]
    tid = next((x for x in args if re.fullmatch(r"[0-9a-fA-F-]{32,36}", x)), None)
    if tid:
        ensure_rollout(tid, home)
    return [sub[0], *args]


def run_pool(opts, prompt=None, sub=None, raw=False, final_only=False, wait=False, verbose=False,
             limit_cooldown=3600, rate_cooldown=120, max_attempts=0, resume_prompt=DEFAULT_RESUME_PROMPT,
             waits=None, handoff=True, seat_hint=None, emit=True, info=None, sink=None, exclude=()):
    """调度核心。opts：codex exec 的选项；prompt：新任务；sub：子命令（resume/fork/review 及其参数），二选一。
    模型满了（busy）：不冷却、不换席位，同一席位隔 waits 秒再试（有会话就 resume 同一个会话）；还满，handoff 时
    交给别家（hand_off）。接手别家的任务时：seat_hint 先用这个席位；emit=False 不打印最后的回复，席位、会话、
    回复和是不是一直满记进 info；sink 收到每一行输出，每次开跑前还有一行 {"type": "codex_pool", "seat": ...}。"""
    codex = codex_bin()
    can_resume = not (sub and sub[0] == "review")  # review 是一次性的，换席位直接重跑
    thread_id = None      # 中断时要接着跑的会话
    thread_home = None    # 最新版会话文件所在的席位目录
    restarted = False
    attempts = 0
    preferred = seat_hint
    sub_opts = split_exec_tail(sub[1:], REVIEW_VALUE_OPTS if not can_resume else ())[0] if sub else []
    retry_opts = split_exec_tail(sub[1:], skip=("--last", "--all"))[0] if sub and can_resume else []
    all_opts = [*opts, *sub_opts]
    persist = "--ephemeral" not in all_opts
    if sub and sub[0] in ("resume", "fork"):
        tid = sub_thread_id(sub, opts)
        preferred = preferred or (owner_seat(tid) if tid else None)
    waits = busy_waits() if waits is None else waits
    busy, busy_since, stick, why = 0, None, None, "limit"  # why：上一次为什么被打断（决定 resume 时怎么说）
    last_message = None  # 到目前为止最后一条助手消息（交接说明里用）
    model = opt_value([*sub_opts, *opts], "-m", "--model") or codex_config(all_opts, "model")
    who = T(f"{model} " if model else "模型", model or "the model")  # 日志里"谁满了"
    refresh_limits_if_stale()

    while True:
        with locked_state() as st:
            if not seat_names(st, CODEX, "pool"):
                sys.exit(T("池子里还没有 Codex 席位：先 codex-pool add <名字>（或 init），再 login",
                           "No Codex seats in the pool yet: codex-pool add <name> (or init), then login"))
            limit = max_attempts or 3 * len(seat_names(st, CODEX, "pool"))
            now = time.time()
            if stick and usable(st, stick) and st["seats"].get(stick, {}).get("cooldown_until", 0) <= now:
                seat = stick  # 模型满了：同一个席位再试
            else:
                seat = pick_seat(st, now, preferred, exclude=exclude)
            stick = None
            ready = earliest_ready(st, exclude=exclude)
            if seat:
                st["seats"].setdefault(seat, {})["last_used"] = now
                st["last_seat"] = seat

        if seat is None:
            if ready is None:
                log(T("没有能用的席位（都没登录或登录失效被禁用），先 codex-pool status 看看再 login",
                      "No usable seat (none logged in, or all disabled after login failures); "
                      "check codex-pool status, then log in"))
                return 1
            if not wait:
                log(T(f"所有席位都在冷却，最早 {fmt_ts(ready)} 恢复（codex-pool limits 可看详情）",
                      f"All seats are cooling down; the first is back at {fmt_ts(ready)} (details: codex-pool limits)"))
                return EXIT_ALL_COOLING
            wait_s = max(5, ready - time.time())
            log(T(f"所有席位都在冷却，睡到 {fmt_ts(ready)}（{int(wait_s // 60)} 分钟）",
                  f"All seats are cooling down; sleeping until {fmt_ts(ready)} ({int(wait_s // 60)} min)"))
            time.sleep(wait_s)
            continue

        attempts += 1
        if attempts > limit:
            log(T(f"已经换了 {attempts - 1} 次席位还没跑完，停下",
                  f"Switched seats {attempts - 1} times and still not done; stopping"))
            return 1

        home = seat_home(seat)
        resuming = thread_id is not None and can_resume
        if resuming and thread_home and Path(thread_home) != home:
            if not copy_rollout(thread_home, home, thread_id):
                log(T("找不到上一个席位的会话文件（是不是加了 --ephemeral？），改为从头重跑",
                      "Can't find the previous seat's session file (was --ephemeral used?); starting over"))
                resuming = False
                thread_id = None

        after_busy = resuming and why == "busy"  # 这次 resume 是因为模型满了：再出错也不从头重跑
        if resuming:
            rp = BUSY_RESUME_PROMPT if after_busy and resume_prompt == DEFAULT_RESUME_PROMPT else resume_prompt
            tail = ["resume", thread_id, *retry_opts, "--", rp]
            log(T(f"→ {seat}：resume 会话 {thread_id[:8]}…", f"→ {seat}: resuming session {thread_id[:8]}…"))
        elif sub:
            tail = prepare_sub(sub, home, opts)
            log(T(f"→ {seat}：codex exec {sub[0]}", f"→ {seat}: codex exec {sub[0]}"))
        else:
            tail = ["--", prompt] if prompt.startswith("-") else [prompt]
            log(T(f"→ {seat}：开始任务", f"→ {seat}: starting task"))

        if sink:
            sink(json.dumps({"type": "codex_pool", "seat": seat, "resume": thread_id if resuming else None}) + "\n")
        cmd = [codex, "exec", *([] if "--json" in sub_opts else ["--json"]), *opts, *tail]
        if info is not None:
            info.setdefault("seats", set()).add(seat)
        res = run_codex(cmd, seat_env(seat), raw, verbose, final_only, sink)
        if res["thread_id"]:
            thread_id, thread_home = res["thread_id"], home
        last_message = res["last_message"] or last_message

        if res["rc"] == 0 and not res["failed"]:
            with locked_state() as st:
                s = st["seats"].setdefault(seat, {})
                s["last_ok"] = time.time()
                s.pop("last_error", None)
            if info is not None:
                info.update(seat=seat, session=thread_id, text=res["last_message"])
            if final_only and emit and res["last_message"]:
                print(res["last_message"], flush=True)
            log(T(f"✓ 完成（席位 {seat}，会话 {thread_id}）", f"✓ done (seat {seat}, session {thread_id})"))
            return 0

        msg = res["failed"] or res["last_error"] or res["stderr"] or f"exit {res['rc']}"
        kind = classify(msg)
        why = "busy" if kind == "busy" else "limit"

        if kind == "busy":  # 服务商那边忙：不冷却、不换席位，绝不当成"resume 失败"去从头重跑
            busy_since = busy_since or time.time()
            if busy < len(waits):
                w, busy = waits[busy], busy + 1
                log(T(f"✗ {who}满了（{seat}），同一席位 {w:g} 秒后重试（{busy}/{len(waits)}）",
                      f"✗ {who} is at capacity ({seat}); retrying on the same seat in {w:g} s ({busy}/{len(waits)})"))
                time.sleep(w)
                stick, attempts = seat, attempts - 1
                if not persist:
                    thread_id = None  # 会话没存下来，没法 resume：原样重跑
                continue
            if info is not None:
                info.update(seat=seat, session=thread_id, text=last_message, busy=True)
            out = codex_handoff(all_opts, prompt, sub, raw, last_message, thread_id, sink,
                                fmt_dur(time.time() - busy_since), waits) if handoff else None
            if out is None:
                if final_only and emit and res["last_message"]:
                    print(res["last_message"], flush=True)
                log(T(f"✗ {who}一直满（同一席位重试了 {busy} 次），停下",
                      f"✗ {who} is still at capacity after {busy} retries on the same seat; stopping"))
                return res["rc"] or 1
            text, ok = out.get("text"), out["rc"] == 0
            # 接手方成功了就交它的回复（没有回复就什么都不打）；没做成：和不接力时一样交出原来那句
            shown = text if ok else (res["last_message"] if final_only else None)
            if emit and shown:
                print(shown, flush=True)
            out_file = opt_value([*sub_opts, *opts], "-o", "--output-last-message")
            if ok and text and out_file:  # 和 codex 一样，把最后的回复写进 -o 的文件
                try:
                    Path(out_file).expanduser().write_text(text)
                except OSError as e:
                    log(T(f"写不了 {out_file}：{e.strerror}", f"Can't write {out_file}: {e.strerror}"))
            if out["busy"]:
                log(T(f"✗ Codex 和 {PROVIDERS[out['kind']]['label']} 都满了，停下",
                      f"✗ Codex and {PROVIDERS[out['kind']]['label']} are both at capacity; stopping"))
            return out["rc"]

        if kind in ("limit", "rate"):
            reset = parse_reset(msg)
            if not reset and kind == "limit":
                # 报错里没写恢复时间（比如 "out of credits"），去问后端这个席位哪个窗口满了、几点重置
                res_l = read_rate_limits(seat)
                remember_limits({seat: res_l})
                _, reset = limits_verdict(res_l)
            default = limit_cooldown if kind == "limit" else rate_cooldown
            until = max(reset + RESET_MARGIN, time.time() + MIN_COOLDOWN) if reset else time.time() + default
            with locked_state() as st:
                s = st["seats"].setdefault(seat, {})
                s["cooldown_until"] = until
                s["last_error"] = msg[:300]
            what = T("用量上限", "usage limit") if kind == "limit" else T("429 限流", "429 rate limit")
            guess = "" if reset else T("（没解析到恢复时间，用默认值）", " (no reset time in the error, using the default)")
            log(T(f"✗ {seat} 撞到{what}，冷却到 {fmt_ts(until)}{guess}，换下一个席位",
                  f"✗ {seat} hit the {what}; cooling down until {fmt_ts(until)}{guess}, switching seats"))
            continue

        if kind == "auth":
            with locked_state() as st:
                s = st["seats"].setdefault(seat, {})
                s["disabled"] = True
                s["last_error"] = msg[:300]
            log(T(f"✗ {seat} 登录失效，已禁用。修复：codex-pool login {seat}",
                  f"✗ {seat} login expired, seat disabled. Fix: codex-pool login {seat}"))
            continue

        if after_busy:  # 比如 --worktree 的会话 codex 不让 resume：从头重跑会把做过的再做一遍，不如停下
            log(T(f"模型满了之后接着跑没成功，不从头重跑（那样会把做过的再做一遍）；会话 {thread_id} 还在",
                  f"Resuming after the model was at capacity failed; not starting over, which would redo the work "
                  f"(session {thread_id} is kept)"))
        elif resuming and not restarted:
            restarted = True
            thread_id = None
            log(T(f"resume 失败（{msg[:160]}），在 {seat} 上从头重跑一次",
                  f"resume failed ({msg[:160]}); starting over once on {seat}"))
            attempts -= 1
            continue

        if info is not None:
            info.update(seat=seat, session=thread_id, text=res["last_message"])
        if final_only and emit and res["last_message"]:
            print(res["last_message"], flush=True)
        log(T(f"✗ 任务失败（不是限流，不换席位）：{msg[:500]}",
              f"✗ task failed (not a rate limit, not switching seats): {msg[:500]}"))
        return res["rc"] or 1


def cmd_run(a):
    if a.prompt_file:
        prompt = Path(a.prompt_file).read_text()
    elif a.prompt == "-":
        prompt = sys.stdin.read()
    else:
        prompt = a.prompt
    if not prompt:
        sys.exit(T("需要任务内容：run \"...\" 或 run - < task.txt 或 --prompt-file",
                   "Need a task: run \"...\", run - < task.txt, or --prompt-file"))
    if a.claude:  # -- 后面的参数交给 claude -p
        args = ["-p", *a.codex_args] + (["--output-format", "stream-json"] if a.raw else []) + ["--", prompt]
        return run_pool_claude(args, wait=a.wait, limit_cooldown=a.limit_cooldown, rate_cooldown=a.rate_cooldown,
                               max_attempts=a.max_attempts, resume_prompt=a.resume_prompt)
    return run_pool(strip_flag(a.codex_args, "--json"), prompt=prompt, raw=a.raw or "--json" in a.codex_args, wait=a.wait,
                    verbose=a.verbose, limit_cooldown=a.limit_cooldown, rate_cooldown=a.rate_cooldown,
                    max_attempts=a.max_attempts, resume_prompt=a.resume_prompt)


# ---------------- 冒充 `codex` 命令（~/.local/bin/codex 包装会调到这里） ----------------

EXEC_VALUE_OPTS = {
    "-c", "--config", "--enable", "--disable", "--remote", "--remote-auth-token-env", "-m", "--model",
    "--local-provider", "-p", "--profile", "-s", "--sandbox", "-C", "--cd", "--add-dir", "--thread-source",
    "--cyber-access-program", "--output-schema", "--color", "-o", "--output-last-message",
}
EXEC_MULTI_OPTS = {"-i", "--image"}
EXEC_SUBCOMMANDS = {"resume", "fork", "review"}


def split_exec_args(rest):
    """把 `codex exec` 后面的参数拆成 (选项, 任务, 子命令及其参数)。"""
    opts, prompt, sub = [], None, None
    i = 0
    while i < len(rest):
        x = rest[i]
        if x == "--":
            if prompt is None and i + 1 < len(rest):
                prompt = rest[i + 1]
            break
        if x.startswith("--") and "=" in x:
            opts.append(x)
        elif x in EXEC_VALUE_OPTS:
            opts.extend(rest[i:i + 2])
            i += 2
            continue
        elif x in EXEC_MULTI_OPTS:  # 和 codex 一样贪婪地吃掉后面的文件名
            opts.append(x)
            i += 1
            while i < len(rest) and not rest[i].startswith("-"):
                opts.append(rest[i])
                i += 1
            continue
        elif x.startswith("-") and x != "-":
            opts.append(x)
        elif prompt is None and x in EXEC_SUBCOMMANDS:
            sub = rest[i:]
            break
        elif prompt is None:
            prompt = x
        else:
            opts.append(x)
        i += 1
    return opts, prompt, sub


def read_piped_stdin():
    """stdin 是管道且已有数据（或已结束）才读；没人写的管道不等，免得卡住。"""
    if sys.stdin is None or sys.stdin.isatty():
        return None
    try:
        ready, _, _ = select.select([sys.stdin], [], [], 0.3)
    except (OSError, ValueError):
        return None
    return sys.stdin.read() if ready else None


def shim_main(args):
    real = codex_bin()

    def passthrough():
        os.execv(real, [real, *args])

    if os.environ.get("CODEX_POOL_BYPASS") or not args or not STATE_FILE.exists():
        passthrough()
    if args[0] == "review":  # 顶层 codex review 的参数是 codex exec review 的子集
        rest = args
    elif args[0] in ("exec", "e"):
        rest = args[1:]
    else:
        passthrough()  # 交互式 TUI、login、mcp 等原样交给真 codex（用你平时的 ~/.codex）
    if not rest or rest[0] == "help" or any(x in ("-h", "--help", "-V", "--version") for x in rest):
        passthrough()
    if not pool_has(CODEX):  # 只用了别的功能（比如只预热），没有 Codex 席位进池子：codex 照常用
        passthrough()

    opts, prompt, sub = split_exec_args(rest)
    sub_opts = split_exec_tail(sub[1:], REVIEW_VALUE_OPTS if sub[0] == "review" else ())[0] if sub else []
    raw = "--json" in opts or "--json" in sub_opts
    opts = strip_flag(opts, "--json")
    if sub:
        if "-" in sub[1:]:
            data = sys.stdin.read() if not sys.stdin.isatty() else ""
            sub = [data if x == "-" else x for x in sub]
    else:
        if prompt in (None, "-"):
            prompt = sys.stdin.read() if not sys.stdin.isatty() else None
        else:
            piped = read_piped_stdin()
            if piped and piped.strip():
                prompt = f"{prompt}\n\n<stdin>\n{piped.rstrip()}\n</stdin>"
        if not prompt or not prompt.strip():
            print(T("codex exec：没有任务内容（参数或 stdin 都是空的）",
                    "codex exec: no task given (the arguments and stdin are both empty)"), file=sys.stderr)
            return 2
    return run_pool(opts, prompt=prompt, sub=sub, raw=raw, final_only=not raw)


# ---------------- Claude：claude -p 走池子（撞线换号接着跑）；交互式在额度最多的号上启动 ----------------

# claude 的选项（来自 claude --help）：要值的、可变长的（吃到下一个 - 开头的为止）、值可有可无的
CLAUDE_VALUE_OPTS = {
    "--agent", "--agents", "--append-system-prompt", "--append-system-prompt-file", "--autocompact", "--debug-file",
    "--effort", "--environment", "--fallback-model", "--input-format", "--json-schema", "--max-budget-usd",
    "--max-turns", "--model", "-n", "--name", "--output-format", "--permission-mode", "--permission-prompts",
    "--permission-prompt-tool", "--plugin-dir", "--plugin-url", "--remote-control-session-name-prefix",
    "--session-id", "--setting-sources", "--settings", "--system-prompt", "--system-prompt-file",
    "--system-prompt-snapshot",
}
CLAUDE_MULTI_OPTS = {"--add-dir", "--allowedTools", "--allowed-tools", "--betas", "--disallowedTools",
                     "--disallowed-tools", "--file", "--mcp-config", "--tools"}
CLAUDE_OPTIONAL_OPTS = {"--cloud", "-d", "--debug", "--from-pr", "--prompt-suggestions", "--remote-control",
                        "-r", "--resume", "--teleport", "-w", "--worktree"}
CLAUDE_SUBCOMMANDS = {"agents", "attach", "auth", "auto-mode", "config", "doctor", "gateway", "import", "install",
                      "kill", "logs", "mcp", "migrate-installer", "plugin", "plugins", "purge", "respawn", "rm",
                      "setup-token", "stop", "ultrareview", "update", "upgrade"}
PRINT_FLAGS = ("-p", "--print")
HELP_FLAGS = ("-h", "--help", "-v", "--version")


def split_claude_args(args):
    """把 claude 的参数拆成 (选项, 提示词 or None)，规则和 claude 自己解析时一样。"""
    opts, prompt = [], None
    i = 0
    while i < len(args):
        x = args[i]
        if x == "--":
            if prompt is None and i + 1 < len(args):
                prompt = args[i + 1]
                opts.extend(args[i + 2:])
            break
        if x.startswith("--") and "=" in x:
            opts.append(x)
        elif x in CLAUDE_VALUE_OPTS:
            opts.extend(args[i:i + 2])
            i += 2
            continue
        elif x in CLAUDE_MULTI_OPTS or x in CLAUDE_OPTIONAL_OPTS:
            opts.append(x)
            i += 1
            while i < len(args) and not args[i].startswith("-"):
                opts.append(args[i])
                i += 1
                if x in CLAUDE_OPTIONAL_OPTS:
                    break
            continue
        elif x.startswith("-") and x != "-":
            opts.append(x)
        elif prompt is None:
            prompt = x
        else:
            opts.append(x)  # 多出来的参数原样交给 claude，让它自己报错
        i += 1
    return opts, prompt


def resume_target(opts):
    """claude 参数里要接着聊的会话：(会话 id or None, 是不是 -c/--continue)。"""
    for i, o in enumerate(opts):
        if o.startswith("--resume="):
            return o.split("=", 1)[1] or None, False
        if o in ("-r", "--resume"):
            nxt = opts[i + 1] if i + 1 < len(opts) else ""
            return (nxt if nxt and not nxt.startswith("-") else None), False
    return None, any(o in ("-c", "--continue") for o in opts)


def without_resume(opts):
    """去掉 -r/--resume [id]、-c、--session-id、--fork-session：换号接着跑时由我们指定 --resume。"""
    out, i = [], 0
    while i < len(opts):
        o = opts[i]
        if o in ("-r", "--resume"):
            i += 2 if i + 1 < len(opts) and not opts[i + 1].startswith("-") else 1
        elif o == "--session-id":
            i += 2
        elif o in ("-c", "--continue", "--fork-session") or o.startswith(("--resume=", "--session-id=")):
            i += 1
        else:
            out.append(o)
            i += 1
    return out


def without_opt(opts, name):
    out, i = [], 0
    while i < len(opts):
        if opts[i] == name:
            i += 2
        elif opts[i].startswith(name + "="):
            i += 1
        else:
            out.append(opts[i])
            i += 1
    return out


def claude_projects(name):
    return seat_home(name) / "projects"


def claude_session_file(name, sid):
    d = claude_projects(name)
    hits = sorted(d.glob(f"*/{sid}.jsonl"), key=lambda p: p.stat().st_mtime) if d.is_dir() else []
    return hits[-1] if hits else None


def copy_claude_session(src, dst, sid):
    """把会话记录从席位 src 复制到 dst 的同名项目目录里，dst 就能 --resume 它。"""
    f = claude_session_file(src, sid)
    if not f:
        return False
    to = claude_projects(dst) / f.parent.name
    to.mkdir(parents=True, exist_ok=True)
    shutil.copy2(f, to / f.name)
    extra = f.parent / sid  # 子代理等附属记录
    if extra.is_dir():
        shutil.copytree(extra, to / sid, dirs_exist_ok=True)
    return True


def claude_owner(names, sid):
    """会话记录最新的那份在哪个 Claude 席位。"""
    best = None
    for n in names:
        f = claude_session_file(n, sid)
        if f and (best is None or f.stat().st_mtime > best[1]):
            best = (n, f.stat().st_mtime)
    return best[0] if best else None


def ensure_claude_session(names, sid, dst):
    owner = claude_owner(names, sid)
    if owner and owner != dst:
        mine, theirs = claude_session_file(dst, sid), claude_session_file(owner, sid)
        if not mine or mine.stat().st_mtime < theirs.stat().st_mtime:
            copy_claude_session(owner, dst, sid)
    return owner is not None


def newest_claude_session(names, cwd):
    """全池里这个目录最近的 Claude 会话（对应 claude -c）：(会话 id, 席位) or (None, None)。"""
    slug = re.sub(r"[^A-Za-z0-9]", "-", cwd)  # Claude Code 的项目目录名就是这么来的
    best = None
    for n in names:
        base = claude_projects(n)
        # 超过 200 个字符的，Claude Code 会截断再加一段哈希
        dirs = [base / slug] if len(slug) <= 200 else (list(base.glob(slug[:200] + "-*")) if base.is_dir() else [])
        for f in (f for d in dirs if d.is_dir() for f in d.glob("*.jsonl")):
            if not f.name.startswith("agent-") and (best is None or f.stat().st_mtime > best[0]):
                best = (f.stat().st_mtime, f.stem, n)
    return (best[1], best[2]) if best else (None, None)


def scan_claude_transcripts(name, newest=3):
    """交互式会话撞线时，会话记录里写着准确的恢复时间（quotaLimits.resetsAt）。看这个席位最近几个会话，
    最后一条回复如果是还没到点的撞线提示，就把席位冷却到那一刻：codex-pool claude -c 会自动换到别的号接着聊。"""
    d = claude_projects(name)
    if not d.is_dir():
        return None
    now = time.time()
    files = []
    for f in d.glob("*/*.jsonl"):
        with contextlib.suppress(OSError):
            m = f.stat().st_mtime
            if now - m < 7 * 86400:
                files.append((m, f))
    hit = None
    for _, f in sorted(files, reverse=True)[:newest]:
        try:
            with open(f, "rb") as fh:
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - 262144))
                lines = fh.read().decode("utf-8", "ignore").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if '"assistant"' not in line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue  # 截断的第一行
            if e.get("type") != "assistant":
                continue
            q = e.get("quotaLimits") or (e.get("apiErrorParams") or {}).get("rate_limit_info") or {}
            r = _epoch(q.get("resetsAt"))
            if e.get("isApiErrorMessage") and q.get("status") == "rejected" and r and r > now:
                if not hit or r > hit[0]:
                    hit = (r, q.get("rateLimitType") or "")
            break  # 只看最后一条回复
    if hit:
        r, kind = hit
        with locked_state() as st:
            s = st["seats"].setdefault(name, {})
            if s.get("cooldown_until", 0) < r + RESET_MARGIN:
                s["cooldown_until"] = r + RESET_MARGIN
                s["last_error"] = T(f"会话记录里显示撞上限了（{kind}）", f"a session transcript shows a limit hit ({kind})")
                lim = dict(s.get("limits") or {}, at=int(now))
                lim.update({"w_left": 0, "w_reset": r} if kind.startswith("seven_day") else {"h_left": 0, "h_reset": r})
                s["limits"] = lim
    return hit[0] if hit else None


def classify_claude(msg, rejected=None):
    """claude 的报错归类：限额事件说被拒（rejected）就是撞线；否则 busy（529 Overloaded）最先认。"""
    if rejected:
        return "limit"
    if msg and CLAUDE_BUSY_RE.search(msg):
        return "busy"
    if msg and CLAUDE_LIMIT_RE.search(msg):
        return "limit"
    if msg and re.search(r"\b429\b|too many requests|rate_limit_error", msg, re.I):
        return "rate"
    if msg and (CLAUDE_AUTH_RE.search(msg) or AUTH_RE.search(msg)):
        return "auth"
    return "other"


def parse_claude_reset(msg, now=None):
    """Claude 撞线提示里的恢复时间：'…|1764792000'、'resets 2pm'、'resets 3:30pm'、'resets Oct 9, 3pm'。"""
    if not msg:
        return None
    now = now or time.time()
    m = re.search(r"\|(\d{10})\b", msg)
    if m:
        return int(m.group(1))
    m = re.search(r"resets?\s+(?:at\s+)?(?:([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(?:at\s+)?)?(\d{1,2})(?::(\d{2}))?\s*([ap])m?\b",
                  msg, re.I)
    if m:
        mon, day, hh, mm, ap = m.groups()
        hour = int(hh) % 12 + (12 if ap.lower() == "p" else 0)
        base = dt.datetime.fromtimestamp(now)
        if mon:
            try:
                t = dt.datetime.strptime(f"{mon[:3]} {day} {base.year}", "%b %d %Y").replace(hour=hour, minute=int(mm or 0))
            except ValueError:
                return None
            if t.timestamp() < now - 86400:
                t = t.replace(year=base.year + 1)
            return t.timestamp()
        t = base.replace(hour=hour, minute=int(mm or 0), second=0, microsecond=0)
        if t.timestamp() <= now:
            t += dt.timedelta(days=1)
        return t.timestamp()
    return parse_reset(msg, now)


def assistant_text(message):
    """Claude 一条助手消息里的文字（不算工具调用；API 报错不算）。没有返回 None。"""
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        text = content
    else:
        text = "\n".join(str(c.get("text") or "") for c in content or []
                         if isinstance(c, dict) and c.get("type") == "text")
    text = text.strip()
    return None if not text or text.startswith("API Error") else text


def tail_lines(path, size=262144):
    """文件最后 size 字节里的各行（第一行可能是半截）。读不了返回 []。"""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - size))
            return fh.read().decode("utf-8", "ignore").splitlines()
    except OSError:
        return []


def claude_last_text(names, sid):
    """Claude 会话记录里最后一条助手消息的文字（交接说明用），没有返回 None。"""
    owner = claude_owner(names, sid) if sid else None
    f = claude_session_file(owner, sid) if owner else None
    for line in reversed(tail_lines(f) if f else []):
        if '"assistant"' not in line:
            continue
        with contextlib.suppress(ValueError):
            e = json.loads(line)
            if isinstance(e, dict) and e.get("type") == "assistant" and not e.get("isApiErrorMessage"):
                text = assistant_text(e.get("message"))
                if text:
                    return text
    return None


def run_claude_once(cmd, env, stdin_data, forward, sink=None, cwd=None):
    """跑一次 claude -p（stream-json）。forward：事件原样转发到 stdout，但 result 先扣下（换号重跑时不发）。
    sink：每一行输出（包括 result）都原样交给它。cwd：在这个目录里跑（默认当前目录）。"""
    p = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1, cwd=cwd)
    if stdin_data is not None:
        def feed():
            with contextlib.suppress(OSError):
                p.stdin.write(stdin_data)
                p.stdin.close()
        threading.Thread(target=feed, daemon=True).start()
    err_tail = deque(maxlen=50)

    def drain_stderr():
        for line in p.stderr:
            err_tail.append(line.rstrip("\n"))

    th = threading.Thread(target=drain_stderr, daemon=True)
    th.start()
    res = {"session_id": None, "result": None, "result_line": None, "rejected": None, "windows": {}, "last_text": None}
    try:
        for line in p.stdout:
            if sink:
                sink(line)
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                ev = {}
            if not isinstance(ev, dict):
                ev = {}
            t = ev.get("type")
            if t == "system" and ev.get("subtype") == "init":
                res["session_id"] = ev.get("session_id") or res["session_id"]
            elif t == "assistant":
                res["last_text"] = assistant_text(ev.get("message")) or res["last_text"]
            elif t == "rate_limit_event":
                info = ev.get("rate_limit_info") or {}
                wins = dict(info.get("unifiedWindows") or {})
                if info.get("rateLimitType") and info["rateLimitType"] not in wins:
                    wins[info["rateLimitType"]] = info
                res["windows"].update(wins)
                if info.get("status") == "rejected":
                    res["rejected"] = info
            elif t == "result":
                res["result"], res["result_line"] = ev, line
                res["session_id"] = ev.get("session_id") or res["session_id"]
                continue
            if forward:
                sys.stdout.write(line)
                sys.stdout.flush()
        rc = p.wait()
    except KeyboardInterrupt:
        p.terminate()
        p.wait()
        raise
    th.join(timeout=2)
    res["rc"], res["stderr"] = rc, "\n".join(err_tail)
    return res


def emit_claude_result(fmt, res):
    """按调用方要的 --output-format 交出最终结果：text 只要正文，json / stream-json 要 result 那一行。"""
    if fmt in ("json", "stream-json"):
        if res.get("result_line"):
            sys.stdout.write(res["result_line"].rstrip("\n") + "\n")
    elif res.get("result") and res["result"].get("result") is not None:
        print(res["result"]["result"])
    sys.stdout.flush()


def handoff_result(base, ok, text, msg, session_id, started):
    """接手方跑完后交给 claude -p 调用方的 result。字段和 Claude 自己的 result 一样齐（json 的调用方会读 duration_ms、
    usage、permission_denials 这些），用 Claude 最后那次的 result 打底；成没成功看接手方的退出码：成功就是它的回复
    （没有回复就是空串），没成功就还是 Claude 自己的报错，和不接力时一样。"""
    usage = {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}
    r = {"type": "result", "subtype": "error_during_execution", "is_error": True, "result": msg,
         "duration_ms": int((time.time() - started) * 1000), "duration_api_ms": 0, "num_turns": 0, "stop_reason": None,
         "session_id": session_id, "total_cost_usd": 0, "usage": usage, "modelUsage": {}, "permission_denials": [],
         **(base or {})}
    if ok:
        r.update(subtype="success", is_error=False, result=text or "")
        for k in ("errors", "terminal_reason"):  # 那是 Claude 自己出错时的说明
            r.pop(k, None)
    else:
        r["is_error"] = True
    return r


def run_pool_claude(args, stdin_data=None, wait=False, limit_cooldown=3600, rate_cooldown=120, max_attempts=0,
                    resume_prompt=DEFAULT_RESUME_PROMPT, seat_hint=None, force_seat=None, exclude=(), sink=None,
                    emit=True, info=None, waits=None, handoff=True, cwd=None, task=None, codex_exclude=()):
    """claude -p 的调度核心。args：给 claude 的参数（带 -p 和提示词）。撞线 → 冷却这个号，
    会话记录复制到下一个号，用 --resume 接着跑。模型满了（busy）和 run_pool 一样：同一席位隔 waits 秒再试，
    还满，handoff 时交给别家（task：交接说明里写的原任务，默认就是提示词）。
    给 delegate 用的：force_seat 第一次就用这个席位（之后撞线照常换号）；exclude 里的席位不用；
    sink 收到 claude 输出的每一行，每次开跑前还有一行 {"type": "codex_pool", "seat": ...}；
    emit=False 不打印结果，最后的结果、席位、会话记进 info。cwd：claude 在这个目录里跑（接手 Codex 的 -C）。"""
    real = claude_bin()
    if not real:
        sys.exit(T("找不到 claude：装一下 Claude Code，或设 CLAUDE_BIN=/path/to/claude",
                   "claude not found: install Claude Code, or set CLAUDE_BIN=/path/to/claude"))
    opts, prompt = split_claude_args(args)
    fmt = opt_value(opts, "--output-format") or "text"
    opts = [o for o in without_opt(opts, "--output-format") if o != "--verbose"]
    if not any(o in PRINT_FLAGS for o in opts):
        opts.insert(0, "-p")
    persist = "--no-session-persistence" not in opts
    want_sid, cont = resume_target(opts)
    with locked_state() as st:
        names = seat_names(st, CLAUDE)
    for n in names:
        scan_claude_transcripts(n)
    preferred = seat_hint
    if want_sid:
        preferred = preferred or claude_owner(names, want_sid)
    elif cont:
        sid, owner = newest_claude_session(names, os.getcwd())
        if sid:  # -c 换成全池里这个目录最近的会话
            want_sid, preferred = sid, preferred or owner
            opts = [o for o in opts if o not in ("-c", "--continue")] + ["--resume", sid]
    session_id = session_seat = None
    attempts, restarted = 0, False
    forced = force_seat
    waits = busy_waits() if waits is None else waits
    busy, busy_since, stick, why = 0, None, None, "limit"  # why：上一次为什么被打断（决定 resume 时怎么说）
    last_text = None  # 到目前为止最后一条助手消息（交接说明里用）
    started = time.time()
    model = opt_value(opts, "--model")
    who = T(f"{model} " if model else "模型", model or "the model")  # 日志里"谁满了"

    while True:
        with locked_state() as st:
            pool = seat_names(st, CLAUDE, "pool")
            if not pool and not forced:
                sys.exit(T("池子里还没有 Claude 席位：先 codex-pool add <名字> --claude，再 login",
                           "No Claude seats in the pool yet: codex-pool add <name> --claude, then login"))
            limit = max_attempts or 3 * max(1, len(pool))
            now = time.time()
            if forced:
                cool_until = st["seats"].get(forced, {}).get("cooldown_until", 0)
                seat = forced if usable(st, forced) and cool_until <= now else None
            elif stick and usable(st, stick) and st["seats"].get(stick, {}).get("cooldown_until", 0) <= now:
                seat = stick  # 模型满了：同一个席位再试
            else:
                seat = pick_seat(st, now, preferred, kind=CLAUDE, exclude=exclude)
            stick = None
            ready = earliest_ready(st, CLAUDE, exclude)
            if seat:
                st["seats"].setdefault(seat, {})["last_used"] = now
                st[LAST_KEY[CLAUDE]] = seat

        if forced:
            if seat is None:
                if cool_until > now:
                    log(T(f"{forced} 在冷却，{fmt_ts(cool_until)} 恢复；不写 --seat 就让池子自己挑",
                          f"{forced} is cooling down until {fmt_ts(cool_until)}; leave out --seat to let the pool pick"))
                    return EXIT_ALL_COOLING
                log(T(f"{forced} 没登录或被禁用了：codex-pool login {forced}",
                      f"{forced} isn't logged in or is disabled: codex-pool login {forced}"))
                return 1
            forced = None  # 只管第一次：撞线后照常换号

        if seat is None:
            if exclude:  # delegate 的复查：除了做任务的那个席位，别的都用不了
                others = ", ".join(exclude)
                log(T(f"除了 {others}，没有能用的 Claude 席位" + (f"（最早 {fmt_ts(ready)} 恢复）" if ready else ""),
                      f"No Claude seat other than {others} is ready" +
                      (f" (the first is back at {fmt_ts(ready)})" if ready else "")))
                return EXIT_ALL_COOLING if ready else 1
            if ready is None:
                log(T("没有能用的 Claude 席位（都没登录或登录失效被禁用），先 codex-pool status 看看再 login",
                      "No usable Claude seat (none logged in, or all disabled); check codex-pool status, then log in"))
                return 1
            if not wait:
                log(T(f"所有 Claude 席位都在冷却，最早 {fmt_ts(ready)} 恢复（codex-pool limits 可看详情）",
                      f"All Claude seats are cooling down; the first is back at {fmt_ts(ready)} (details: codex-pool limits)"))
                return EXIT_ALL_COOLING
            wait_s = max(5, ready - time.time())
            log(T(f"所有 Claude 席位都在冷却，睡到 {fmt_ts(ready)}（{int(wait_s // 60)} 分钟）",
                  f"All Claude seats are cooling down; sleeping until {fmt_ts(ready)} ({int(wait_s // 60)} min)"))
            time.sleep(wait_s)
            continue

        attempts += 1
        if attempts > limit:
            log(T(f"已经换了 {attempts - 1} 次席位还没跑完，停下",
                  f"Switched seats {attempts - 1} times and still not done; stopping"))
            return 1

        resuming = session_id is not None and persist
        if resuming and session_seat != seat and not copy_claude_session(session_seat, seat, session_id):
            log(T("找不到上一个席位的会话记录，改为从头重跑", "Can't find the previous seat's session file; starting over"))
            resuming, session_id = False, None
        after_busy = resuming and why == "busy"  # 这次 resume 是因为模型满了：再出错也不从头重跑
        if resuming:
            rp = BUSY_RESUME_PROMPT if after_busy and resume_prompt == DEFAULT_RESUME_PROMPT else resume_prompt
            cmd = [real, *without_resume(opts), "--resume", session_id, "--output-format", "stream-json", "--verbose",
                   "--", rp]
            feed = None
            log(T(f"→ {seat}：resume 会话 {session_id[:8]}…", f"→ {seat}: resuming session {session_id[:8]}…"))
        else:
            if want_sid:
                ensure_claude_session(names, want_sid, seat)
            cmd = [real, *opts, "--output-format", "stream-json", "--verbose"]
            if prompt is not None:
                cmd += ["--", prompt]
            feed = stdin_data
            log(T(f"→ {seat}：开始任务", f"→ {seat}: starting task"))

        if sink:
            sink(json.dumps({"type": "codex_pool", "seat": seat, "resume": session_id if resuming else None}) + "\n")
        res = run_claude_once(cmd, seat_env(seat), feed, forward=(fmt == "stream-json"), sink=sink, cwd=cwd)
        if res["session_id"] and persist:
            session_id, session_seat = res["session_id"], seat
        last_text = res["last_text"] or last_text
        remember_claude_limits(seat, res["windows"])
        r = res["result"] or {}
        # 万一撞线了却按"成功"收尾：请求被拒（rejected）且结果只有一句撞线提示，照样当撞线处理
        blocked = res["rejected"] is not None and len(str(r.get("result") or "")) < 300 and \
            CLAUDE_LIMIT_RE.search(str(r.get("result") or ""))
        if res["rc"] == 0 and res["result"] and not r.get("is_error") and not blocked:
            with locked_state() as st:
                s = st["seats"].setdefault(seat, {})
                s["last_ok"] = time.time()
                s.pop("last_error", None)
            if info is not None:
                info.update(seat=seat, session_id=res["session_id"], result=r)
            if emit:
                emit_claude_result(fmt, res)
            log(T(f"✓ 完成（席位 {seat}，会话 {session_id}）", f"✓ done (seat {seat}, session {session_id})"))
            return 0

        errors = r.get("errors")
        error_text = "\n".join(str(e) for e in errors if e) if isinstance(errors, list) else ""
        msg = "\n".join(filter(None, (str(r.get("result") or "") or res["stderr"], error_text))) or f"exit {res['rc']}"
        kind = classify_claude(msg, res["rejected"])
        why = "busy" if kind == "busy" else "limit"
        if kind == "busy":  # 服务商那边忙：不冷却、不换席位，绝不当成"resume 失败"去从头重跑
            busy_since = busy_since or time.time()
            if busy < len(waits):
                w, busy = waits[busy], busy + 1
                log(T(f"✗ {who}满了（{seat}），同一席位 {w:g} 秒后重试（{busy}/{len(waits)}）",
                      f"✗ {who} is at capacity ({seat}); retrying on the same seat in {w:g} s ({busy}/{len(waits)})"))
                time.sleep(w)
                stick, attempts = seat, attempts - 1
                continue
            if info is not None:
                info.update(seat=seat, session_id=res["session_id"], result=res["result"], busy=True)
            out = None
            if handoff:
                if not last_text and (session_id or want_sid):  # 这次一句话都没说出来：看会话记录里上一轮说到哪
                    last_text = claude_last_text(names, session_id or want_sid)
                out = claude_handoff(opts, prompt, stdin_data, task, fmt, last_text, sink,
                                     fmt_dur(time.time() - busy_since), waits, codex_exclude)
            if out is None:
                if emit:
                    emit_claude_result(fmt, res)
                if not res["result"] and res["stderr"]:
                    print(res["stderr"], file=sys.stderr)
                log(T(f"✗ {who}一直满（同一席位重试了 {busy} 次），停下",
                      f"✗ {who} is still at capacity after {busy} retries on the same seat; stopping"))
                return res["rc"] or 1
            label = PROVIDERS[out["kind"]]["label"]
            r = handoff_result(res["result"], out["rc"] == 0, out.get("text"), msg, session_id, started)
            r["codex_pool_handoff"] = {"provider": out["kind"], "seat": out["seat"], "session": out["session"]}
            line = json.dumps(r, ensure_ascii=False) + "\n"
            if sink:
                sink(json.dumps({"type": "codex_pool_handoff", **r["codex_pool_handoff"], "rc": out["rc"]}) + "\n")
            if info is not None:
                info.update(session_id=session_id, result=r, handoff=out)
            if emit:
                emit_claude_result(fmt, {"result": r, "result_line": line})
            if out["busy"]:
                log(T(f"✗ Claude 和 {label} 都满了，停下", f"✗ Claude and {label} are both at capacity; stopping"))
            return out["rc"]
        if kind in ("limit", "rate"):
            reset = (_epoch((res["rejected"] or {}).get("resetsAt")) or parse_claude_reset(msg)) if kind == "limit" else None
            default = limit_cooldown if kind == "limit" else rate_cooldown
            until = max(reset + RESET_MARGIN, time.time() + MIN_COOLDOWN) if reset else time.time() + default
            with locked_state() as st:
                s = st["seats"].setdefault(seat, {})
                s["cooldown_until"] = until
                s["last_error"] = msg[:300]
            what = T("用量上限", "usage limit") if kind == "limit" else T("429 限流", "429 rate limit")
            guess = "" if reset else T("（没解析到恢复时间，用默认值）", " (no reset time in the error, using the default)")
            log(T(f"✗ {seat} 撞到{what}，冷却到 {fmt_ts(until)}{guess}，换下一个席位",
                  f"✗ {seat} hit the {what}; cooling down until {fmt_ts(until)}{guess}, switching seats"))
            continue
        if kind == "auth":
            with locked_state() as st:
                s = st["seats"].setdefault(seat, {})
                s["disabled"] = True
                s["last_error"] = msg[:300]
            log(T(f"✗ {seat} 登录失效，已禁用。修复：codex-pool login {seat}",
                  f"✗ {seat} login expired, seat disabled. Fix: codex-pool login {seat}"))
            continue
        if after_busy:  # 从头重跑会把做过的再做一遍，不如停下
            log(T(f"模型满了之后接着跑没成功，不从头重跑（那样会把做过的再做一遍）；会话 {session_id} 还在",
                  f"Resuming after the model was at capacity failed; not starting over, which would redo the work "
                  f"(session {session_id} is kept)"))
        elif resuming and not restarted:
            restarted, session_id = True, None
            log(T(f"resume 失败（{msg[:160]}），在 {seat} 上从头重跑一次",
                  f"resume failed ({msg[:160]}); starting over once on {seat}"))
            attempts -= 1
            continue
        if info is not None:
            info.update(seat=seat, session_id=res["session_id"], result=res["result"])
        if emit:
            emit_claude_result(fmt, res)  # 不是限流的错误：原样交给调用方
        if not res["result"] and res["stderr"]:
            print(res["stderr"], file=sys.stderr)
        log(T(f"✗ 任务失败（不是限流，不换席位）：{msg[:500]}",
              f"✗ task failed (not a rate limit, not switching seats): {msg[:500]}"))
        return res["rc"] or 1


def claude_print(args, seat_hint=None):
    """claude -p ...：提示词可能在参数里，也可能从 stdin 来。"""
    _, prompt = split_claude_args(args)
    if prompt is None:
        data = sys.stdin.read() if sys.stdin is not None and not sys.stdin.isatty() else ""
        if not data.strip():
            print(T("claude -p：没有提示词（参数或 stdin 都是空的）",
                    "claude -p: no prompt given (the arguments and stdin are both empty)"), file=sys.stderr)
            return 2
    else:
        data = read_piped_stdin()
    return run_pool_claude(args, stdin_data=data, seat_hint=seat_hint)


def claude_launch(args):
    """codex-pool claude [--seat 名字] [claude 参数]：在额度最多的 Claude 席位上启动 Claude Code。
    -c / -r 会把会话记录搬过来，所以撞线后退出、再 codex-pool claude -c，就在另一个号上接着聊。"""
    seat_hint = None
    if args[:1] == ["--seat"] and len(args) > 1:
        seat_hint, args = args[1], args[2:]
    help_asked = any(x in HELP_FLAGS for x in args)
    if any(x in PRINT_FLAGS for x in args) and not help_asked:
        return claude_print(args, seat_hint)
    real = claude_bin()
    if not real:
        sys.exit(T("找不到 claude：装一下 Claude Code，或设 CLAUDE_BIN=/path/to/claude",
                   "claude not found: install Claude Code, or set CLAUDE_BIN=/path/to/claude"))
    if help_asked or (args[:1] and args[0] in CLAUDE_SUBCOMMANDS):
        os.execve(real, [real, *args], interactive_env(os.environ.copy(), real))  # 子命令和帮助：交给你平时的 claude
    with locked_state() as st:
        names = seat_names(st, CLAUDE)
        if seat_hint and st["seats"].get(seat_hint, {}).get("provider", CODEX) != CLAUDE:
            sys.exit(T(f"没有叫 {seat_hint} 的 Claude 席位", f"No Claude seat named {seat_hint}"))
    if not names:
        sys.exit(T("还没有 Claude 席位：先 codex-pool add <名字> --claude（或 --home default 用你平时的登录）",
                   "No Claude seats yet: codex-pool add <name> --claude (or --home default for your usual login)"))
    for n in names:
        scan_claude_transcripts(n)
    opts, _ = split_claude_args(args)
    want_sid, cont = resume_target(opts)
    preferred, moved = None, ""
    if want_sid:
        preferred = claude_owner(names, want_sid)
    elif cont:
        sid, preferred = newest_claude_session(names, os.getcwd())
        if sid:
            want_sid = sid
            args = [x for x in args if x not in ("-c", "--continue")] + ["--resume", sid]
    with locked_state() as st:
        now = time.time()
        seat = seat_hint or pick_seat(st, now, preferred, kind=CLAUDE)
        ready = earliest_ready(st, CLAUDE)
        if seat:
            st["seats"].setdefault(seat, {})["last_used"] = now
            st[LAST_KEY[CLAUDE]] = seat
    if not seat:
        if ready:
            log(T(f"所有 Claude 席位都在冷却，最早 {fmt_ts(ready)} 恢复", f"All Claude seats are cooling down until {fmt_ts(ready)}"))
            return EXIT_ALL_COOLING
        log(T("没有能用的 Claude 席位（都没登录或被禁用），先 codex-pool status 看看",
              "No usable Claude seat (none logged in, or all disabled); check codex-pool status"))
        return 1
    if want_sid and ensure_claude_session(names, want_sid, seat) and preferred and preferred != seat:
        moved = T(f"（会话从 {preferred} 搬过来接着聊）", f" (conversation carried over from {preferred})")
    log(T(f"→ {seat}：启动 Claude Code", f"→ {seat}: starting Claude Code") + moved)
    os.execve(real, [real, *args], interactive_env(seat_env(seat), real))


def claude_shim_main(args):
    """~/.local/bin/claude 调到这里：claude -p 走池子，其余（交互式、子命令）原样交给真正的 claude。"""
    real = claude_bin()
    if not real:
        sys.exit(T("找不到 claude：装一下 Claude Code，或设 CLAUDE_BIN=/path/to/claude",
                   "claude not found: install Claude Code, or set CLAUDE_BIN=/path/to/claude"))

    def passthrough():
        os.execve(real, [real, *args], interactive_env(os.environ.copy(), real))

    if os.environ.get("CODEX_POOL_BYPASS") or not STATE_FILE.exists():
        passthrough()
    if not any(x in PRINT_FLAGS for x in args) or any(x in HELP_FLAGS for x in args) \
            or (args[:1] and args[0] in CLAUDE_SUBCOMMANDS):
        passthrough()
    if (opt_value(args, "--input-format") or "text") != "text":
        passthrough()  # 双向流式输入没法换号重放
    if not pool_has(CLAUDE):  # 只用了别的功能（比如只预热），没有 Claude 席位进池子：claude 照常用
        passthrough()
    return claude_print(args)


# ---------------- delegate：Claude 会话把大任务交给另一个 Claude 席位，只拿回一份短报告 ----------------
# 调用方（常常是桌面 App 里的 Claude）只会记住 CLAUDE.md 里几行规则，所以该有的约束这里全都默认带上。

DELEGATE_ENV = "CODEX_POOL_DELEGATE"  # 被委派的 claude 带着它（=1）；它再调 delegate 会被拒
DELEGATE_EFFORTS = ("low", "medium", "high", "xhigh", "max")  # claude --effort 的取值
DELEGATE_LOGS = ROOT / "delegate-logs"
DELEGATE_KEEP_LOGS = 50
DELEGATE_REPORT_LINES, DELEGATE_REVIEW_LINES = 25, 15
DELEGATE_MAX_LINES, DELEGATE_MAX_CHARS = 60, 6000  # 报告再长也只打印这么多（全文在日志里）：护住调用方的上下文
DELEGATE_MAX_DENIALS = 10  # 被拒的权限最多列这么多条（去重后）
# 委派出去的任务照样能跑 Bash（测试、构建），但这些一律拒绝；拒绝规则比允许规则优先
DELEGATE_DENY = ("Bash(git push:*)", "Bash(gh:*)", "Bash(sudo:*)", "Bash(rm -rf:*)", "Bash(rm -fr:*)",
                 "Bash(npm publish:*)", "Bash(yarn publish:*)", "Bash(pnpm publish:*)", "Bash(cargo publish:*)",
                 "Bash(twine upload:*)", "Bash(gem push:*)", "Bash(docker push:*)", "Bash(osascript:*)",
                 "Bash(mail:*)", "Bash(sendmail:*)")
DELEGATE_DENY_GIT = ("Bash(git commit:*)", "Bash(git tag:*)")  # --allow-git 只放开这两条


def delegate_system_prompt(lines, allow_git=False):
    """--append-system-prompt：告诉被委派的那一方它是谁、不能做什么、最后交一份什么样的报告。"""
    vcs = ("Don't push or publish anything and don't send messages; commit or tag only if the brief asks you to."
           if allow_git else
           "Don't commit, push, tag or publish anything, and don't send messages: the calling session does that.")
    return ("You are a delegate working for another Claude session. It handed you this task through codex-pool "
            "and will read only your final message.\n"
            "- Do the task yourself. Never delegate it, or any part of it, to another agent "
            "(no codex-pool delegate, claude -p or codex exec).\n"
            "- Verify your own work: run the tests if there are any (and the build or linters the project uses), "
            "and fix what fails.\n"
            f"- {vcs}\n"
            f"- End with a report of at most {lines} lines, in the language of the brief, under these headings:\n"
            "  Result: done / partial / failed\n"
            "  Changes: the files you changed or created\n"
            "  Checks: what you ran, with the results\n"
            "  Open issues: anything unverified or risky")


def git_root(cwd):
    """cwd 所在的 git 仓库根目录（往上找 .git），不是仓库返回 None。不起进程：没装开发者工具的 Mac 上一调 git 就弹窗。"""
    p = Path(cwd).resolve()
    for d in (p, *p.parents):
        if (d / ".git").exists():
            return d
    return None


# 给别家准备的 diff 在我们自己的进程里跑，不在谁的沙箱里：不调 git 配置的外部 diff / textconv 程序，也不要颜色
SAFE_DIFF = ("--no-ext-diff", "--no-textconv", "--no-color")


def run_git(cwd, *args, timeout=15):
    """在 cwd 里跑一条只读的 git 命令，返回 stdout；出错返回 None。"""
    try:
        p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout.decode("utf-8", errors="replace") if p.returncode == 0 else None


def delegate_context(cwd=None, head="[codex-pool delegate] Context", stat=False):
    """自动加在任务前面的一小段背景：当前目录；在 git 仓库里再加分支和 git status --short 的前 30 行
    （stat：再加 git diff --stat，交给别家接着做时用）。"""
    cwd = cwd or os.getcwd()
    lines = [head, f"cwd: {cwd}"]

    def git(*args):
        return run_git(cwd, *args)

    if git_root(cwd):
        status = git("status", "--short")
        if status is not None:
            branch = (git("branch", "--show-current") or "").strip() or \
                (git("rev-parse", "--short", "HEAD") or "").strip() or "?"
            changed = status.splitlines()
            lines += [f"git branch: {branch}", "git status --short:" + ("" if changed else " clean"), *changed[:30]]
            if len(changed) > 30:
                lines.append(f"... ({len(changed) - 30} more)")
            diff = (git("diff", "--stat", *SAFE_DIFF, "HEAD") or git("diff", "--stat", *SAFE_DIFF) or "").splitlines() \
                if stat else []
            if diff:  # 最后一行是汇总（几个文件、多少行），截断时也留着
                lines += ["git diff --stat HEAD:", *(diff if len(diff) <= 30 else
                                                     [*diff[:29], f"... ({len(diff) - 30} more)", diff[-1]])]
    return "\n".join(lines)


def delegate_prompt(brief, cwd=None):
    return f"{delegate_context(cwd)}\n\nTask:\n{brief.strip()}\n"


def review_brief(brief, report, cwd=None):
    how = ("run `git diff` (and `git status` for new files)" if git_root(cwd or os.getcwd())
           else "look at the files named in its report")
    return (f"Another delegate, on another seat, just worked on the task below. Review the changes it made for this "
            f"task: {how}. Fix only clear bugs; don't refactor, restyle or redo the work. Report in at most "
            f"{DELEGATE_REVIEW_LINES} lines.\n\nThe task:\n{brief.strip()}\n\nIts report:\n{report.strip()}")


class DelegateLog:
    """一次 delegate 的完整 stream-json（每次开跑前有一行 codex_pool 标记），边跑边写进 delegate-logs/；
    顺便记下席位、会话、轮数、花费和被拒的权限。"""

    def __init__(self):
        DELEGATE_LOGS.mkdir(mode=0o700, parents=True, exist_ok=True)  # 日志里是完整的对话和命令输出：只给自己看
        self.stamp = time.strftime("%Y%m%d-%H%M%S")
        self.part = DELEGATE_LOGS / f"{self.stamp}-{os.getpid()}.part"
        self.f = open(os.open(self.part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w")
        self.seat = self.session = None
        self.runs, self.turns, self.cost, self.denials = 0, 0, 0.0, []

    def __call__(self, line):
        self.f.write(line if line.endswith("\n") else line + "\n")
        self.f.flush()
        try:
            ev = json.loads(line)
        except ValueError:
            return
        if not isinstance(ev, dict):
            return
        t = ev.get("type")
        if t == "codex_pool":
            self.seat, self.runs = ev.get("seat"), self.runs + 1
        elif t == "system" and ev.get("subtype") == "init":
            sid = ev.get("session_id")
            if sid and sid != self.session:  # 一开始就打出来：万一被打断（调用方的工具超时），凭它 --resume
                log(T(f"会话 {sid}（中途断了可以接着做：codex-pool delegate --resume {sid} \"…\"）",
                      f"session {sid} (if this stops early: codex-pool delegate --resume {sid} \"…\")"))
            self.session = sid or self.session
        elif t == "result":
            self.session = ev.get("session_id") or self.session
            if isinstance(ev.get("num_turns"), int):
                self.turns += ev["num_turns"]
            if isinstance(ev.get("total_cost_usd"), (int, float)):
                self.cost += ev["total_cost_usd"]
            self.denials += [d for d in ev.get("permission_denials") or [] if isinstance(d, dict)]

    def close(self):
        """收尾：改名成 <时间>-<席位>.jsonl（重名就加 -2、-3…），只留最新的 DELEGATE_KEEP_LOGS 份。一次都没跑就不留。"""
        self.f.close()
        if not self.runs:
            self.part.unlink(missing_ok=True)
            return None
        path, k = DELEGATE_LOGS / f"{self.stamp}-{self.seat}.jsonl", 1
        while path.exists():
            k += 1
            path = DELEGATE_LOGS / f"{self.stamp}-{self.seat}-{k}.jsonl"
        os.replace(self.part, path)
        for old in sorted(DELEGATE_LOGS.glob("*.jsonl"))[:-DELEGATE_KEEP_LOGS]:
            old.unlink(missing_ok=True)
        for stale in DELEGATE_LOGS.glob("*.part"):  # 被打断的 delegate 留下的（正在跑的不到一天，不动）
            with contextlib.suppress(OSError):
                if stale.stat().st_mtime < time.time() - 86400:
                    stale.unlink()
        return path


def clip_report(text):
    lines = text.splitlines()
    head = "\n".join(lines[:DELEGATE_MAX_LINES])
    if len(lines) <= DELEGATE_MAX_LINES and len(head) <= DELEGATE_MAX_CHARS:
        return head
    return head[:DELEGATE_MAX_CHARS] + "\n" + T("…（报告太长，只打印了开头；全文在日志里）",
                                               "… (report too long, only the start is shown; the full text is in the log)")


def denial_text(d):
    """被拒的那次调用：工具名 + 输入的前 80 个字左右。"""
    inp = d.get("tool_input")
    if isinstance(inp, dict):
        inp = next((inp[k] for k in ("command", "file_path", "url", "pattern") if isinstance(inp.get(k), str)),
                   None) or json.dumps(inp, ensure_ascii=False)
    s = " ".join(str(inp if inp is not None else "").split())
    return f"{d.get('tool_name') or '?'}: {s if len(s) <= 80 else s[:79] + '…'}"


def delegate_once(args, prompt, force_seat=None, exclude=(), task=None, codex_exclude=()):
    """跑一个 delegate：完整输出进日志，stdout 只打印报告、一行汇总和被拒的权限。
    返回 (退出码, Claude 席位, 报告, 接力信息)。
    task：Claude 一直满、交给别家时，交接说明里写的原任务（任务说明本身，不带开头那段背景）。"""
    t0, dlog, info, stopped = time.time(), DelegateLog(), {}, False
    try:
        rc = run_pool_claude([*args, "--", prompt], sink=dlog, emit=False, info=info, force_seat=force_seat,
                             exclude=exclude, task=task, codex_exclude=codex_exclude)
    except KeyboardInterrupt:  # Ctrl-C，或者 SIGTERM / SIGHUP（见 cmd_delegate）；claude 已经跟着停了
        rc, stopped = 130, True
    finally:
        path = dlog.close()
    report = str((info.get("result") or {}).get("result") or "").strip()
    if report:
        print(clip_report(report))
    if stopped:
        print(T("delegate 被打断了，任务没做完", "The delegate was interrupted before it finished"))
    if path:
        sid, mins = dlog.session or "?", (time.time() - t0) / 60
        turns = str(dlog.turns) if dlog.turns else "?"
        hint = f'codex-pool delegate --resume {sid} "{T("补充要求", "follow-up")}"'
        print(T(f"[delegate] 席位 {dlog.seat} · {mins:.1f} 分钟 · {turns} 轮 · 折合 API 价 ${dlog.cost:.2f} · "
                f"日志 {path} · 会话 {sid} · 接着做：{hint}",
                f"[delegate] seat {dlog.seat} · {mins:.1f} min · {turns} turns · ${dlog.cost:.2f} API-equivalent · "
                f"log {path} · session {sid} · follow up: {hint}"))
        h = info.get("handoff")
        if h:  # Claude 一直满，任务交给了别家
            label = PROVIDERS[h["kind"]]["label"]
            print(T(f"[delegate] Claude 满了，交给了 {label} 席位 {h['seat']} 接着做（{label} 会话 {h['session']}）"
                    + ("；它也满了" if h["busy"] else ""),
                    f"[delegate] Claude was at capacity, so {label} seat {h['seat']} took the task over "
                    f"({label} session {h['session']})" + ("; it was at capacity too" if h["busy"] else "")))
        shown = list(dict.fromkeys(denial_text(d) for d in dlog.denials))  # 同一条被拒很多次只打印一次
        for s in shown[:DELEGATE_MAX_DENIALS]:
            print(T(f"被拒的权限：{s}", f"permission denied: {s}"))
        if len(shown) > DELEGATE_MAX_DENIALS:
            print(T(f"……还有 {len(shown) - DELEGATE_MAX_DENIALS} 条被拒的权限（见日志）",
                    f"… and {len(shown) - DELEGATE_MAX_DENIALS} more permission denials (see the log)"))
    sys.stdout.flush()
    return rc, info.get("seat") or dlog.seat, report, info.get("handoff")


def cmd_delegate(a):
    """delegate "任务"：在另一个 Claude 席位上把任务做完，只把短报告打印出来（完整过程在日志里）。"""
    if os.environ.get(DELEGATE_ENV):
        print(T("你已经是被委派的那一方（delegate）了：这个任务自己动手做", "You are already a delegate: do the task yourself"),
              file=sys.stderr)
        return 3
    if a.brief_file:
        try:
            brief = Path(a.brief_file).expanduser().read_text()
        except OSError as e:
            sys.exit(T(f"读不了 {a.brief_file}：{e.strerror}", f"Can't read {a.brief_file}: {e.strerror}"))
    elif a.brief == "-":
        brief = sys.stdin.read()
    else:
        brief = a.brief or " ".join(a.codex_args)
    if not brief.strip():
        sys.exit(T('需要任务说明：delegate "..."、delegate - < brief.txt 或 --brief-file 文件',
                   'Need a brief: delegate "...", delegate - < brief.txt, or --brief-file FILE'))
    model = a.model or os.environ.get("CODEX_POOL_DELEGATE_MODEL") or "opus"
    effort = a.effort or os.environ.get("CODEX_POOL_DELEGATE_EFFORT") or "max"
    if effort not in DELEGATE_EFFORTS:
        sys.exit(T(f"CODEX_POOL_DELEGATE_EFFORT={effort} 不对，可选：{'|'.join(DELEGATE_EFFORTS)}",
                   f"CODEX_POOL_DELEGATE_EFFORT={effort} isn't valid; use one of {'|'.join(DELEGATE_EFFORTS)}"))
    if a.seat:
        with locked_state() as st:
            if (st["seats"].get(a.seat) or {}).get("provider", CODEX) != CLAUDE:
                sys.exit(T(f"没有叫 {a.seat} 的 Claude 席位", f"No Claude seat named {a.seat}"))
    os.environ[DELEGATE_ENV] = "1"  # 被委派的 claude 继承它

    def stop(signum, frame):  # 调用方的工具超时会发 SIGTERM：照 Ctrl-C 处理，claude 跟着停，日志收好尾，不留没人管的进程
        raise KeyboardInterrupt
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    base = ["-p", "--model", model, "--effort", effort, "--permission-mode", "acceptEdits",
            "--allowedTools", "Bash", "--disallowedTools", *DELEGATE_DENY, *(() if a.allow_git else DELEGATE_DENY_GIT),
            "--strict-mcp-config"]  # 不加载 MCP：发消息的连接器（Slack、邮件…）一个都没有
    if a.add_dir:
        base += ["--add-dir", *a.add_dir]
    args = base + ["--append-system-prompt", delegate_system_prompt(DELEGATE_REPORT_LINES, a.allow_git)]
    if a.resume:
        args += ["--resume", a.resume]
    rc, seat, report, takeover = delegate_once(args, delegate_prompt(brief), force_seat=a.seat, task=brief)
    if a.review and rc != 0:
        print(T("任务没有成功，不复查", "The task didn't succeed, so there's no review"))
    elif a.review:
        print("\n" + T("── 复查（另一个席位）──", "── review (another seat) ──"))
        with locked_state() as st:
            other = pick_seat(st, time.time(), kind=CLAUDE, exclude=(seat,))
        if not other:
            print(T(f"除了 {seat} 没有别的 Claude 席位能用，跳过复查",
                    f"No Claude seat other than {seat} is ready, so the review is skipped"))
        else:
            rargs = base + ["--append-system-prompt", delegate_system_prompt(DELEGATE_REVIEW_LINES, a.allow_git)]
            rbrief = review_brief(brief, report)
            codex_exclude = takeover["seats"] if takeover and takeover["kind"] == CODEX else ()
            delegate_once(rargs, delegate_prompt(rbrief), exclude=(seat,), task=rbrief, codex_exclude=codex_exclude)
    return rc


# ---------------- 模型一直满：交给另一家公司接着做（接力） ----------------
# 每家的服务器不同：Codex 满了可以换 Claude，反过来也一样。跨公司接不上同一段会话，所以接手方只拿到一份精简的
# 交接说明；权限只会更严；每个任务每家最多交一次，接手方那边也满就短暂重试后失败，不来回。
# 以后接 Gemini、DeepSeek：在 PROVIDERS 里加一项（怎么认报错、怎么接手一个任务、用什么模型），
# 再给它自己的任务配一个像 run_pool 这样的调度循环，满了先问 handoff_order 能不能交，再调 hand_off。

HANDOFF_BUSY_TRIES = 2     # 接手方那边也满：只按前两个间隔再试（默认隔 30、60 秒），然后失败
HANDOFF_LAST_CHARS = 2000  # 交接说明里"最后一条助手消息"最多带这么多字（太长留结尾：说到哪了）
HANDOFF_PATH_CHARS = 8000  # 未跟踪文件清单的字数上限
HANDOFF_ENV = "CODEX_POOL_HANDOFF"          # 接手方（和它起的进程）带着它：在它那边再满，也不会再交出去
NO_FALLBACK_ENV = "CODEX_POOL_NO_FALLBACK"  # =1：只重试，从不交给别家
EFFORT_TO_CLAUDE = {"minimal": "low", "low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh",
                    "max": "max", "ultra": "max"}  # codex 的 model_reasoning_effort → claude --effort
READ_TOOLS, WEB_TOOLS, EDIT_TOOLS = ("Read", "Grep", "Glob"), ("WebSearch", "WebFetch"), ("Edit", "Write")
REVIEW_VALUE_OPTS = {"--base", "--commit", "--title"}


def split_exec_tail(args, more_value_opts=(), skip=()):
    """拆开子命令里的选项和位置参数，保留选项的值和原有顺序。"""
    opts, pos, i = [], [], 0
    while i < len(args):
        x = args[i]
        if x == "--":
            pos += args[i + 1:]
            break
        start = i
        i += 1
        if x in skip:
            continue
        if x in EXEC_VALUE_OPTS or x in more_value_opts:
            i += 1
        elif x in EXEC_MULTI_OPTS:
            while i < len(args) and not args[i].startswith("-"):
                i += 1
        elif x == "-" or not x.startswith("-"):
            pos.append(x)
            continue
        opts.extend(args[start:i])
    return opts, pos


def codex_sandbox(opts):
    """这个 codex 任务的沙箱：read-only / workspace-write / danger-full-access。只看命令行；没写就按 codex exec 的默认
    当只读（config.toml / profile 里写的不看：拿不准就当只读，接手方的权限只会更严）。"""
    if "--dangerously-bypass-approvals-and-sandbox" in opts or "--yolo" in opts:
        return "danger-full-access"
    mode = opt_value(opts, "-s", "--sandbox") or codex_config(opts, "sandbox_mode")
    if mode in ("read-only", "workspace-write", "danger-full-access"):
        return mode
    # --approve-for-me（别名 --not-so-yolo）就是 workspace-write 沙箱；--full-auto 是老版本的写法
    return "workspace-write" if any(o in opts for o in ("--approve-for-me", "--not-so-yolo", "--full-auto")) \
        else "read-only"


def codex_last_message(thread_id):
    """会话文件（rollout）里最后一条助手消息（交接说明用），没有返回 None。"""
    seat = owner_seat(thread_id)
    f = find_rollout(seat_home(seat), thread_id) if seat else None
    for line in reversed(tail_lines(f) if f else []):
        with contextlib.suppress(ValueError):
            e = json.loads(line)
            p = e.get("payload") if isinstance(e, dict) else None
            if not isinstance(p, dict):
                continue
            if e.get("type") == "event_msg" and p.get("type") == "agent_message" and str(p.get("message") or "").strip():
                return str(p["message"]).strip()
            if e.get("type") == "response_item" and p.get("type") == "message" and p.get("role") == "assistant":
                text = "".join(str(c.get("text") or "") for c in p.get("content") or []
                               if isinstance(c, dict) and c.get("type") == "output_text").strip()
                if text:
                    return text
    return None


def handoff_note(origin, task, last=None, extra=None, cwd=None, busy_for=None, followup=False, review=False):
    """交给别家时发过去的提示词：一份精简的交接说明（原任务、最后一条助手消息、当前目录和 git 状态）。
    绝不带整段对话记录。"""
    label = PROVIDERS[origin]["label"]
    howlong = T(f"（重试了约 {busy_for} 还是满）", f" (still busy after about {busy_for} of retries)") if busy_for else ""
    parts = [T(f"[codex-pool 接力] 这个任务原本由 {label} 在做，因为它的模型满了{howlong}被中断，现在交给你接着做。"
               f"你看不到那段会话的记录。",
               f"[codex-pool handoff] {label} was working on this task and was interrupted because its model is at "
               f"capacity{howlong}. You are taking it over; you can't see that session's transcript."),
             (T("任务（一段更早的会话里的后续要求）：", "The task (a follow-up in an earlier session):") if followup
              else T("原任务：", "The original task:")) + "\n" + task.strip()]
    if extra:
        parts.append(extra.strip())
    last = (last or "").strip()
    if last:
        if len(last) > HANDOFF_LAST_CHARS:
            last = "…" + last[-HANDOFF_LAST_CHARS:]
        parts.append(T("被中断的会话里最后一条助手消息：", "The last assistant message in the interrupted session:")
                     + "\n" + last)
    parts.append(delegate_context(cwd, head="[codex-pool handoff] Context", stat=True))
    parts.append(T("这是只读的审查：不要改任何文件。", "This is a read-only review: don't change any files.") if review else
                 T("先检查工作区现状，再从中断的地方接着做：已经做完的步骤不要重做，也不要为了了解情况把所有文件都重读一遍。",
                   "Check the current state of the workspace first, then continue from where it stopped. Don't redo "
                   "steps that are already done, and don't re-read every file just to get oriented."))
    if origin == CODEX:
        parts.append(T("你不能跑命令。请在报告里列出需要验证的项目（例如测试命令），留给调用方运行。",
                       "You can't run commands. List any checks, such as test commands, in your report for the caller to run."))
    return "\n\n".join(parts) + "\n"


def review_task(sub, cwd, tmp):
    """codex review 交给 Claude 时的审查任务。接手的 Claude 只读、不能跑命令，所以先把要审的改动写进 tmp/review.diff，
    让它用 Read 读：--uncommitted 分别给暂存区、工作区 diff 和新文件，--base X 是 git diff X...HEAD，--commit SHA 是
    git show SHA。只给了自定义说明、不在 git 仓库或 git 出错：审不了同样的范围，返回 None（只重试、不接力）。"""
    args, pos = split_exec_tail(sub[1:], REVIEW_VALUE_OPTS)
    base, commit, title = opt_value(args, "--base"), opt_value(args, "--commit"), opt_value(args, "--title")
    custom = pos[0] if pos else None
    new = []
    root = git_root(cwd)
    if not root:
        log(T("codex review 不在 git 仓库里：接手方看不到同样的改动，没有交给别家",
              "Not handed to another provider: this codex review isn't in a git repository, so the changes can't be "
              "passed on"))
        return None
    if "--uncommitted" in args:
        staged = run_git(root, "diff", *SAFE_DIFF, "--cached", timeout=120)
        unstaged = run_git(root, "diff", *SAFE_DIFF, timeout=120)
        diff = None
        if staged is not None and unstaged is not None:
            diff = T(f"暂存区（git diff --cached）\n{staged}\n工作区（git diff）\n{unstaged}",
                     f"Staged (git diff --cached)\n{staged}\nUnstaged (git diff)\n{unstaged}") if staged or unstaged else ""
        untracked = run_git(root, "ls-files", "--others", "--exclude-standard", "-z")
        if untracked is None:
            log(T("git 拿不到未跟踪文件清单，没有交给别家",
                  "Not handed to another provider: git couldn't list the untracked files"))
            return None
        new = untracked.split("\0")[:-1]
        what = T("还没提交的改动（暂存的、没暂存的和新文件，和 codex review --uncommitted 一样）",
                 "the changes that aren't committed yet (staged, unstaged and new files, as codex review --uncommitted "
                 "does)")
    elif base:
        diff = run_git(cwd, "diff", *SAFE_DIFF, f"{base}...HEAD", timeout=120)
        what = T(f"这个分支相对 {base} 的改动（git diff {base}...HEAD）",
                 f"the changes on this branch against {base} (git diff {base}...HEAD)")
    elif commit:
        diff = run_git(cwd, "show", *SAFE_DIFF, commit, timeout=120)
        what = T(f"提交 {commit} 带来的改动（git show {commit}）", f"the changes made by commit {commit} (git show {commit})")
    else:
        log(T("codex review 只给了自定义说明、没给范围（--uncommitted / --base / --commit）：接手方不能跑 git，"
              "审不了同样的范围，没有交给别家",
              "Not handed to another provider: this codex review has custom instructions but no range (--uncommitted "
              "/ --base / --commit), and the receiver can't run git to review the same thing"))
        return None
    if diff is None:
        log(T("git 拿不到要审的改动，没有交给别家", "Not handed to another provider: git couldn't produce the diff to review"))
        return None
    f = Path(tmp) / "review.diff"
    try:
        f.write_text(diff, encoding="utf-8")
    except OSError as e:
        log(T(f"写不了要审的 diff（{e.strerror}），没有交给别家",
              f"Not handed to another provider: couldn't write the diff to review ({e.strerror})"))
        return None
    n = len(diff.splitlines())
    lines = [T(f"审查{what}。列出你发现的问题，最严重的在前，每条写明文件和行号：bug、回归、安全漏洞，以及其它合并前"
               f"该修的问题。没有值得修的就直说。",
               f"Review {what}. List the problems you find, most serious first, each with its file and line: bugs, "
               f"regressions, security holes, and anything else that should be fixed before merging. If nothing needs "
               f"fixing, say so.")]
    if n:
        lines.append(T(f"改动在 {f}（{n} 行），用 Read 工具读，太长就分段读；你不能跑命令。",
                       f"The diff is in {f} ({n} lines). Read it with the Read tool, in chunks if it's long; you can't "
                       f"run commands."))
    elif not new:
        lines.append(T("这个范围里没有改动（diff 是空的）。", "There are no changes in this range (the diff is empty)."))
    if new:
        lines.append(T(f"未跟踪文件（相对于仓库根目录 {root}，引号路径用 JSON 表示）：",
                       f"Untracked files (relative to the repository root {root}, with quoted paths in JSON):"))
        left = HANDOFF_PATH_CHARS
        for i, path in enumerate(new):
            if "\n" in path or "\r" in path or path.startswith('"'):
                path = json.dumps(path, ensure_ascii=False)
            left -= len(path) + 1
            if left < 0:
                lines.append(T(f"…（还有 {len(new) - i} 个）", f"... ({len(new) - i} more)"))
                break
            lines.append(path)
    if title:
        lines.append(T(f"提交标题：{title}", f"Commit title: {title}"))
    if custom:
        lines.append(T("调用方的审查说明：", "The caller's review instructions:") + "\n" + custom)
    return "\n".join(lines)


def codex_handoff(opts, prompt, sub, raw, last, thread_id, sink, busy_for, waits):
    """Codex 一直满：把任务整理成中立的样子（job）交给别家（hand_off）。返回接手方的结果；没交出去返回 None。"""
    order = handoff_order(CODEX)  # 先看能不能交，再做准备（临时目录、diff）
    if not order:
        return None
    if raw or "--json" in opts:
        log(T("要的是 JSON 事件流（--json），别家的输出对不上，没有交给别家",
              "Not handed to another provider: the caller wants the JSON event stream (--json), which another "
              "provider can't produce"))
        return None
    if has_option(opts, "--output-schema"):
        log(T("回复要按 --output-schema 的格式，没有交给别家",
              "Not handed to another provider: the reply has to follow --output-schema"))
        return None
    if has_option(opts, "--worktree", "--remote"):  # 在 codex 管的 worktree / 远程 app server 上跑：接手方打不开那个工作区
        log(T("Codex 任务用了 --worktree / --remote，接手方打不开同一个工作区，没有交给别家",
              "Not handed to another provider: the Codex task used --worktree / --remote, and the receiver can't "
              "open the same workspace"))
        return None
    cwd = os.path.abspath(os.path.expanduser(opt_value(opts, "-C", "--cd") or os.getcwd()))
    if not os.path.isdir(cwd):
        cwd = os.getcwd()
    # 只有实时搜索才给 WebSearch / WebFetch：web_search="cached" 只查缓存，不能变成实时联网
    web = "--search" in opts or (codex_config(opts, "web_search") or "").lower() == "live" or \
        (codex_config(opts, "tools.web_search") or "").lower() == "true"
    job = {"cwd": cwd, "write": codex_sandbox(opts) != "read-only", "web": web, "sink": sink,
           "effort": EFFORT_TO_CLAUDE.get((codex_config(opts, "model_reasoning_effort") or "").lower()),
           "add_dirs": [os.path.abspath(os.path.expanduser(d)) for d in opt_all(opts, "--add-dir")],
           "persist": "--ephemeral" not in opts}
    try:
        tmpdir = tempfile.TemporaryDirectory(prefix="codex-pool-handoff-")
    except OSError as e:
        log(T(f"建不了临时目录（{e.strerror}），没有交给别家",
              f"Not handed to another provider: couldn't create a temporary directory ({e.strerror})"))
        return None
    with tmpdir as tmp:
        if sub and sub[0] == "review":
            task = review_task(sub, cwd, tmp)
            if not task:
                return None
            job.update(write=False, web=False, add_dirs=[*job["add_dirs"], tmp],
                       prompt=handoff_note(CODEX, task, cwd=cwd, busy_for=busy_for, review=True))
            return hand_off(CODEX, job, busy_for, waits, order)
        if sub:  # resume / fork：一段更早的会话里的后续要求（会话 id 后面那个参数；--last 时是第一个）
            sub_opts, pos = split_exec_tail(sub[1:])
            i = 0 if "--last" in sub_opts else 1
            task = pos[i] if i < len(pos) else None
        else:
            task = prompt
        if not task or not task.strip():
            log(T("没有任务原文可以交出去，没有交给别家", "Not handed to another provider: there's no task text to pass on"))
            return None
        extra, copies = None, []
        for k, src in enumerate(multi_values(opts, "-i", "--image")):  # 图片复制一份，接手方用 Read 看
            dst = Path(tmp) / f"image{k + 1}{Path(src).suffix}"
            with contextlib.suppress(OSError):
                shutil.copy2(Path(src).expanduser(), dst)
                copies.append(str(dst))
        if copies:
            job["add_dirs"].append(tmp)
            extra = T("任务附带的图片（用 Read 工具打开）：", "Images attached to the task (open them with the Read tool):") \
                + "\n" + "\n".join(copies)
        last = last or (codex_last_message(thread_id) if thread_id else None)
        job["prompt"] = handoff_note(CODEX, task, last, extra, cwd, busy_for, followup=bool(sub))
        return hand_off(CODEX, job, busy_for, waits, order)


def claude_instructions(opts):
    """claude 参数里的系统提示（--system-prompt / --append-system-prompt 和它们的 -file 版本）：交给别家时写进任务里，
    比如 delegate 对报告格式的要求。"""
    parts = [opt_value(opts, "--system-prompt"), opt_value(opts, "--append-system-prompt")]
    for name in ("--system-prompt-file", "--append-system-prompt-file"):
        path = opt_value(opts, name)
        if path:
            with contextlib.suppress(OSError):
                parts.append(Path(path).expanduser().read_text())
    text = "\n\n".join(p.strip() for p in parts if p and p.strip())
    return T("调用方的要求（原本写在系统提示里）：", "Instructions from the caller (originally in the system prompt):") \
        + "\n" + text if text else None


def claude_tool_rules(values):
    """拆逗号或空格分隔的工具名，保留括号里的权限规则（比如 Bash(git log *)）。"""
    rules = []
    for value in values:
        start = depth = 0
        for i, c in enumerate(value):
            if c == "(":
                depth += 1
            elif c == ")" and depth:
                depth -= 1
            elif not depth and (c == "," or c.isspace()):
                if start < i:
                    rules.append(value[start:i])
                start = i + 1
        if start < len(value):
            rules.append(value[start:])
    return rules


def claude_handoff(opts, prompt, stdin_data, task, fmt, last, sink, busy_for, waits, codex_exclude=()):
    """Claude 一直满：把任务整理成中立的样子（job）交给别家（hand_off）。返回接手方的结果；没交出去返回 None。"""
    order = handoff_order(CLAUDE)  # 先看能不能交，再做准备
    if not order:
        return None
    if fmt == "stream-json":
        log(T("要的是 JSON 事件流（--output-format stream-json），别家的输出对不上，没有交给别家",
              "Not handed to another provider: the caller wants the JSON event stream (--output-format stream-json), "
              "which another provider can't produce"))
        return None
    if opt_value(opts, "--json-schema"):
        log(T("回复要按 --json-schema 的格式，没有交给别家",
              "Not handed to another provider: the reply has to follow --json-schema"))
        return None
    if has_option(opts, "--worktree") or any(o.startswith("-w") for o in opts):
        log(T("Claude 任务用了 --worktree / -w，接手方无法确定实际工作目录，没有交给别家",
              "Not handed to another provider: Claude used --worktree / -w and its checkout can't be determined"))
        return None
    # --restricted 把文件工具限在工作目录里；--settings 能带权限规则和钩子；--agent 的定义能限定工具：接手方都照不了
    if "--restricted" in opts or has_option(opts, "--settings", "--agent"):
        log(T("Claude 任务用了 --restricted、--settings 或 --agent，接手方保证不了同样的限制，没有交给别家",
              "Not handed to another provider: the Claude task used --restricted, --settings or --agent, and the "
              "receiver can't guarantee the same limits"))
        return None
    if has_option(opts, "--max-turns", "--max-budget-usd"):
        log(T("Claude 任务限定了 --max-turns / --max-budget-usd，接手方没法遵守，没有交给别家",
              "Not handed to another provider: the receiver can't keep to the task's --max-turns / --max-budget-usd"))
        return None
    delegate = task is not None  # 只有 delegate 入口会单独传自己的任务说明
    task = task or prompt
    if stdin_data and stdin_data.strip():
        task = f"{task.strip()}\n\n<stdin>\n{stdin_data.rstrip()}\n</stdin>" if task and task.strip() else stdin_data
    if not task or not task.strip():
        log(T("没有任务原文可以交出去，没有交给别家", "Not handed to another provider: there's no task text to pass on"))
        return None
    mode = opt_value(opts, "--permission-mode")
    bypass = mode == "bypassPermissions" or "--dangerously-skip-permissions" in opts
    allow_opts = ("--allowedTools", "--allowed-tools")
    deny_opts = ("--disallowedTools", "--disallowed-tools")
    tool_values = multi_values(opts, "--tools")
    tools = claude_tool_rules(tool_values)
    allowed = claude_tool_rules(multi_values(opts, *allow_opts))
    denied = [rule.partition("(")[0] for rule in claude_tool_rules(multi_values(opts, *deny_opts))]
    restrict_tools = has_option(opts, "--tools") and tools != ["default"]
    restrict_allow = has_option(opts, *allow_opts)
    restricted = not delegate and has_option(opts, "--tools", *allow_opts, *deny_opts)
    if restricted and ((restrict_tools and ("Read" not in tools or any(not s.strip() for s in tool_values)))
                       or (restrict_allow and "Read" not in allowed)
                       or any(fnmatchcase("Read", rule) for rule in denied)):
        log(T("Claude 的工具限制无法保证接手方遵守原有的文件读取权限，没有交给别家",
              "Not handed to another provider: Claude's tool restrictions prevent unrestricted file reads"))
        return None
    web_requested = "WebSearch" in allowed or (bypass and not restrict_allow)
    web = web_requested and (not restrict_tools or "WebSearch" in tools) and \
        not any(fnmatchcase(tool, rule) for tool in WEB_TOOLS for rule in denied)
    effort, (want_sid, cont), cwd = opt_value(opts, "--effort"), resume_target(opts), os.getcwd()
    job = {"cwd": cwd, "write": not restricted and (bypass or mode == "acceptEdits"), "web": web, "sink": sink,
           "effort": effort if effort in DELEGATE_EFFORTS else None,
           "add_dirs": [os.path.abspath(os.path.expanduser(d)) for d in multi_values(opts, "--add-dir")],
           "persist": "--no-session-persistence" not in opts, "exclude": codex_exclude,
           "prompt": handoff_note(CLAUDE, task, last, claude_instructions(opts), cwd, busy_for,
                                  followup=bool(want_sid or cont))}
    return hand_off(CLAUDE, job, busy_for, waits, order)


def claude_takes_over(job, seat, waits):
    """别家满了，Claude 席位接手（run_pool_claude：选席位、撞线换号照常）。权限只会比原来的更严：
    只读 → Read / Grep / Glob；能写 → acceptEdits 加 Edit / Write。原任务开了联网搜索才给 WebSearch / WebFetch。
    Bash、钩子和 MCP 一律禁用。"""
    web = list(WEB_TOOLS) if job["web"] else []
    no_web = [] if web else list(WEB_TOOLS)
    args = ["-p", "--model", PROVIDERS[CLAUDE]["model"]()]
    if job["effort"]:
        args += ["--effort", job["effort"]]
    edits = EDIT_TOOLS if job["write"] else ()
    denied = ["Bash", "NotebookEdit", "mcp__*", *no_web]
    settings = {"disableAllHooks": True}
    if job["write"]:
        args += ["--permission-mode", "acceptEdits"]
        settings["permissions"] = {"blockWritesOutsideWorkingDirectories": True}
    else:
        denied.extend(EDIT_TOOLS)
    args += ["--tools", ",".join([*READ_TOOLS, *edits, *web]), "--allowedTools", *READ_TOOLS, *web,
             "--disallowedTools", *denied, "--strict-mcp-config", "--setting-sources", "",
             "--settings", json.dumps(settings)]
    if not job["persist"]:
        args.append("--no-session-persistence")
    if job["add_dirs"]:
        args += ["--add-dir", *job["add_dirs"]]
    info = {}
    rc = run_pool_claude([*args, "--", job["prompt"]], emit=False, info=info, seat_hint=seat, waits=waits,
                         handoff=False, cwd=job["cwd"], sink=job.get("sink"))
    r = info.get("result") or {}
    ok = rc == 0 and not r.get("is_error")  # 失败时 result 是报错，不当回复交出去
    return {"rc": rc, "text": (str(r.get("result") or "") or None) if ok else None,
            "seat": info.get("seat") or seat, "session": info.get("session_id"), "busy": bool(info.get("busy"))}


def codex_takes_over(job, seat, waits):
    """别家满了，Codex 席位接手（run_pool：选席位、撞线换号照常）。权限只会比原来的更严：原来能写（acceptEdits /
    bypassPermissions / delegate）→ --sandbox workspace-write，否则 read-only；绝不 --dangerously-bypass-approvals-and-sandbox。
    原任务能用 WebSearch / WebFetch 才开联网搜索。模型不指定（用 Codex 自己的默认）。"""
    # Codex 会合并 TOML 表，单独传空 mcp_servers 清不掉席位配置。
    opts = ["--sandbox", "workspace-write" if job["write"] else "read-only", "--skip-git-repo-check",
            "--ignore-user-config", "-c", "mcp_servers={}", "-c", "features.plugins=false", "-c", "features.apps=false",
            "-C", job["cwd"], "-c", 'web_search="live"' if job["web"] else 'web_search="disabled"']
    if job["effort"]:
        opts += ["-c", f'model_reasoning_effort="{job["effort"]}"']
    if not job["persist"]:
        opts.append("--ephemeral")
    if job["write"]:  # --add-dir 是"另外能写的目录"；只读沙箱本来就能读
        for d in job["add_dirs"]:
            opts += ["--add-dir", d]
    if PROVIDERS[CODEX]["model"]():
        opts += ["-m", PROVIDERS[CODEX]["model"]()]
    info = {}
    rc = run_pool(opts, prompt=job["prompt"], final_only=True, emit=False, info=info, seat_hint=seat, waits=waits,
                  handoff=False, sink=job.get("sink"), exclude=job.get("exclude", ()))
    return {"rc": rc, "text": info.get("text") if rc == 0 else None,  # 失败时最后那句话不当回复交出去
            "seat": info.get("seat") or seat, "session": info.get("session"), "busy": bool(info.get("busy")),
            "seats": info.get("seats", ())}


# 每一家：命令在哪（bin）、怎么认报错（classify：busy / limit / rate / auth / other）、怎么接手别家的一个任务
# （takes_over(job, 席位, 重试间隔)）、接手时用什么模型（None：它自己的默认）。以后加一家就加一项。
PROVIDERS = {
    CODEX: {"label": "Codex", "bin": codex_path, "classify": classify, "takes_over": codex_takes_over,
            "model": lambda: None},
    CLAUDE: {"label": "Claude", "bin": claude_bin, "classify": classify_claude, "takes_over": claude_takes_over,
             "model": lambda: os.environ.get("CODEX_POOL_FALLBACK_CLAUDE_MODEL") or "opus"},
}


def fallback_order(st, kind):
    """kind 这一家一直满时，按什么顺序交给别家：状态文件里的 fallback.<kind>（[] 是关掉），没设就是其它每一家。"""
    v = (st.get("fallback") or {}).get(kind)
    if v is None:
        return [k for k in PROVIDERS if k != kind]
    return [k for k in v if k in PROVIDERS and k != kind]


def receiver_seat(kind, exclude=()):
    """kind 这一家现在能不能接手：(席位, None) 或 (None, 为什么不行)。选席位和平时一样（pick_seat）。"""
    label = PROVIDERS[kind]["label"]
    if not PROVIDERS[kind]["bin"]():
        return None, T(f"找不到 {kind} 命令", f"the {kind} command isn't installed")
    with locked_state() as st:
        now = time.time()
        names = seat_names(st, kind, "pool")
        seat, ready = pick_seat(st, now, kind=kind, exclude=exclude), earliest_ready(st, kind, exclude)
    if seat:
        return seat, None
    if not names:
        return None, T(f"池子里没有 {label} 席位", f"there are no {label} seats in the pool")
    if all(n in exclude for n in names):
        return None, T(f"没有未参与实现的 {label} 席位可复查", f"no {label} seat other than the implementation seat(s) can review")
    if ready is None:
        return None, T(f"{label} 席位都没登录或被禁用了", f"no {label} seat is logged in and enabled")
    return None, T(f"{label} 席位都在冷却，最早 {fmt_ts(ready)} 恢复",
                   f"every {label} seat is cooling down (the first is back at {fmt_ts(ready)})")


def handoff_order(origin):
    """origin 这一家一直满时，按什么顺序交给别家。交不了（设了 CODEX_POOL_NO_FALLBACK、任务本身是接力过来的、
    接力关着）返回 None，原因打在 stderr 上。准备交接（临时目录、diff）之前先问它。"""
    olabel = PROVIDERS[origin]["label"]
    if os.environ.get(NO_FALLBACK_ENV):
        log(T(f"设了 {NO_FALLBACK_ENV}，不交给别家", f"{NO_FALLBACK_ENV} is set, so the task isn't handed to another provider"))
        return None
    if os.environ.get(HANDOFF_ENV):
        log(T("这个任务是接力过来的，不再往下交", "This task was already handed over once, so it isn't handed on again"))
        return None
    with locked_state() as st:
        order = fallback_order(st, origin)
    if not order:
        log(T(f"{olabel} 的接力关着（打开：codex-pool fallback {origin} on）",
              f"Handoff is off for {olabel} (turn it on: codex-pool fallback {origin} on)"))
        return None
    return order


def hand_off(origin, job, busy_for, waits, order):
    """origin 这一家一直满：按接力顺序（handoff_order）交给下一家接着做。每家最多交一次；接手方那边也满，只按前
    HANDOFF_BUSY_TRIES 个间隔再试，不再往下交，更不会交回来。返回接手方的结果 {rc, text, seat, session, busy, kind}；
    一家都没交出去返回 None（原因已经打在 stderr 上）。"""
    olabel = PROVIDERS[origin]["label"]
    out = None
    for kind in order:
        label = PROVIDERS[kind]["label"]
        seat, why = receiver_seat(kind, job.get("exclude", ()) if kind == CODEX else ())
        if not seat:
            log(T(f"没法交给 {label}：{why}", f"Can't hand the task to {label}: {why}"))
            continue
        model = PROVIDERS[kind]["model"]() or T("默认模型", "its default model")
        log(T(f"→ {olabel} 满了 {busy_for}，交给 {label} 席位 {seat}（{model}）接着做",
              f"→ {olabel} has been at capacity for {busy_for}; handing the task to {label} seat {seat} ({model})"))
        os.environ[HANDOFF_ENV] = origin  # 接手方起的进程（比如它在 Bash 里调 codex exec）也不会再交出去
        try:
            out = dict(PROVIDERS[kind]["takes_over"](job, seat, waits[:HANDOFF_BUSY_TRIES]), kind=kind)
        finally:
            os.environ.pop(HANDOFF_ENV, None)
        if not out["busy"]:
            return out
        log(T(f"✗ {label} 也满了", f"✗ {label} is at capacity too"))
    return out


FALLBACK_USAGE = "codex-pool fallback [codex|claude] [on|off|ORDER]"


def fallback_line(st, kind, total):
    """fallback 的一行：这一家的模型一直满时交不交给别家、交给谁。"""
    label, order = PROVIDERS[kind]["label"], fallback_order(st, kind)
    if not order:
        return T(f"{label}：关 · 模型满了只在同一席位重试约 {total}，不交给别家",
                 f"{label}: off · when its model is at capacity, it only retries on the same seat for about {total}")
    names = " → ".join(PROVIDERS[k]["label"] for k in order)
    return T(f"{label}：开 · 模型满了先在同一席位重试约 {total}，再交给 {names}",
             f"{label}: on · when its model is at capacity, it retries on the same seat for about {total}, "
             f"then hands the task to {names}")


def cmd_fallback(a):
    """fallback [codex|claude] [on|off|顺序]：某一家的模型一直满时，交不交给别家、按什么顺序（默认交给其它每一家）。"""
    kind, mode = (a.kind or "").lower() or None, (a.mode or "").lower() or None
    if kind in ("on", "off") and mode is None:
        sys.exit(T(f"先写是哪一家：codex-pool fallback codex {kind}（或 claude {kind}）",
                   f"Say which provider first: codex-pool fallback codex {kind} (or claude {kind})"))
    if kind not in (None, *PROVIDERS):
        sys.exit(T(f"不认识 {a.kind}：写 {' 或 '.join(PROVIDERS)}（{FALLBACK_USAGE}）",
                   f"Unknown provider: {a.kind}. Use {' or '.join(PROVIDERS)} ({FALLBACK_USAGE})"))
    order = None
    if mode not in (None, "on", "off"):
        order = list(dict.fromkeys(k.strip() for k in mode.split(",") if k.strip()))
        others = ", ".join(k for k in PROVIDERS if k != kind)
        if not order or any(k not in PROVIDERS or k == kind for k in order):
            sys.exit(T(f"顺序里只能写别的几家（{others}），用逗号隔开；或者写 on / off（{FALLBACK_USAGE}）",
                       f"The order may only name the other providers ({others}), comma-separated; or use on / off "
                       f"({FALLBACK_USAGE})"))
    total = fmt_dur(sum(busy_waits()))
    with locked_state() as st:
        if mode:
            fb = st.setdefault("fallback", {})
            if mode == "on":
                fb.pop(kind, None)
            else:
                fb[kind] = [] if mode == "off" else order
            if not fb:
                st.pop("fallback")
        lines = [fallback_line(st, k, total) for k in PROVIDERS if kind in (None, k)]
    print("\n".join(lines))
    if os.environ.get(NO_FALLBACK_ENV):
        print(T(f"（现在设了 {NO_FALLBACK_ENV}：一律只重试、不交给别家）",
                f"({NO_FALLBACK_ENV} is set right now: busy tasks only retry and are never handed over)"))
    if not mode:
        print(T("改：codex-pool fallback codex|claude on|off（或者写交给哪几家，逗号隔开）",
                "Change it: codex-pool fallback codex|claude on|off (or name the providers to hand to, comma-separated)"))


# ---------------- 管理命令 ----------------

def read_identity(name):
    """席位登录的是哪个账号（见 identity_at）。"""
    return identity_at(provider(name), seat_login_file(name))


def identity_at(kind, p):
    """登录文件 p（见 login_file）里是哪个账号：{"email", "plan", "workspace"}，没登录返回 None。只读文件，不起进程。"""
    if kind == CLAUDE:
        acct = read_claude_account(p)
        if not acct:
            return None
        return {"email": acct.get("emailAddress"),
                "plan": (acct.get("organizationType") or "").replace("claude_", "") or None,
                "workspace": (acct.get("organizationUuid") or "")[:8]}
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text())
    except Exception:
        return {"error": T("auth.json 读不了", "can't read auth.json")}
    if d.get("OPENAI_API_KEY") and not d.get("tokens"):
        return {"email": "(API key)", "plan": "api"}
    tok = (d.get("tokens") or {}).get("id_token") or ""
    try:
        payload = tok.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        auth = claims.get("https://api.openai.com/auth") or {}
        ws = auth.get("chatgpt_account_id") or (d.get("tokens") or {}).get("account_id") or ""
        return {
            "email": claims.get("email"),
            "plan": auth.get("chatgpt_plan_type"),
            "workspace": ws[:8],
        }
    except Exception:
        return {"email": "?", "plan": d.get("auth_mode")}


CLAUDE_SHARED = ("CLAUDE.md", "settings.json", "keybindings.json", "agents", "commands", "skills", "output-styles",
                 "plugins")
CODEX_SHARED = ("AGENTS.md", "AGENTS.override.md", "prompts", "skills", "rules")


def prepare_seat_dir(name, share=True):
    """新席位的目录，让它用起来和你平时的 codex / claude 一样：
    Codex 席位共用一份 config.toml（第一次从你的 ~/.codex/config.toml 复制），并用符号链接共用 ~/.codex 里的
    AGENTS.md、prompts 等；Claude 席位用符号链接共用 ~/.claude 里的 CLAUDE.md、settings.json、agents、skills 等。
    改一处处处生效。用你自己目录的席位一律不动。"""
    h = seat_cfg(name).get("home")
    if h == "default":
        return
    home = seat_home(name)
    home.mkdir(parents=True, exist_ok=True)
    if h:
        return
    if provider(name) == CODEX:
        SHARED_DIR.mkdir(parents=True, exist_ok=True)
        shared_cfg = SHARED_DIR / "config.toml"
        mine = Path.home() / ".codex" / "config.toml"
        if not shared_cfg.exists():
            if mine.is_file():
                shutil.copy2(mine, shared_cfg)
                print(T(f"Codex 席位共用的配置从你的 ~/.codex/config.toml 复制而来：{shared_cfg}",
                        f"The config shared by Codex seats starts as a copy of your ~/.codex/config.toml: {shared_cfg}"))
            else:
                shared_cfg.write_text(T("# 所有 Codex 席位共用的配置（model、sandbox 等）\n",
                                        "# Codex config shared by all seats (model, sandbox, ...)\n"))
        link = home / "config.toml"
        if not link.exists() and not link.is_symlink():
            link.symlink_to(shared_cfg)
        items, base = (CODEX_SHARED if share else ()), Path.home() / ".codex"
    else:
        items, base = (CLAUDE_SHARED if share else ()), Path.home() / ".claude"
    for item in items:
        src, link = base / item, home / item
        if src.exists() and not link.exists() and not link.is_symlink():
            link.symlink_to(src)


def add_seat(name, kind, home=None, pool=None, prime=None, share=True, reserve=None):
    """添加或修改一个席位，返回是不是新加的。"""
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        sys.exit(T(f"席位名只能用字母数字 . _ -：{name}", f"Seat names may only use letters, digits, . _ -: {name}"))
    if home and home != "default":
        home = str(Path(home).expanduser().resolve())
    with locked_state() as st:
        s = st["seats"].get(name)
        if s and s.get("provider", CODEX) != kind:
            sys.exit(T(f"{name} 已经是 {s.get('provider', CODEX)} 席位了：换个名字，或先 codex-pool remove {name}",
                       f"{name} is already a {s.get('provider', CODEX)} seat: pick another name, or "
                       f"codex-pool remove {name} first"))
        new = s is None
        s = st["seats"].setdefault(name, {})
        s["provider"] = kind
        if home:
            s["home"] = home
        if pool is not None:
            s["pool"] = pool
        if prime is not None:
            s["prime"] = prime
        if reserve is not None:
            s["reserve"] = reserve
        if name not in st["order"]:
            st["order"].append(name)
        _sync_cfg(st)
        clash = [n for n in seat_names(st, kind) if n != name and seat_home(n) == seat_home(name)]
        if clash:  # 退出时不会写回状态文件
            sys.exit(T(f"{clash[0]} 已经在用这个目录了（{seat_home(name)}）",
                       f"{clash[0]} already uses that directory ({seat_home(name)})"))
    prepare_seat_dir(name, share)
    return new


def cmd_add(a):
    with locked_state() as st:
        existing = (st["seats"].get(a.name) or {}).get("provider")
    kind = CLAUDE if a.claude else (existing or CODEX)  # 改已有的席位时不用再写 --claude
    new = add_seat(a.name, kind, a.home, a.pool, a.prime, share=not a.no_share, reserve=a.reserve)
    with locked_state() as st:
        s = dict(st["seats"][a.name])
    where = T("你平时的登录", "your usual login") if s.get("home") == "default" else str(seat_home(a.name))
    flags = (T("进池子", "pool") if s.get("pool", True) else T("不进池子", "no pool")) + " · " + \
            (T("预热", "prime") if s.get("prime", True) else T("不预热", "no prime")) + \
            (T(f" · 备用（分数 ×{RESERVE_FACTOR:g}，5 小时窗口剩不到 {RESERVE_KEEP_5H}% 时留给你）",
               f" · reserve (score ×{RESERVE_FACTOR:g}; kept for you while its 5h window has < {RESERVE_KEEP_5H}% left)")
             if s.get("reserve") else "")
    print(T(f"{'已添加' if new else '已更新'} {kind} 席位 {a.name}：{where}（{flags}）",
            f"{'Added' if new else 'Updated'} {kind} seat {a.name}: {where} ({flags})"))
    if not logged_in(a.name):
        print(T(f"下一步：codex-pool login {a.name}", f"Next: codex-pool login {a.name}"))


def cmd_init(a):
    """init seat1 seat2 ...：一次加几个 Codex 席位。"""
    if a.config_from:
        SHARED_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path(a.config_from).expanduser(), SHARED_DIR / "config.toml")
    for name in a.seats:
        add_seat(name, CODEX)
    with locked_state() as st:
        order = list(st["order"])
    print(T(f"池子在 {ROOT}，席位顺序：{' → '.join(order)}", f"Pool at {ROOT}, seat order: {' → '.join(order)}"))
    print(T("下一步给每个席位登录，例如：", "Next, log each seat in, e.g.:"))
    for n in a.seats:
        print(f"  codex-pool login {n}")


def cmd_remove(a):
    with locked_state() as st:
        if a.name not in st["seats"]:
            sys.exit(T(f"没有席位 {a.name}", f"No seat named {a.name}"))
        kind, own_dir = provider(a.name), st["seats"][a.name].get("home")
        home, env = seat_home(a.name), seat_env(a.name)
        st["seats"].pop(a.name)
        st["order"] = [n for n in st["order"] if n != a.name]
        for k in LAST_KEY.values():
            if st.get(k) == a.name:
                st.pop(k)
    with prime_lock():
        ps = load_prime_state()
        if ps.pop(a.name, None) is not None:
            save_prime_state(ps)
    print(T(f"已从池子里去掉 {a.name}", f"Removed {a.name} from the pool"))
    if not a.delete_login:
        return
    if own_dir:
        print(T(f"它用的是你自己的目录（{home}），没删", f"It uses your own directory ({home}); left it alone"))
        return
    if kind == CLAUDE and claude_bin():  # 登录凭据可能在钥匙串里，先正常登出
        subprocess.run([claude_bin(), "auth", "logout"], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                       timeout=60)
    shutil.rmtree(home, ignore_errors=True)
    print(T(f"已删除它的登录和目录（{home}）", f"Deleted its login and directory ({home})"))


def clipboard_cmd():
    """把一行文字放进剪贴板的命令：macOS 用 pbcopy，Linux 用 wl-copy（Wayland）或 xclip（X11）。
    都没有，或者设了 CODEX_POOL_NO_CLIPBOARD，就返回 None：不碰剪贴板。"""
    if os.environ.get("CODEX_POOL_NO_CLIPBOARD"):
        return None
    for tool, needs, extra in (("pbcopy", None, []), ("wl-copy", "WAYLAND_DISPLAY", []),
                               ("xclip", "DISPLAY", ["-selection", "clipboard"])):
        path = shutil.which(tool)
        if path and (needs is None or os.environ.get(needs)):
            return [path, *extra]
    return None


def write_open_stubs(d, clip):
    """在目录 d 里放 open / xdg-open 两个替身。claude auth login 想打开浏览器时会调到它们：浏览器不开，
    登录链接放进剪贴板（clip 是剪贴板命令，None 就不放），再写进 d/login-url。返回这个文件。"""
    url_file = d / "login-url"
    copy = f"printf '%s' \"$a\" | {shlex.join(clip)} >/dev/null 2>&1\n      " if clip else ""
    script = ("#!/bin/sh\n"
              "# codex-pool: stands in for open / xdg-open while `claude auth login` runs, so no browser opens by itself\n"
              "for a in \"$@\"; do\n"
              "  case \"$a\" in\n"
              "    http://*|https://*)\n"
              f"      {copy}printf '%s\\n' \"$a\" >> {shlex.quote(str(url_file))} ;;\n"
              "  esac\n"
              "done\n"
              "exit 0\n")
    for name in ("open", "xdg-open"):
        (d / name).write_text(script)
        (d / name).chmod(0o755)
    return url_file


def _show_login_link(url_file, stop, copied):
    """open 替身记下登录链接后，在终端里完整打印一次：没有剪贴板工具时也能自己复制。"""
    while True:
        with contextlib.suppress(OSError):
            data = url_file.read_text()
            if "\n" in data:  # 整行写完了
                head = T("登录链接（已复制到剪贴板）：", "Login link (copied to your clipboard):") if copied \
                    else T("登录链接：", "Login link:")
                print(f"\n{head}\n{data.splitlines()[0]}\n", flush=True)
                return
        if stop.wait(0.2):  # 登录结束了就不再等
            return


def claude_login_no_browser(b, name):
    """claude auth login，但不让它自己打开浏览器：浏览器里多半登着你的主账号，点一下"授权"就绑错了号。
    PATH 最前面放一个临时目录，里面的 open / xdg-open 替身把登录链接放进剪贴板，再打印出来，粘贴到无痕窗口里登录。"""
    clip = clipboard_cmd()
    keys = "Cmd+Shift+N" if sys.platform == "darwin" else "Ctrl+Shift+N"
    where = T("会复制到剪贴板，也会打印在下面", "will be copied to your clipboard and printed below") if clip else \
        T("会打印在下面", "will be printed below")
    print(T(f"这次不会自动打开浏览器（浏览器里登着哪个账号，点一下“授权”就绑定哪个）。登录链接{where}：\n"
            f"  1. 先关掉所有无痕窗口：Chrome 的无痕窗口共用一个登录状态。\n"
            f"  2. 新开一个无痕窗口（Chrome：{keys}）。\n"
            f"  3. 把链接粘贴进去，登录 {name} 要用的那个账号。\n"
            f"  4. 如果网页上显示一串代码，把它粘贴回这个终端。\n"
            f"（想照旧让浏览器自己打开：codex-pool login {name} --open-browser）",
            f"The browser won't open by itself (one click there would give this seat whatever account it's signed\n"
            f"in to). The login link {where}:\n"
            f"  1. Close all private windows first: in Chrome they share one session.\n"
            f"  2. Open a new private window (Chrome: {keys}).\n"
            f"  3. Paste the link and sign in with the account meant for {name}.\n"
            f"  4. If the page shows a code, paste it back into this terminal.\n"
            f"(To let the browser open by itself as before: codex-pool login {name} --open-browser)"), flush=True)
    env = seat_env(name)
    with tempfile.TemporaryDirectory(prefix="codex-pool-login-") as d:  # 用完连同替身一起删掉
        url_file = write_open_stubs(Path(d), clip)
        env["PATH"] = os.pathsep.join([d] + ([env["PATH"]] if env.get("PATH") else []))
        env["BROWSER"] = str(Path(d) / "open")  # 有的程序按 $BROWSER 打开链接：也指向替身
        stop = threading.Event()
        watcher = threading.Thread(target=_show_login_link, args=(url_file, stop, bool(clip)), daemon=True)
        watcher.start()
        try:
            return subprocess.call([b, "auth", "login"], env=env)
        finally:
            stop.set()
            watcher.join(timeout=2)


def cmd_login(a):
    with locked_state() as st:
        known = a.seat in st["seats"]
    if not known:
        sys.exit(T(f"没有席位 {a.seat}，先 codex-pool add {a.seat}（Claude 加 --claude）",
                   f"No seat named {a.seat}; codex-pool add {a.seat} first (add --claude for Claude)"))
    if provider(a.seat) == CLAUDE:
        b = claude_bin()
        if not b:
            sys.exit(T("找不到 claude：装一下 Claude Code，或设 CLAUDE_BIN=/path/to/claude",
                       "claude not found: install Claude Code, or set CLAUDE_BIN=/path/to/claude"))
        if not is_default_home(a.seat):
            seat_home(a.seat).mkdir(parents=True, exist_ok=True)
        if a.device_auth:
            print(T("（--device-auth 只对 Codex 席位有效，Claude 照常用浏览器登录）",
                    "(--device-auth only applies to Codex seats; Claude logs in through the browser as usual)"))
        if a.open_browser or is_default_home(a.seat):  # 你平时的登录：照旧让浏览器自己打开
            print(T("会弹浏览器登录 Claude。浏览器里当前登录的 claude.ai 账号就是会被绑定的账号，\n"
                    "多账号时建议把打印出来的链接复制到无痕窗口打开。",
                    "A browser window opens to log in to Claude. Whichever claude.ai account is signed in there\n"
                    "is the one this seat gets. With several accounts, paste the printed link into a private window."),
                  flush=True)
            rc = subprocess.call([b, "auth", "login"], env=seat_env(a.seat))
        else:
            rc = claude_login_no_browser(b, a.seat)
        ident = read_identity(a.seat)
    else:
        if a.device_auth:
            print(T("用设备码登录：把打印出的链接复制到【无痕窗口】，登录这个席位对应的账号。",
                    "Device-code login: open the printed link in a private window and sign in with this seat's account."))
        else:
            print(T("会弹浏览器授权。注意浏览器里当前登录的 ChatGPT 账号就是会被绑定的账号，\n"
                    "多账号时建议把授权链接复制到无痕窗口打开，或者用 --device-auth。",
                    "A browser window opens for authorization. Whichever ChatGPT account is signed in there\n"
                    "is the one this seat gets. With several accounts, open the link in a private window or use --device-auth."))
        if not is_default_home(a.seat):
            seat_home(a.seat).mkdir(parents=True, exist_ok=True)
        rc = subprocess.call([codex_bin(), "login", *(["--device-auth"] if a.device_auth else [])],
                             env=seat_env(a.seat))
        ident = read_identity(a.seat)
    if ident:
        print(T(f"{a.seat} 现在登录的是：{ident.get('email')}（{ident.get('plan')}）",
                f"{a.seat} is now logged in as {ident.get('email')} ({ident.get('plan')})"))
        with locked_state() as st:
            s = st["seats"].setdefault(a.seat, {})
            for k in ("disabled", "cooldown_until", "last_error", "limits", "limits_tried"):
                s.pop(k, None)  # 可能是上一个账号留下的
            same_kind = [n for n in seat_names(st, provider(a.seat)) if n != a.seat]
        with prime_lock():  # 下一轮预热马上重新看这个席位，不沿用旧账号 / 未登录时排的时间
            ps = load_prime_state()
            if ps.pop(a.seat, None) is not None:
                save_prime_state(ps)
        email = ident.get("email")
        twins = [n for n in same_kind if email and email != "?" and (read_identity(n) or {}).get("email") == email]
        if twins:  # 浏览器里登着的还是上一个账号：多半是没用无痕窗口
            print(T(f"⚠ {', '.join(twins)} 登录的也是 {email}：同一个账号共享同一份额度。"
                    f"用无痕窗口重新运行 codex-pool login {a.seat}，登录另一个账号",
                    f"⚠ {', '.join(twins)} is logged into {email} too, and one account means one quota. "
                    f"Run codex-pool login {a.seat} again and sign in with another account in a private window"))
    return rc


def usual_reserve_note(st, kind, label):
    """reserve-usual 开着时 status 表格下面的一行：你平时的登录是哪个账号，哪个席位因此自动当备用。"""
    ident, spared = usual_identity(kind), usual_reserve_seats(st, kind)
    if not ident:
        return T(f"你平时的 {label} 登录：没登录，没有席位自动当备用",
                 f"Your usual {label} login: not logged in, so no seat is kept in reserve for it")
    who, names = ident.get("email") or "?", ", ".join(spared)
    if not spared:
        return T(f"你平时的 {label} 登录是 {who}：池子里没有这个账号，没有席位自动当备用",
                 f"Your usual {label} login is {who}: no seat in the pool is on that account, so none is kept in reserve")
    return T(f"你平时的 {label} 登录是 {who}：{names} 自动当备用",
             f"Your usual {label} login is {who}: {names} {'is' if len(spared) == 1 else 'are'} kept in reserve")


def cmd_status(a):
    with locked_state() as st:
        order, seats = list(st["order"]), dict(st["seats"])
    if not order:
        print(T("池子是空的：先 codex-pool add <名字>（Claude 席位加 --claude）",
                "The pool is empty: codex-pool add <name> (add --claude for a Claude seat)"))
        return
    now = time.time()
    seen = {}
    nw = max([10] + [len(n) + 1 for n in order])
    for name in order:
        s = seats.get(name, {})
        kind = s.get("provider", CODEX)
        ident = read_identity(name)
        who = "" if not ident else f"{ident.get('email')} [{ident.get('plan')} · {T('空间', 'workspace')} {ident.get('workspace') or '?'}]"
        ok = False
        if not ident:
            state = T("未登录（不会被调度）", "not logged in (skipped)")
        elif s.get("disabled"):
            state = T("禁用（需要重新 login）", "disabled (log in again)")
        elif s.get("cooldown_until", 0) > now:
            state = T(f"冷却到 {fmt_ts(s['cooldown_until'])}", f"cooling until {fmt_ts(s['cooldown_until'])}")
        else:
            state, ok = T("可用", "available"), True
        notes = ([T("你平时的登录", "your usual login")] if s.get("home") == "default" else
                 [s["home"]] if s.get("home") else []) + \
                ([] if s.get("pool", True) else [T("不进池子", "no pool")]) + \
                ([] if s.get("prime", True) else [T("不预热", "no prime")]) + \
                ([T("备用", "reserve")] if s.get("reserve") else
                 [T("备用（跟随你平时的登录）", "reserve (your usual login)")] if usual_reserve(st, name) else [])
        print(f"{name:{nw}s} {kind:6s} {state:{24 if UI_LANG == 'zh' else 26}s} {who}"
              + (f"  ({' · '.join(notes)})" if notes else ""))
        if s.get("last_error") and not ok:
            print(f"{'':{nw}s} └ {s['last_error'][:140]}")
        if a.check and kind == CODEX:
            out = subprocess.run([codex_bin(), "login", "status"], env=seat_env(name),
                                 capture_output=True, text=True)
            print(f"{'':{nw}s} └ codex login status: {(out.stdout or out.stderr).strip()[:120]}")
        elif a.check:
            info = claude_auth_status(name) or {}
            print(f"{'':{nw}s} └ claude auth status: loggedIn={info.get('loggedIn')} {info.get('email') or ''}".rstrip())
        if ident and ident.get("email") and ident["email"] != "?":
            seen.setdefault((kind, ident["email"]), []).append(name)
    for kind, label in ((CLAUDE, "Claude"), (CODEX, "Codex")):
        if reserve_usual_on(st, kind):
            print(usual_reserve_note(st, kind, label))
    for (_, email), names in seen.items():
        if len(names) > 1:
            print(T(f"⚠ {', '.join(names)} 登录的是同一个账号 {email}，它们共享同一份额度，等于没加席位",
                    f"⚠ {', '.join(names)} are logged into the same account {email}; they share one quota, "
                    f"so the extra seat adds nothing"))


def cmd_reset(a):
    with locked_state() as st:
        unknown = [n for n in a.seats if n not in st["seats"]]
        if unknown:
            sys.exit(T(f"没有这些席位：{', '.join(unknown)}", f"No such seats: {', '.join(unknown)}"))
        for name in (a.seats or st["order"]):
            s = st["seats"].setdefault(name, {})
            for k in ("cooldown_until", "disabled", "last_error"):
                s.pop(k, None)
    print(T("已清除", "Cleared"))


def cmd_strategy(a):
    with locked_state() as st:
        if a.mode:
            st["strategy"] = a.mode
        cur = st.get("strategy", "balance")
    print({"balance": T("balance：按额度平衡（每周剩余 ÷ 离重置时间，越大越先用）",
                        "balance: quota-balanced (weekly % left ÷ hours to the reset, highest first)"),
           "order": T("order：按添加的顺序，永远先用第一个可用的（备用席位排在其它席位后面）",
                      "order: the order seats were added in; always the first available seat (reserve seats "
                      "after the others)")}[cur])


RESERVE_USUAL_USAGE = "codex-pool reserve-usual [claude|codex] [on|off]"


def reserve_usual_line(st, kind, label):
    """reserve-usual 的一行：开没开、你平时的登录是哪个账号、哪些席位因此自动当备用（关着时：打开后会是哪些）。"""
    ident = usual_identity(kind)
    who = (ident.get("email") or "?") if ident else T("没登录", "not logged in")
    names = ", ".join(usual_reserve_seats(st, kind)) or T("池子里没有", "none in the pool")
    if reserve_usual_on(st, kind):
        return T(f"{label}：开 · 你平时的登录：{who} · 自动当备用：{names}",
                 f"{label}: on · your usual login: {who} · in reserve: {names}")
    return T(f"{label}：关 · 你平时的登录：{who} · 打开后自动当备用：{names}",
             f"{label}: off · your usual login: {who} · would be in reserve: {names}")


def cmd_reserve_usual(a):
    """reserve-usual [claude|codex] [on|off]：备用跟不跟随你平时的登录。不带参数：两种都看；只写种类：看这一种。"""
    kind, mode = (a.kind or "").lower() or None, (a.mode or "").lower() or None
    if kind in ("on", "off") and mode is None:
        sys.exit(T(f"先写是哪一种席位：codex-pool reserve-usual claude {kind}（或 codex {kind}）",
                   f"Say which kind of seat first: codex-pool reserve-usual claude {kind} (or codex {kind})"))
    if kind not in (None, CLAUDE, CODEX):
        sys.exit(T(f"没有 {a.kind} 这种席位：写 claude 或 codex（{RESERVE_USUAL_USAGE}）",
                   f"Unknown kind of seat: {a.kind}. Use claude or codex ({RESERVE_USUAL_USAGE})"))
    if mode not in (None, "on", "off"):
        sys.exit(T(f"不认识 {a.mode}：写 on 打开、off 关掉（{RESERVE_USUAL_USAGE}）",
                   f"Unknown setting: {a.mode}. Use on or off ({RESERVE_USUAL_USAGE})"))
    with locked_state() as st:
        if mode:
            st.setdefault("reserve_usual", {})[kind] = mode == "on"
    for k, label in ((CLAUDE, "Claude"), (CODEX, "Codex")):
        if kind in (None, k):
            print(reserve_usual_line(st, k, label))
    if not mode:
        print(T("打开 / 关掉：codex-pool reserve-usual claude|codex on|off",
                "Turn it on / off: codex-pool reserve-usual claude|codex on|off"))


def cmd_lang(a):
    global UI_LANG
    with locked_state() as st:
        if a.mode == "auto":
            st.pop("lang", None)
        elif a.mode:
            st["lang"] = a.mode
        pinned = st.get("lang")
    UI_LANG = detect_lang()
    name = T("中文", "English")
    if _lang_code(os.environ.get("CODEX_POOL_LANG")):
        print(T(f"输出语言：{name}（由环境变量 CODEX_POOL_LANG 决定）",
                f"Output language: {name} (set by the CODEX_POOL_LANG environment variable)"))
    elif pinned:
        print(T(f"输出语言：{name}（已固定；codex-pool lang auto 改回跟随系统）",
                f"Output language: {name} (pinned; `codex-pool lang auto` follows the system again)"))
    else:
        print(T(f"输出语言：跟随系统，现在是{name}（codex-pool lang zh / en 可以固定）",
                f"Output language: follows the system, currently {name} (pin it with `codex-pool lang zh` / `en`)"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=T("把几个 Codex / Claude Code 账号缝成一个池子。每个功能都可以单独用。",
                                               "Stitch several Codex / Claude Code accounts into one pool. "
                                               "Every feature can be used on its own."))
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("add", help=T("添加 / 修改一个席位（默认 Codex，加 --claude 是 Claude Code）",
                                     "add or update a seat (Codex, or Claude Code with --claude)"))
    p.add_argument("name")
    p.add_argument("--claude", action="store_true", help=T("这是 Claude Code 席位", "this is a Claude Code seat"))
    p.add_argument("--home", help=T("用这个配置目录；写 default 表示你平时的登录（~/.codex 或 ~/.claude）",
                                    "use this config directory; `default` = your usual login (~/.codex or ~/.claude)"))
    p.add_argument("--pool", action=argparse.BooleanOptionalAction, default=None,
                   help=T("让任务调度用这个席位（默认开）", "route tasks to this seat (default: on)"))
    p.add_argument("--prime", action=argparse.BooleanOptionalAction, default=None,
                   help=T("给这个席位提前开始倒计时（默认开）", "start this seat's 5-hour windows early (default: on)"))
    p.add_argument("--reserve", action=argparse.BooleanOptionalAction, default=None,
                   help=T(f"备用席位，护住它的 5 小时窗口（比如你在 App 里要用的号；默认关）：照样按额度平衡，分数 "
                          f"×{RESERVE_FACTOR:g}；5 小时窗口剩不到 {RESERVE_KEEP_5H}%% 时留给你，同类的其它席位都用不了才用它",
                          f"reserve seat that guards its 5-hour window (e.g. the account you use in an app; default: "
                          f"off): it joins the balancing at ×{RESERVE_FACTOR:g}, and while that window has under "
                          f"{RESERVE_KEEP_5H}%% left it's kept for you, used only when no other seat of its kind is "
                          f"available"))
    p.add_argument("--no-share", action="store_true",
                   help=T("不用符号链接共用你 ~/.claude 或 ~/.codex 里的 CLAUDE.md / AGENTS.md、settings.json、skills 等",
                          "don't link CLAUDE.md / AGENTS.md, settings.json, skills etc. from your ~/.claude or ~/.codex"))
    p.set_defaults(fn=cmd_add)

    p = sub.add_parser("remove", help=T("从池子里去掉一个席位", "remove a seat from the pool"))
    p.add_argument("name")
    p.add_argument("--delete-login", action="store_true",
                   help=T("顺便删掉它的登录和目录（你自己的目录不会删）",
                          "also delete its login and directory (never touches your own directories)"))
    p.set_defaults(fn=cmd_remove)

    sub.add_parser("claude", help=T("在额度最多的 Claude 席位上启动 Claude Code（后面的参数原样交给 claude；"
                                    "-c 会在别的号上接着聊）",
                                    "start Claude Code on the Claude seat with the most quota (args go to claude; "
                                    "-c continues the last conversation, even on another seat)"))

    p = sub.add_parser("init", help=T("一次添加几个 Codex 席位（顺序就是优先级）",
                                      "add several Codex seats at once (order = priority)"))
    p.add_argument("seats", nargs="+")
    p.add_argument("--config-from", help=T("拿这个 config.toml 当所有席位的共用配置",
                                           "use this config.toml as the config shared by all seats"))
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("login", help=T("给一个席位登录", "log a seat in"))
    p.add_argument("seat")
    p.add_argument("--device-auth", action="store_true", help=T("Codex 席位：设备码登录，适合多账号 / 远程机器",
                                                                "Codex seats: device-code login (handy for many "
                                                                "accounts / remote machines)"))
    p.add_argument("--open-browser", action="store_true",
                   help=T("Claude 席位：照旧让浏览器自己打开（默认不打开：登录链接放进剪贴板，粘贴到无痕窗口里登录）",
                          "Claude seats: let the browser open by itself, as before (default: it doesn't; the login "
                          "link goes to your clipboard for a private window)"))
    p.set_defaults(fn=cmd_login)

    p = sub.add_parser("status", help=T("查看席位状态", "show seat status"))
    p.add_argument("--check", action="store_true", help=T("顺便用 codex login status / claude auth status 校验",
                                                          "also verify with codex login status / claude auth status"))
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("limits", help=T("向后端查询每个席位的真实用量，并据此校正冷却",
                                        "read each seat's real usage from the backend and fix up cooldowns"))
    p.add_argument("seats", nargs="*")
    p.add_argument("--no-sync", action="store_true", help=T("只看，不改冷却状态", "just show; don't touch cooldowns"))
    p.set_defaults(fn=cmd_limits)

    p = sub.add_parser("prime", help=T("给 5 小时窗口还没开始计时的席位发一个极小任务，让它开始倒计时",
                                       "start idle 5-hour windows with a tiny request"))
    p.add_argument("seats", nargs="*")
    p.add_argument("--force", action="store_true", help=T("窗口已在计时也照样发（用来测一次花多少）",
                                                          "send even if the window is already running (to measure the cost)"))
    p.add_argument("--dry-run", action="store_true", help=T("只判断，不发任务", "decide only; don't send anything"))
    p.add_argument("--effort", default="low", help=T("推理强度（默认 low）", "reasoning effort (default: low)"))
    p.add_argument("--model", help=T("Codex 用的模型（默认用配置里的）", "Codex model (default: from your config)"))
    p.add_argument("--auto", action="store_true",
                   help=T("定时任务用：夜间静默时段不跑，已知还在计时的目标不联网直接跳过",
                          "for the scheduled job: nothing during quiet hours; targets known to be running "
                          "are skipped without touching the network"))
    p.add_argument("--quiet-hours", default="22-6", help=T("--auto 时的静默时段（默认 22-6，写 none 关掉）",
                                                           "quiet hours for --auto (default 22-6; none to disable)"))
    p.add_argument("--no-claude", action="store_true", help=T("跳过 Claude 席位", "skip Claude seats"))
    p.add_argument("--claude-model", default="haiku", help=T("ping Claude 用的模型（默认 haiku）",
                                                             "model for pinging Claude (default: haiku)"))
    p.set_defaults(fn=cmd_prime)

    p = sub.add_parser("strategy", help=T("查看 / 设置选席位的规则", "show / set the seat selection rule"))
    p.add_argument("mode", nargs="?", choices=["balance", "order"])
    p.set_defaults(fn=cmd_strategy)

    p = sub.add_parser(
        "reserve-usual",
        help=T("备用跟随你平时的登录：和它同一个账号的席位自动当备用（默认关）",
               "reserve follows your usual login: the seat on its account is kept in reserve (default: off)"),
        description=T("打开后，这一类里和你平时的登录（~/.claude.json 或 ~/.codex/auth.json）是同一个账号的席位，"
                      f"自动当备用席位，和 add --reserve 一样护住它的 5 小时窗口：照样按额度平衡，分数 ×{RESERVE_FACTOR:g}；"
                      f"5 小时窗口剩不到 {RESERVE_KEEP_5H}% 时留给你，同类的其它席位都用不了才派任务给它。"
                      "每个命令都会重新看一眼你平时的登录，"
                      "所以它换了账号（比如你在 App 里切了号），备用也跟着换，不用再运行别的命令。"
                      "手动设的 --reserve 照样有效。不带参数：看两种席位的设置。",
                      "When on, any seat of that kind on the same account as your usual login (~/.claude.json or "
                      "~/.codex/auth.json) counts as a reserve seat and, like add --reserve, guards its 5-hour "
                      f"window: it joins the balancing at ×{RESERVE_FACTOR:g}, and while that window has under "
                      f"{RESERVE_KEEP_5H}% left it gets tasks only when no other seat of its kind is available. "
                      "Every command reads your usual login afresh, so when it switches accounts "
                      "(say, you switch accounts in an app), the reserve follows with no other command. Seats you "
                      "marked --reserve stay reserve. No arguments: show the setting for both kinds."))
    p.add_argument("kind", nargs="?", metavar="claude|codex",
                   help=T("哪一种席位；不写就两种都看", "which kind of seat; leave it out to see both"))
    p.add_argument("mode", nargs="?", metavar="on|off",
                   help=T("on 打开，off 关掉；不写就只看", "on or off; leave it out to just look"))
    p.set_defaults(fn=cmd_reserve_usual)

    p = sub.add_parser(
        "fallback",
        help=T("模型一直满时，把任务交给另一家接着做（默认开：Codex ↔ Claude）",
               "when a model stays at capacity, hand the task to the other provider (default: on, Codex <-> Claude)"),
        description=T("服务商那边模型满了（Codex 的 \"Selected model is at capacity\"、Claude 的 529 Overloaded）不是"
                      "账号额度的问题：不冷却、不换席位，在同一个席位、同一个模型上隔 30、60、90、120 秒重试（有会话就 "
                      "resume 同一个会话）。约 5 分钟后还满，就交给另一家接着做：Codex 的任务交给 Claude 席位（opus），"
                      "Claude 的任务（包括 delegate）交给 Codex 席位。跨公司接不上同一段会话，接手方只拿到一份精简的"
                      "交接说明：原任务、最后一条助手消息、当前目录和 git 状态。Claude 接手时只有 Read / Grep / Glob，"
                      "可写任务另给 Edit / Write（acceptEdits，限工作目录和 --add-dir）。禁用 Bash 和钩子，"
                      "验证命令写进报告，由调用方运行。原任务开了实时联网搜索才给联网工具。"
                      "每家最多接一次；接手方也满就隔 30、60 秒重试，再满就失败。"
                      "只重试、不交接的任务：JSON 事件流、固定输出格式、Codex 的 --worktree / --remote、"
                      "Claude 的 --worktree、--restricted、--settings、--agent、--max-turns、--max-budget-usd。"
                      "CODEX_POOL_NO_FALLBACK=1 临时关掉，CODEX_POOL_BUSY_WAITS 改重试间隔。不带参数：看两家的设置。",
                      "A model at capacity (Codex: \"Selected model is at capacity\"; Claude: 529 Overloaded) is the "
                      "provider being busy, not the seat's quota: no cooldown, no seat switch. The same seat retries "
                      "the same model after 30, 60, 90 and 120 s, resuming the same session. Still busy after about 5 "
                      "minutes, the task goes to the other provider: a Codex task to a Claude seat (opus), a Claude "
                      "task (delegate included) to a Codex seat. A session can't cross providers, so the receiver gets "
                      "a short handoff note: the original task, the last assistant message, the folder and its git "
                      "state. Claude receivers get Read / Grep / Glob. Writable tasks also get Edit / Write with "
                      "acceptEdits, limited to the cwd and --add-dir paths. Bash and hooks are disabled. The receiver "
                      "lists checks for the caller to run. Web tools require live web search in the source task. Each "
                      "provider gets a task at most once. A busy receiver retries twice (after 30 and 60 s), then "
                      "gives up. These tasks only retry: JSON event streams, fixed output schemas, Codex --worktree / "
                      "--remote, and Claude --worktree, --restricted, --settings, --agent, --max-turns or "
                      "--max-budget-usd. "
                      "CODEX_POOL_NO_FALLBACK=1 turns it off for one command; CODEX_POOL_BUSY_WAITS changes the waits. "
                      "No arguments: show both providers."))
    p.add_argument("kind", nargs="?", metavar="codex|claude",
                   help=T("哪一家的任务；不写就两家都看", "whose tasks; leave it out to see both"))
    p.add_argument("mode", nargs="?", metavar="on|off|ORDER",
                   help=T("on 打开（交给其它每一家），off 关掉（只重试），或者写交给哪几家（逗号隔开）；不写就只看",
                          "on (hand to every other provider), off (retry only), or the providers to hand to, "
                          "comma-separated; leave it out to just look"))
    p.set_defaults(fn=cmd_fallback)

    p = sub.add_parser("lang", help=T("查看 / 设置输出语言（默认跟随系统）", "show / set the output language (default: follow the system)"))
    p.add_argument("mode", nargs="?", choices=["auto", "zh", "en"])
    p.set_defaults(fn=cmd_lang)

    p = sub.add_parser("reset", help=T("清除冷却/禁用", "clear cooldown / disabled flags"))
    p.add_argument("seats", nargs="*")
    p.set_defaults(fn=cmd_reset)

    p = sub.add_parser("run", help=T("跑任务；-- 后面的参数原样交给 codex exec（或 claude -p）",
                                     "run a task; anything after -- goes to codex exec (or claude -p) as-is"))
    p.add_argument("prompt", nargs="?", help=T("任务内容；写 - 表示从 stdin 读", "the task; - reads it from stdin"))
    p.add_argument("--prompt-file")
    p.add_argument("--claude", action="store_true", help=T("交给 Claude 席位跑（claude -p）",
                                                           "run it on the Claude seats (claude -p)"))
    p.add_argument("--wait", action="store_true", help=T("全部冷却时睡到最早恢复的席位，而不是退出",
                                                         "when every seat is cooling, wait for the first one instead of exiting"))
    p.add_argument("--raw", action="store_true", help=T("把事件原样输出到 stdout（codex 的 JSONL / claude 的 stream-json）",
                                                        "print raw events to stdout (codex JSONL / claude stream-json)"))
    p.add_argument("--verbose", action="store_true", help=T("显示 codex 的 stderr 日志", "show codex's stderr log"))
    p.add_argument("--limit-cooldown", type=int, default=3600, help=T("用量上限且解析不到恢复时间时的冷却秒数",
                                                                      "cooldown (s) after a usage limit with no reset time"))
    p.add_argument("--rate-cooldown", type=int, default=120, help=T("429 限流的冷却秒数", "cooldown (s) after a 429"))
    p.add_argument("--max-attempts", type=int, default=0, help=T("最多尝试几次（默认 3×席位数）",
                                                                 "max attempts (default: 3 × number of seats)"))
    p.add_argument("--resume-prompt", default=DEFAULT_RESUME_PROMPT)
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser(
        "delegate",
        help=T("Claude 会话把一个大任务交给另一个 Claude 席位，只拿回一份短报告",
               "hand a big task from a Claude session to another Claude seat; get back only a short report"),
        description=T("在另一个 Claude 席位上把任务做完，stdout 只有最后的短报告和一行汇总（完整过程写进 "
                      "$CODEX_POOL_ROOT/delegate-logs/），当前会话的额度和上下文几乎不花。选席位、撞线换号和 "
                      "run --claude 一样。默认 --permission-mode acceptEdits，Bash 不用确认就能跑（好跑测试和构建），"
                      "但 git push / commit / tag、gh、sudo、rm -rf、npm publish 这类发布或发消息的命令一律拒绝，"
                      "也不加载 MCP。被委派的一方不能再委派（它带着 CODEX_POOL_DELEGATE=1，再调 delegate 会以退出码 3 "
                      "拒绝）。退出码就是这个任务自己的（成功是 0）。大任务要跑一阵子，从 Claude 会话里调用时放到后台跑；"
                      "会话 ID 一开始就打在 stderr 上，万一被打断（Ctrl-C 或 SIGTERM，退出码 130），用 --resume 接着做。",
                      "Runs the task on another Claude seat. stdout gets only its short final report and one summary "
                      "line (the full run goes to $CODEX_POOL_ROOT/delegate-logs/), so the calling session spends "
                      "almost no quota or context on it. Seat choice and failover work as in run --claude. Defaults: "
                      "--permission-mode acceptEdits, and Bash runs without asking (for tests and builds), except "
                      "that git push / commit / tag, gh, sudo, rm -rf, npm publish and other publishing or messaging "
                      "commands are always denied; no MCP servers are loaded. A delegate can't delegate again (it "
                      "runs with CODEX_POOL_DELEGATE=1, and delegate then refuses with exit code 3). The exit code is "
                      "the delegate's own (0 on success). A big task takes a while, so from a Claude session run it in "
                      "the background; the session id goes to stderr as soon as it starts, and if it's interrupted "
                      "(Ctrl-C or SIGTERM, exit code 130), --resume picks it up again."))
    p.add_argument("brief", nargs="?", help=T("任务说明；写 - 表示从 stdin 读", "the brief; - reads it from stdin"))
    p.add_argument("--brief-file", metavar=T("文件", "FILE"), help=T("从文件读任务说明", "read the brief from a file"))
    p.add_argument("--seat", metavar=T("名字", "NAME"),
                   help=T("就在这个 Claude 席位上开始（撞线后照常换号）", "start on this Claude seat (a limit still moves it on)"))
    p.add_argument("--model", help=T("模型（默认 $CODEX_POOL_DELEGATE_MODEL，没设就是 opus）",
                                     "model (default: $CODEX_POOL_DELEGATE_MODEL, else opus)"))
    p.add_argument("--effort", choices=DELEGATE_EFFORTS,
                   help=T("推理强度（默认 $CODEX_POOL_DELEGATE_EFFORT，没设就是 max）",
                          "reasoning effort (default: $CODEX_POOL_DELEGATE_EFFORT, else max)"))
    p.add_argument("--allow-git", action="store_true",
                   help=T("允许 git commit / git tag（git push 和 gh 照样拒绝）", "allow git commit / git tag (git push and gh "
                                                                          "stay denied)"))
    p.add_argument("--add-dir", action="append", metavar=T("目录", "DIR"),
                   help=T("再给它一个能用的目录（原样交给 claude，可以写多次）",
                          "one more directory it may use (passed to claude; repeatable)"))
    p.add_argument("--resume", metavar="ID", help=T("接着一个 delegate 会话做后续要求（尽量回到它原来的席位）",
                                                    "continue a delegate session with a follow-up brief (on its seat "
                                                    "when possible)"))
    p.add_argument("--review", action="store_true",
                   help=T("做完后在另一个席位上复查这次的改动，只修明显的 bug（默认不复查）",
                          "afterwards, review the changes on a different seat and fix only clear bugs (default: off)"))
    p.set_defaults(fn=cmd_delegate)

    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["shim"]:
        return shim_main(argv[1:]) or 0
    if argv[:1] == ["claude-shim"]:
        return claude_shim_main(argv[1:]) or 0
    if argv[:1] == ["claude"]:  # 后面的参数全是 claude 的，不让 argparse 碰
        return claude_launch(argv[1:]) or 0
    codex_args = []
    if "--" in argv:  # `--` 之后的全部原样交给 codex exec
        i = argv.index("--")
        argv, codex_args = argv[:i], argv[i + 1:]
    a = ap.parse_args(argv)
    a.codex_args = codex_args
    try:
        return a.fn(a) or 0
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
