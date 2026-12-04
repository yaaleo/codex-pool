#!/usr/bin/env python3
"""codex-pool: stitch several Codex seats (each with its own CODEX_HOME) into one pool.

  python3 codex_pool.py init seat1 seat2 seat3        create seats
  python3 codex_pool.py login seat1 [--device-auth]   log a seat in
  python3 codex_pool.py status [--check]              accounts / cooldowns / disabled seats
  python3 codex_pool.py limits                        read real usage from the backend, fix up cooldowns
  python3 codex_pool.py run "task" [-- codex exec args]  run a task, switching seats on usage limits
  python3 codex_pool.py prime [seat...|claude] [--dry-run]
                                                     start idle 5-hour windows with a tiny request
                                                     (Codex: free quota query first; Claude: from the last known reset)
  python3 codex_pool.py reset [seat...]               clear cooldown / disabled flags
  python3 codex_pool.py strategy [balance|order]      seat selection rule (default: balance)
  python3 codex_pool.py lang [auto|zh|en]             output language (default: follow the system)
  python3 codex_pool.py shim <codex args>             stand in for codex: exec / review go through the pool,
                                                     everything else passes through untouched
                                                     (~/.local/bin/codex calls this; CODEX_POOL_BYPASS=1 bypasses it)

Scheduling (balance, the default): among seats that aren't cooling down, prefer the highest
"weekly % left / hours until the weekly reset", so quota that would expire unused goes first and
the seats drain together. Seats nearly out of their 5-hour window go last; resume prefers the seat
that owns the session (warm cache). Quota is re-read at most every 10 minutes (the query is free).
(order: always the first available seat, in init order.)
Usage limit / 429 -> that seat cools down and the task resumes on the next seat;
401 / expired login -> the seat is disabled until you log in again.

Environment: CODEX_POOL_ROOT (default ~/.codex-pool), CODEX_BIN (path to the real codex),
CODEX_POOL_LANG (zh / en, overrides `lang`).
"""
import argparse
import base64
import contextlib
import datetime as dt
import fcntl
import json
import os
import plistlib
import queue
import re
import select
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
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

EXIT_ALL_COOLING = 75  # EX_TEMPFAIL：所有席位都在冷却
MIN_COOLDOWN = 60
RESET_MARGIN = 30
DEFAULT_RESUME_PROMPT = T(
    "上一轮因为账号用量限制被中断了。请检查当前工作区状态，从中断的地方继续完成原任务，不要重复已完成的步骤。",
    "The previous turn was interrupted by an account usage limit. Check the current state of the workspace and "
    "continue the original task from where it stopped. Don't repeat steps that are already done.",
)

# 额度是按成员算的（实测同一工作空间的两个成员用量各自独立），所以只冷却撞线的那个席位
LIMIT_RE = re.compile(
    r"usage limit|usage_limit|out of credits|credits?_depleted|refill|purchase more credits|quota", re.I
)
RATE_RE = re.compile(r"\b429\b|too many requests|rate.?limit", re.I)
AUTH_RE = re.compile(
    r"\b401\b|unauthorized|refresh.?token|log ?in again|sign in again|not logged in|re-?authenticat|token (has )?expired",
    re.I,
)


def log(msg):
    print(f"[pool {time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def fmt_ts(ts):
    return dt.datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


SHIM_MARKER = b"codex-pool-shim"


def _is_shim(path):
    try:
        with open(path, "rb") as f:
            return SHIM_MARKER in f.read(4096)
    except OSError:
        return False


def codex_bin():
    """真正的 codex（跳过我们自己放在 PATH 上的 codex 包装）。"""
    b = os.environ.get("CODEX_BIN")
    if not b:
        for d in os.environ.get("PATH", "").split(os.pathsep):
            c = os.path.join(d, "codex")
            if os.path.isfile(c) and os.access(c, os.X_OK) and not _is_shim(c):
                b = c
                break
    if not b and os.path.exists(APP_BUNDLED_CODEX):
        b = APP_BUNDLED_CODEX
    if not b:
        sys.exit(T("找不到 codex。装一下 `npm i -g @openai/codex`，或设 CODEX_BIN=/path/to/codex",
                   "codex not found. Install it with `npm i -g @openai/codex`, or set CODEX_BIN=/path/to/codex"))
    return b


def seat_home(name):
    return SEATS_DIR / name


def seat_env(name):
    env = os.environ.copy()
    env["CODEX_HOME"] = str(seat_home(name))
    # 环境里的 API key 会盖过席位自己的 ChatGPT 登录，去掉
    for k in ("OPENAI_API_KEY", "CODEX_API_KEY"):
        env.pop(k, None)
    return env


# ---------------- 状态文件（带文件锁，可多个任务并发跑） ----------------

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
        yield st
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, indent=2, ensure_ascii=False))
        os.replace(tmp, STATE_FILE)


def logged_in(name):
    return (seat_home(name) / "auth.json").exists()


def usable(st, name):
    return logged_in(name) and not st["seats"].get(name, {}).get("disabled")


LIMITS_TTL = 600   # 额度快照多久刷新一次（查询免费，约 1-2 秒）
STICKY = 0.85      # 上一个任务用的席位，分数不比最好的差 15% 以上就接着用（少来回切换，缓存更热）
LOW_5H = 15        # 5 小时窗口剩不到这么多 %，往后放（快撞线了，免得跑一半被迫换席位）
LOW_WEEK = 5       # 每周剩不到这么多 %，resume 也不回原席位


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


def pick_seat(st, now, preferred=None):
    ready = [n for n in st["order"] if usable(st, n) and st["seats"].get(n, {}).get("cooldown_until", 0) <= now]
    if not ready:
        return None
    if preferred in ready and not seat_low(st, preferred, now):
        return preferred  # resume：回到会话原来的席位
    if st.get("strategy", "balance") == "order":
        return ready[0]
    scores = {n: seat_score(st, n, now) for n in ready}
    best = max(ready, key=lambda n: scores[n])  # 分数一样时按 init 顺序
    last = st.get("last_seat")
    if last in ready and last != best and scores[last] >= STICKY * scores[best]:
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


def refresh_limits_if_stale():
    with locked_state() as st:
        if st.get("strategy", "balance") != "balance":
            return
        now = time.time()
        stale = [n for n in st["order"] if usable(st, n) and now - max(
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


def earliest_ready(st):
    ts = [st["seats"].get(n, {}).get("cooldown_until", 0) for n in st["order"] if usable(st, n)]
    return min(ts) if ts else None


# ---------------- 限流识别 & 解析恢复时间 ----------------

def classify(msg):
    if not msg:
        return "other"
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
    return sorted(p.name for p in SEATS_DIR.iterdir() if p.is_dir()) if SEATS_DIR.is_dir() else []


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
    try:
        p = subprocess.Popen([codex_bin(), "app-server"], env=seat_env(name), stdin=subprocess.PIPE,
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


def cmd_limits(a):
    with locked_state() as st:
        names = a.seats or list(st["order"])
    results = {}
    threads = [threading.Thread(target=lambda n=n: results.__setitem__(n, read_rate_limits(n)))
               for n in names if logged_in(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    remember_limits(results)

    now = time.time()
    with locked_state() as st:
        for name in names:
            if not logged_in(name):
                print(f"{name:8s} {T('未登录', 'not logged in')}")
                continue
            res = results.get(name)
            if not res:
                print(f"{name:8s} {T('查询失败（网络或登录问题）', 'query failed (network or login problem)')}")
                continue
            snap = res.get("rateLimits") or {}
            can_use, reset = limits_verdict(res)
            hit = snap.get('rateLimitReachedType') or '?'
            verdict = T("可用", "available") if can_use else T(f"已撞上限（{hit}）", f"limit reached ({hit})")
            ww = 22 if UI_LANG == "zh" else 28
            print(f"{name:8s} {T('5小时', '5h')} {fmt_window(snap.get('primary')):{ww}s} "
                  f"{T('每周', 'week')} {fmt_window(snap.get('secondary')):{ww}s} "
                  f"{T('空间额度', 'credits')} {fmt_credits(snap.get('credits')):4s} → {verdict}")
            if a.no_sync:
                continue
            s = st["seats"].setdefault(name, {})
            if can_use is False and reset:
                s["cooldown_until"] = reset + RESET_MARGIN
                s["last_error"] = f"rateLimits: {snap.get('rateLimitReachedType')}"
                print(f"{'':8s} └ {T('冷却设为到', 'cooling down until')} {fmt_ts(s['cooldown_until'])}")
            elif can_use and s.get("cooldown_until", 0) > now:
                s.pop("cooldown_until", None)
                s.pop("last_error", None)
                print(f"{'':8s} └ {T('后端显示可用，已解除冷却', 'backend says available, cooldown cleared')}")
    with locked_state() as st:
        now = time.time()
        strat = st.get("strategy", "balance")
        ready = [n for n in st["order"] if usable(st, n) and st["seats"].get(n, {}).get("cooldown_until", 0) <= now]
        if strat == "balance" and ready:
            print(T("优先级（每周剩余% ÷ 离每周重置的小时数，越大越先用）：",
                    "Priority (weekly % left ÷ hours to the weekly reset, highest first): ") +
                  "  ".join(f"{n} {seat_score(st, n, now):.2f}" for n in sorted(ready, key=lambda n: -seat_score(st, n, now))))
        nxt = pick_seat(st, now)
        print(T(f"新任务会先用：{nxt or '（没有可用席位）'}", f"Next task goes to: {nxt or '(no seat available)'}")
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


PRIME_STATE = ROOT / "prime_state.json"  # 每个目标下次什么时候再看：{"seat1": {"next_check": epoch, "note": "..."}}
CLAUDE = "claude"  # 命令行 Claude 当成一个特殊目标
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
    b = os.environ.get("CLAUDE_BIN")
    if b:
        return b
    for c in (shutil.which("claude"), str(Path.home() / ".local/bin/claude")):
        if c and os.access(c, os.X_OK):
            return c
    base = Path.home() / "Library/Application Support/Claude/claude-code"  # Claude App 自带的那份
    found = sorted(base.glob("*/*/claude.app/Contents/MacOS/claude"),
                   key=lambda p: [int(x) if x.isdigit() else 0 for x in p.relative_to(base).parts[0].split(".")])
    return str(found[-1]) if found else None


def claude_env():
    env = os.environ.copy()
    # 只用命令行自己的订阅登录：别让 API key 计费，也别被外层 Claude 会话的环境带偏
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDECODE",
              "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(k, None)
    env["DISABLE_AUTOUPDATER"] = "1"
    return env


def claude_logged_in():
    b = claude_bin()
    if not b:
        return False
    try:
        p = subprocess.run([b, "auth", "status"], env=claude_env(), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=30)
        return bool(json.loads(p.stdout).get("loggedIn"))
    except Exception:
        return False


def _epoch(v):
    if isinstance(v, str):
        with contextlib.suppress(ValueError):
            return dt.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
        return None
    if isinstance(v, (int, float)):
        return v / 1000 if v > 1e12 else v
    return None


def ping_claude(model):
    """发一句极短的话（换掉默认系统提示、不带工具）。返回 (成功?, 说明, 5小时窗口重置时间 or None)。"""
    workdir = ROOT / "prime-workdir"
    workdir.mkdir(parents=True, exist_ok=True)
    cmd = [claude_bin(), "-p", "--output-format", "stream-json", "--verbose", "--model", model,
           "--system-prompt", "Reply with exactly: OK", "--tools", "", "--no-session-persistence",
           "--disable-slash-commands", "--strict-mcp-config", "--setting-sources", "", "OK?"]
    try:
        p = subprocess.run(cmd, env=claude_env(), cwd=workdir, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=120)
        out, err, rc = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired:
        return False, T("超时", "timed out"), None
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
        return True, info, reset
    why = (result or {}).get("result") or (err.strip().splitlines() or [T(f"claude 退出码 {rc}", f"claude exit code {rc}")])[-1]
    return False, str(why)[:300], reset


# ---- 主流程 ----

def prime_codex(names, ps, a, start):
    now = time.time()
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


def prime_claude(ps, a):
    now = time.time()
    if not claude_bin() or not claude_logged_in():
        plog("claude: " + T("命令行 Claude 没登录（运行 `claude auth login`），6 小时后再看",
                            "Claude CLI not logged in (run `claude auth login`); checking again in 6 hours"))
        schedule(ps, CLAUDE, now + 6 * 3600, T("未登录", "not logged in"))
        return 0
    if a.dry_run:
        plog("claude: " + T("到时间了 → （dry-run，不发）", "due → (dry run, not sending)"))
        return 0
    ok, info, reset = ping_claude(a.claude_model)
    if not ok:
        plog("claude: " + T("失败：", "failed: ") + info)
        schedule(ps, CLAUDE, (reset or now + RETRY_LATER) + RESET_SLACK, T("失败：", "failed: ") + info[:80])
        return 1
    if reset:
        fresh = abs(reset - (now + 5 * 3600)) < 300
        plog("claude: " + T(f"已发送：{info}；5小时窗口{'刚启动' if fresh else '本来就在计时'}，{fmt_ts(reset)} 重置",
                            f"sent: {info}; 5h window {'just started' if fresh else 'was already running'}, "
                            f"resets {fmt_ts(reset)}"))
        schedule(ps, CLAUDE, reset + RESET_SLACK, T("刚启动", "just started") if fresh else T("窗口在计时", "window running"))
    else:
        plog("claude: " + T(f"已发送：{info}；但没拿到重置时间，1 小时后再看",
                            f"sent: {info}; but got no reset time, checking again in 1 hour"))
        schedule(ps, CLAUDE, now + 3600, T("没拿到重置时间", "no reset time"))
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


def prime_round(a, want, codex_all, auto):
    """处理此刻已经到期的目标。返回 (退出码, 最新的计划)。"""
    with prime_lock():
        ps = load_prime_state()
        now = time.time()

        def due(n):  # Codex 查询不花 token，手动运行时总是现查；Claude 没法白查，只按记下的重置时间来
            if a.force or (n != CLAUDE and not auto):
                return True
            return ps.get(n, {}).get("next_check", 0) <= now

        codex_due = [n for n in codex_all if due(n)]
        claude_due = CLAUDE in want and due(CLAUDE)
        if not auto:
            for n in [n for n in codex_all if n not in codex_due] + ([CLAUDE] if CLAUDE in want and not claude_due else []):
                e = ps.get(n, {})
                plog(f"{n}: " + T(f"{e.get('note', '')}，{fmt_ts(e['next_check'])} 再看",
                                  f"{e.get('note', '')}; next check {fmt_ts(e['next_check'])}"))
        rc = 0
        if codex_due or claude_due:
            t0 = time.time()
            with stay_awake(), ThreadPoolExecutor(max_workers=2) as ex:  # Codex 和 Claude 同时进行
                futs = ([ex.submit(prime_codex, codex_due, ps, a, t0)] if codex_due else []) + \
                       ([ex.submit(prime_claude, ps, a)] if claude_due else [])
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
        order = list(st["order"])
        disabled = {n for n, s in st["seats"].items() if s.get("disabled")}
    want = a.seats or (order + ([] if a.no_claude else [CLAUDE]))
    codex_all = [n for n in want if n != CLAUDE and logged_in(n) and n not in disabled]
    if not a.auto:
        return prime_round(a, want, codex_all, auto=False)[0]

    # 定时任务：先处理已到期的；下次定时检查之前还会到期的，等到那一刻再处理
    start = time.time()
    with contextlib.suppress(OSError):
        (ROOT / "prime_last_run").write_text(time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
    rc = 0
    for _ in range(30):  # 保险：一次最多处理 30 轮
        r, ps = prime_round(a, want, codex_all, auto=True)
        rc |= r
        # 包括刚才那一轮进行期间到期的（next_check 已经过了的会立刻再来一轮）
        pending = [ps[n]["next_check"] for n in codex_all + [CLAUDE]
                   if n in want and n in ps and ps[n].get("next_check", 0) <= start + LOOKAHEAD]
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


def run_codex(cmd, env, raw, verbose, final_only=False):
    """final_only：中间的 agent 消息打到 stderr，只把最后一条留给调用方打到 stdout（和 codex exec 的习惯一致）。"""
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


def opt_value(opts, *names):
    for i, o in enumerate(opts):
        if o in names and i + 1 < len(opts):
            return opts[i + 1]
        for n in names:
            if n.startswith("--") and o.startswith(n + "="):
                return o.split("=", 1)[1]
    return None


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
             limit_cooldown=3600, rate_cooldown=120, max_attempts=0, resume_prompt=DEFAULT_RESUME_PROMPT):
    """调度核心。opts：codex exec 的选项；prompt：新任务；sub：子命令（resume/fork/review 及其参数），二选一。"""
    codex = codex_bin()
    can_resume = not (sub and sub[0] == "review")  # review 是一次性的，换席位直接重跑
    thread_id = None      # 中断时要接着跑的会话
    thread_home = None    # 最新版会话文件所在的席位目录
    restarted = False
    attempts = 0
    preferred = None
    if sub and sub[0] in ("resume", "fork"):
        tid = sub_thread_id(sub, opts)
        preferred = owner_seat(tid) if tid else None
    refresh_limits_if_stale()

    while True:
        with locked_state() as st:
            if not st["order"]:
                sys.exit(T("池子是空的，先 init 再 login", "The pool is empty: run init, then login"))
            limit = max_attempts or 3 * len(st["order"])
            now = time.time()
            seat = pick_seat(st, now, preferred)
            ready = earliest_ready(st)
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

        if resuming:
            tail = ["resume", thread_id, resume_prompt]
            log(T(f"→ {seat}：resume 会话 {thread_id[:8]}…", f"→ {seat}: resuming session {thread_id[:8]}…"))
        elif sub:
            tail = prepare_sub(sub, home, opts)
            log(T(f"→ {seat}：codex exec {sub[0]}", f"→ {seat}: codex exec {sub[0]}"))
        else:
            tail = ["--", prompt] if prompt.startswith("-") else [prompt]
            log(T(f"→ {seat}：开始任务", f"→ {seat}: starting task"))

        cmd = [codex, "exec", "--json", *opts, *tail]
        res = run_codex(cmd, seat_env(seat), raw, verbose, final_only)
        if res["thread_id"]:
            thread_id, thread_home = res["thread_id"], home

        if res["rc"] == 0 and not res["failed"]:
            with locked_state() as st:
                s = st["seats"].setdefault(seat, {})
                s["last_ok"] = time.time()
                s.pop("last_error", None)
            if final_only and res["last_message"]:
                print(res["last_message"], flush=True)
            log(T(f"✓ 完成（席位 {seat}，会话 {thread_id}）", f"✓ done (seat {seat}, session {thread_id})"))
            return 0

        msg = res["failed"] or res["last_error"] or res["stderr"] or f"exit {res['rc']}"
        kind = classify(msg)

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

        if resuming and not restarted:
            restarted = True
            thread_id = None
            log(T(f"resume 失败（{msg[:160]}），在 {seat} 上从头重跑一次",
                  f"resume failed ({msg[:160]}); starting over once on {seat}"))
            attempts -= 1
            continue

        if final_only and res["last_message"]:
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
    return run_pool(strip_flag(a.codex_args, "--json"), prompt=prompt, raw=a.raw, wait=a.wait,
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

    opts, prompt, sub = split_exec_args(rest)
    raw = "--json" in opts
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


# ---------------- 管理命令 ----------------

def read_identity(name):
    p = seat_home(name) / "auth.json"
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


def cmd_init(a):
    SEATS_DIR.mkdir(parents=True, exist_ok=True)
    SHARED_DIR.mkdir(parents=True, exist_ok=True)
    shared_cfg = SHARED_DIR / "config.toml"
    if a.config_from:
        shutil.copy2(Path(a.config_from).expanduser(), shared_cfg)
    elif not shared_cfg.exists():
        shared_cfg.write_text(T("# 所有席位共用的 codex 配置（model、sandbox 等）\n",
                                "# Codex config shared by all seats (model, sandbox, ...)\n"))
    with locked_state() as st:
        for name in a.seats:
            if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
                sys.exit(T(f"席位名只能用字母数字 . _ -：{name}", f"Seat names may only use letters, digits, . _ -: {name}"))
            home = seat_home(name)
            home.mkdir(parents=True, exist_ok=True)
            link = home / "config.toml"
            if not link.exists() and not link.is_symlink():
                link.symlink_to(shared_cfg)
            if name not in st["order"]:
                st["order"].append(name)
            st["seats"].setdefault(name, {})
        order = list(st["order"])
    print(T(f"池子在 {ROOT}，席位顺序：{' → '.join(order)}", f"Pool at {ROOT}, seat order: {' → '.join(order)}"))
    print(T("下一步给每个席位登录，例如：", "Next, log each seat in, e.g.:"))
    for n in a.seats:
        print(f"  python3 {sys.argv[0]} login {n}")


def cmd_login(a):
    home = seat_home(a.seat)
    if not home.is_dir():
        sys.exit(T(f"没有席位 {a.seat}，先 init {a.seat}", f"No seat named {a.seat}; run init {a.seat} first"))
    if a.device_auth:
        print(T("用设备码登录：把打印出的链接复制到【无痕窗口】，登录这个席位对应的账号。",
                "Device-code login: open the printed link in a private window and sign in with this seat's account."))
    else:
        print(T("会弹浏览器授权。注意浏览器里当前登录的 ChatGPT 账号就是会被绑定的账号，\n"
                "多账号时建议把授权链接复制到无痕窗口打开，或者用 --device-auth。",
                "A browser window opens for authorization. Whichever ChatGPT account is signed in there\n"
                "is the one this seat gets. With several accounts, open the link in a private window or use --device-auth."))
    rc = subprocess.call([codex_bin(), "login", *(["--device-auth"] if a.device_auth else [])],
                         env=seat_env(a.seat))
    ident = read_identity(a.seat)
    if ident:
        print(T(f"{a.seat} 现在登录的是：{ident.get('email')}（{ident.get('plan')}）",
                f"{a.seat} is now logged in as {ident.get('email')} ({ident.get('plan')})"))
        with locked_state() as st:
            s = st["seats"].setdefault(a.seat, {})
            s.pop("disabled", None)
            s.pop("cooldown_until", None)
    return rc


def cmd_status(a):
    with locked_state() as st:
        order, seats = list(st["order"]), dict(st["seats"])
    if not order:
        print(T("池子是空的，先 init", "The pool is empty: run init first"))
        return
    now = time.time()
    seen = {}
    for name in order:
        s = seats.get(name, {})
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
        print(f"{name:10s} {state:{24 if UI_LANG == 'zh' else 26}s} {who}")
        if s.get("last_error") and not ok:
            print(f"{'':10s} └ {s['last_error'][:140]}")
        if a.check:
            out = subprocess.run([codex_bin(), "login", "status"], env=seat_env(name),
                                 capture_output=True, text=True)
            print(f"{'':10s} └ codex login status: {(out.stdout or out.stderr).strip()[:120]}")
        if ident and ident.get("email"):
            seen.setdefault(ident["email"], []).append(name)
    for email, names in seen.items():
        if len(names) > 1:
            print(T(f"⚠ {', '.join(names)} 登录的是同一个账号 {email}，它们共享同一份额度，等于没加席位",
                    f"⚠ {', '.join(names)} are logged into the same account {email}; they share one quota, "
                    f"so the extra seat adds nothing"))


def cmd_reset(a):
    with locked_state() as st:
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
           "order": T("order：按 init 的顺序，永远先用第一个可用的",
                      "order: init order, always the first available seat")}[cur])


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
    ap = argparse.ArgumentParser(description=T("把多个 Codex 席位缝成一个池子", "Stitch several Codex seats into one pool"))
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help=T("创建席位（顺序就是优先级）", "create seats (order = priority)"))
    p.add_argument("seats", nargs="+")
    p.add_argument("--config-from", help=T("拿这个 config.toml 当所有席位的共用配置",
                                           "use this config.toml as the config shared by all seats"))
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("login", help=T("给一个席位登录", "log a seat in"))
    p.add_argument("seat")
    p.add_argument("--device-auth", action="store_true", help=T("设备码登录，适合多账号/远程机器",
                                                                "device-code login (handy for many accounts / remote machines)"))
    p.set_defaults(fn=cmd_login)

    p = sub.add_parser("status", help=T("查看席位状态", "show seat status"))
    p.add_argument("--check", action="store_true", help=T("顺便跑 codex login status 校验",
                                                          "also verify with codex login status"))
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
    p.add_argument("--no-claude", action="store_true", help=T("不管命令行 Claude", "leave the Claude CLI alone"))
    p.add_argument("--claude-model", default="haiku", help=T("ping Claude 用的模型（默认 haiku）",
                                                             "model for pinging Claude (default: haiku)"))
    p.set_defaults(fn=cmd_prime)

    p = sub.add_parser("strategy", help=T("查看 / 设置选席位的规则", "show / set the seat selection rule"))
    p.add_argument("mode", nargs="?", choices=["balance", "order"])
    p.set_defaults(fn=cmd_strategy)

    p = sub.add_parser("lang", help=T("查看 / 设置输出语言（默认跟随系统）", "show / set the output language (default: follow the system)"))
    p.add_argument("mode", nargs="?", choices=["auto", "zh", "en"])
    p.set_defaults(fn=cmd_lang)

    p = sub.add_parser("reset", help=T("清除冷却/禁用", "clear cooldown / disabled flags"))
    p.add_argument("seats", nargs="*")
    p.set_defaults(fn=cmd_reset)

    p = sub.add_parser("run", help=T("跑任务；-- 后面的参数原样交给 codex exec",
                                     "run a task; anything after -- goes to codex exec as-is"))
    p.add_argument("prompt", nargs="?", help=T("任务内容；写 - 表示从 stdin 读", "the task; - reads it from stdin"))
    p.add_argument("--prompt-file")
    p.add_argument("--wait", action="store_true", help=T("全部冷却时睡到最早恢复的席位，而不是退出",
                                                         "when every seat is cooling, wait for the first one instead of exiting"))
    p.add_argument("--raw", action="store_true", help=T("把 codex 的 JSONL 事件原样输出到 stdout",
                                                        "print codex's raw JSONL events to stdout"))
    p.add_argument("--verbose", action="store_true", help=T("显示 codex 的 stderr 日志", "show codex's stderr log"))
    p.add_argument("--limit-cooldown", type=int, default=3600, help=T("用量上限且解析不到恢复时间时的冷却秒数",
                                                                      "cooldown (s) after a usage limit with no reset time"))
    p.add_argument("--rate-cooldown", type=int, default=120, help=T("429 限流的冷却秒数", "cooldown (s) after a 429"))
    p.add_argument("--max-attempts", type=int, default=0, help=T("最多尝试几次（默认 3×席位数）",
                                                                 "max attempts (default: 3 × number of seats)"))
    p.add_argument("--resume-prompt", default=DEFAULT_RESUME_PROMPT)
    p.set_defaults(fn=cmd_run)

    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["shim"]:
        return shim_main(argv[1:]) or 0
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
