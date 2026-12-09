<div align="center">

# 🧵 codex-pool

**把几个 Codex 和 Claude Code 账号缝成一个池子。**
撞到额度自动换号、接着跑；用不完会作废的额度先用；合上盖子也能准点"预热" 5 小时窗口。

![Python](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)
![macOS](https://img.shields.io/badge/macOS-launchd-000000?logo=apple&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)
![License](https://img.shields.io/badge/license-MIT-blue)

[English](README.md) · **简体中文**

</div>

---

## 😩 痛点

Codex 和 Claude Code 订阅的额度都是**按账号**算的：每个账号有一个滚动的 5 小时窗口，外加一个每周上限。手上有好几个账号时，经常是这样：

- 任务跑到一半撞线 → 手动切账号 → 把任务重新讲一遍
- 总是先用第一个号，它先被用空，别的号却闲着
- 5 小时窗口从**第一次使用**才开始倒计时：早上 10 点开工，要到下午 3 点才刷新

codex-pool 把这三件事都自动化了，Codex 和 Claude Code 账号想加几个加几个。名字里虽然只有 codex，Claude Code 一样是正式支持的。

## 🧩 只用你需要的

每个功能都能单独用；你现在已经登录的账号也可以直接当席位（`--home default`），什么都不用搬。只想提前开始 5 小时倒计时？只想把几个 Codex 号合起来？只想把几个 Claude 号缝在一起？到[快速开始](#-快速开始)里挑一种用法就行。

## 📖 名词解释

| 说法 | 意思 |
|---|---|
| **席位**（seat） | 一个账号（Codex 或 Claude Code），有自己的登录目录：默认是 `~/.codex-pool/seats/名字`；用 `--home default` 就是你平时的 `~/.codex` / `~/.claude`；也可以用 `--home 路径` 自己指定。 |
| **你平时的登录**（usual login） | 平常直接运行 `codex` / `claude` 时用的登录：`~/.codex`，以及 `~/.claude`（Claude Code 把这个账号记在 `~/.claude.json` 里）。用 `--home default` 加的席位就是你平时的登录本身：它此刻登着哪个账号，这个席位就是哪个账号。 |
| **替身命令**（shim） | 放在 `PATH` 里、排在真命令前面的一个小小的 `codex` / `claude`。它把 `codex exec` / `codex review` / `claude -p` 交给池子，其他用法原样转给真正的命令行。 |
| **预热（提前开始倒计时）**（prime） | 给还没开始计时的 5 小时窗口发一个极小的请求，让它现在就开始倒计时，也就能更早刷新。 |
| **冷却**（cooldown） | 席位撞线后先歇着，直到它的重置时间（429 限流只歇 2 分钟）。`codex-pool reset` 可以手动清掉。 |
| **备用席位**（reserve seat） | 池子会省着用它 5 小时窗口的席位：照样参加按额度平衡，只是分数打五折；5 小时窗口剩不到 50% 时就留给你，同类的其它席位都用不了才用它。可以是你用 `--reserve` 设的；也可以打开 `codex-pool reserve-usual`，让和你平时的登录同一个账号的那个席位自动当备用。适合你在 Claude 或 ChatGPT App 里也要用的那个号。 |
| **被委派的一方**（delegate） | 另一个 Claude 会话用 `codex-pool delegate` 把任务交过来、在某个 Claude 席位上干活的那一方；交回去的只有一份短报告。 |

## ✨ 它能做什么

| 功能 | 说明 |
|---|---|
| 🔁 **自动换号，接着跑** | 撞到用量上限，这个席位就冷却到**真实**的重置时间（429 限流只冷却 2 分钟）。会话记录搬到下一个席位，用 `resume` 接着跑，不用从头再来（`codex review` 则是直接重跑一遍）。`codex exec` / `codex review` 和 `claude -p` 都支持。 |
| 🚦 **模型满了？先等，再换一家** | "Selected model is at capacity"、Claude 的 529 Overloaded 不是你的额度用完了，所以不冷却任何席位：同一个席位重试约 5 分钟，resume 同一个会话。还满？Codex 的任务交给 Claude 席位，Claude 的任务交给 Codex 席位，只带一份精简的交接说明，权限只会更严（[详见](#-模型满了先重试再交给另一家)）。 |
| 💬 **交互式 Claude Code** | `codex-pool claude` 在额度最宽裕的 Claude 账号上启动 Claude Code。聊到一半撞线了？退出，运行 `codex-pool claude -c`，**同一段对话**就在另一个账号上接着聊。 |
| ⚖️ **按额度平衡** | 每个席位的分数 = 每周剩余% ÷ 离每周重置还有几小时。**用不完就会作废的额度先用**，几个号一起往下走，不会出现一个号先被用空的情况。 |
| 🛟 **给 App 留一个号** | 你在 Claude 或 ChatGPT App 里也要用的那个号，可以设成备用席位（`--reserve`）：池子照样会趁它的每周额度过期前用一些，只是没有别的席位那么积极；5 小时窗口剩不到 50% 时，除非同类的其它席位都用不了，池子就不碰它，你在 App 里还有余量可用。也可以让备用跟随你平时的登录（`codex-pool reserve-usual claude on`）：哪个席位和你平时的登录是同一个账号，哪个就自动当备用，切换账号后也跟着换。 |
| 📨 **大任务交出去做** | 在 Claude 会话里（比如桌面 App），`codex-pool delegate "任务说明"` 让另一个 Claude 席位把活干完（撞线照样换号），只打印它的短报告，发起的那个会话几乎不花额度。`git push` 这类发布命令一律拒绝。 |
| 🪄 **对你和 AI 都透明** | 装上替身命令后，`codex exec` / `codex review` 和 `claude -p` 自动走池子，其他用法（交互界面、`login`、`mcp`……）原样交给真正的命令行。调用它们的脚本和 AI 也会自动用上池子。 |
| ⏰ **提前开始倒计时** | 给 5 小时窗口还没开始计时的席位发一个极小的请求（`Reply with exactly: OK`），让倒计时开始。Codex 席位会先**免费**查一下额度，已经在计时的窗口绝不打扰；Claude 没有免费的查询接口，所以要等它上一个已知的窗口结束了，才去 ping 一下。 |
| 🌙 **合上盖子也准点** | 装上可选的定时唤醒后，合着盖子的 Mac 也会在每天 6:00、12:00、17:00 醒来：屏幕不亮，大约醒 45 秒，干完活再睡回去。22:00 到 6:00 定时预热暂停。 |
| 🪶 **很轻** | 没有常驻进程，纯 Python 标准库，零依赖。没到期时每 10 分钟只"看一眼表"：0.07 秒，不联网。 |

## 🧠 工作原理

任务走替身命令时：

```mermaid
flowchart TD
    A["codex exec / claude -p 任务"] --> S{"替身命令挑额度<br/>最宽裕的席位"}
    S --> P["席位 A 跑任务"]
    P -->|"完成"| D["你拿到最终回复"]
    P -->|"撞到上限 / 429"| C["席位 A 冷却到<br/>真实重置时间<br/>（429 限流：2 分钟）"]
    C -->|"会话记录复制过去，resume"| Q["席位 B 把任务跑完"]
    Q --> D
    P -->|"模型满了"| B["席位 A 重试约 5 分钟，<br/>同一个会话"]
    B -->|"还满"| H["另一家的席位接着做<br/>（Codex ↔ Claude）"]
    H --> D
```

定时预热任务：

```mermaid
flowchart TD
    T["6:00–22:00 每 10 分钟一次<br/>（合盖时只在 6、12、17 点唤醒时）"] --> R{"有席位到期了吗？"}
    R -->|"没有：0.07 秒，不联网"| Z["等下一次"]
    R -->|"Codex 席位"| Q{"免费查额度：<br/>窗口在计时吗？"}
    R -->|"Claude 席位"| P["发一个极小的请求：<br/>闲着的窗口开始倒计时"]
    Q -->|"没在计时"| P
    Q -->|"在计时"| N["记下重置时间，<br/>重置后马上再看"]
    P --> N
```

## 🚀 快速开始

**需要：** macOS 或 Linux、Python 3.9+（路径是 `/usr/bin/python3`；macOS 装了 Command Line Tools 就有，`git` 也离不开它）、`~/.local/bin` 在 `PATH` 里，再加上你要组池的命令行工具：[Codex CLI](https://github.com/openai/codex)（`npm i -g @openai/codex`，或者 ChatGPT 桌面 App 里自带的那份）和 / 或 [Claude Code](https://docs.claude.com/en/docs/claude-code)（或者 Claude 桌面 App 里自带的那份）。定时预热和合盖唤醒只支持 macOS（Linux 上的替代办法见[常见问题](#-常见问题)）。

**1. 拿到代码**

```bash
git clone https://github.com/yaaleo/codex-pool.git && cd codex-pool
```

**2. 挑一种用法。** 每种用法都能单独用，也可以随意组合。席位名字（`main`、`codex2`……）随你起；同一行 `add` 运行两次也没关系，只是把这个席位更新一下。

### ⏰ A. 只要提前开始 5 小时倒计时，账号就用你现在登录的

```bash
sh install.sh --prime                         # 每 10 分钟看一眼（macOS launchd）
codex-pool add main --home default            # 你现在的 Codex 登录（~/.codex）
codex-pool add me --claude --home default     # 你现在的 Claude Code 登录（~/.claude）
codex-pool prime --dry-run                    # 看看它现在会做什么
```

只用其中一个工具的话，留下对应的那一行就行。之后在 6:00 到 22:00 之间、Mac 醒着的时候，这些账号的 5 小时窗口只要没在计时，codex-pool 就给它发一个极小的请求，让倒计时开始。可选：想合着盖子也准点，就运行 `sudo sh wake/install.sh`，它会在每天 6:00、12:00、17:00 唤醒 Mac。排唤醒需要 root 权限，所以会要你输入密码（[详细说明](#-预热和定时唤醒)）。

### 🔁 B. 几个 Codex 账号合成一个 `codex exec`

```bash
sh install.sh --shim                  # 之后 codex exec / codex review 自动走池子
codex-pool add main --home default    # 你已经登录的 Codex，原样拿来用
codex-pool add codex2                 # 每多一个账号就加一个席位（各有自己的 CODEX_HOME）
codex-pool login codex2               # 给这个席位登录它自己的账号
```

每多一个账号，就把最后两行再做一遍。浏览器里登着哪个账号，席位就绑定哪个，所以要在无痕窗口里登录（[怎么做](#-给席位登录)）。之后照常用 `codex exec "…"`：每个任务都会派给额度最宽裕的席位，撞线了就换到下一个席位接着跑。新的 Codex 席位一开始就带着你 `~/.codex/config.toml` 里的设置（[席位共用哪些配置](#-席位和你平时的配置共用什么)）。

### 🤝 C. 几个 Claude Code 账号缝在一起

```bash
sh install.sh --claude-shim                   # 之后 claude -p 自动走池子
codex-pool add me --claude --home default     # 你已经登录的 Claude，原样拿来用
codex-pool add claude2 --claude               # 每多一个账号就加一个席位（各有自己的 CLAUDE_CONFIG_DIR）
codex-pool login claude2                      # 不会弹浏览器：把它给的登录链接粘贴到无痕窗口里
```

每多一个账号，就把最后两行再做一遍（[登录注意事项](#-给席位登录)）。之后：
- 用 `codex-pool claude` 代替 `claude`：Claude Code 会在额度最宽裕的账号上打开；
- 聊到一半撞线了？退出，再运行 `codex-pool claude -c`：同一段对话在另一个账号上接着聊；
- `claude -p "…"`（脚本、AI 调用）撞线时会自己换号；
- 在 Claude 会话里，`codex-pool delegate "…"` 把大任务交给另一个账号去做，只拿回一份短报告（[详见](#-从-claude-会话委派任务)）。

### 🧵 D. 全都要

```bash
sh install.sh --shim --claude-shim --prime    # 两个替身命令 + 定时预热
sudo sh wake/install.sh                       # 合盖时 6:00、12:00、17:00 定时唤醒（会要求输入密码）
codex-pool add main --home default            # 你平时的 Codex 登录
codex-pool add me --claude --home default     # 你平时的 Claude 登录
codex-pool add codex2 && codex-pool login codex2              # 再加一个 Codex 账号
codex-pool add claude2 --claude && codex-pool login claude2   # 再加一个 Claude 账号
```

只有 `wake/` 里的两个脚本要 `sudo`；`install.sh` 和所有 `codex-pool` 命令都用你自己的身份运行，别加 `sudo`。

两种席位都不限个数。每个席位还能单独关掉某些功能：`--no-pool`（任务永远不派给它）、`--no-prime`（永远不预热它），或者 `--reserve`（省着用它的 5 小时窗口，详见下面的「选席位」）。比如 `me` 这个号你在 Claude App 里也要用，就运行 `codex-pool add me --reserve`。想改回来：`--pool`、`--prime`、`--no-reserve`。

> 🔀 **你会在 Claude 或 ChatGPT App 里切换账号？** 那就给每个账号单独加一个席位，别用 `--home default`。`--home default` 的席位就是你平时的登录本身，你平时的登录换了账号，它也跟着换：可能变成另一个已经有席位的账号的重复席位，原来那个账号反而从池子里掉了出去。改成让池子自动把你平时的登录所在的那个账号当备用：
>
> ```bash
> codex-pool remove me                    # 只删掉池子里的记录，你平时的登录不会被登出
> codex-pool add claude1 --claude         # 还没有席位的账号，各加一个席位，
> codex-pool login claude1                # 在无痕窗口里登录
> codex-pool reserve-usual claude on      # Codex 席位：codex-pool reserve-usual codex on
> ```
>
> 之后，和你平时的登录同一个账号的那个席位会自动当备用；你再切换账号，备用也跟着换，不用运行任何命令。`codex-pool status` 会告诉你现在是哪个席位。

**3. 确认它在工作**

```bash
codex-pool status    # 每个席位、登录的账号、能不能用
codex-pool limits    # 每个席位的额度，以及下一个任务派给谁
```

- **替身命令**：如果 `install.sh` 打印了一行 `export PATH=…`，先把它加进 shell 配置文件（比如 `~/.zshrc`）。然后新开一个终端（或运行 `hash -r`），运行 `type -a codex` / `type -a claude`：排在第一个的应该是替身命令（`~/.local/bin/…` 或 `~/.codex-pool/bin/…`），你真正的命令行工具排在它后面。走池子的任务会在 stderr 打印 `[pool …]` 开头的几行，告诉你是哪个席位跑的。
- **预热**：`cat ~/.codex-pool/prime_last_run` 能看到定时任务上一次是几点跑的（6:00 到 22:00 之间、Mac 醒着时每 10 分钟一次），`~/.codex-pool/prime.log` 记着它做了什么。`launchctl print gui/$(id -u)/com.codexpool.prime` 能看到这个定时任务本身。
- **定时唤醒**：`pmset -g sched | grep codex-pool` 列出已经排好的唤醒。想试一次，就运行 `sudo sh wake/install.sh test 14:30:30`，时间写今天稍后的某一刻，像正式的唤醒那样刚过一个整 10 分钟（并且不在 22:00–6:00 之间）。合上盖子，过了那个时间几分钟再打开，`prime_last_run` 里应该就是那个时间。
- 装定时任务或定时唤醒时，macOS 会弹出一条关于后台项目的通知（英文系统里叫 "Background Items Added"），这是正常的。

> 🌐 输出语言跟随系统（中文或英文）。想固定的话：`codex-pool lang zh` 或 `codex-pool lang en`，也可以设环境变量 `CODEX_POOL_LANG`。

> ⬆️ **升级？** 先 `git pull`，再带上你用的选项重新运行一次 `sh install.sh`（比如 `sh install.sh --shim --prime`；带上 `--prime`，定时任务才会记下你现在的 `PATH`）。席位和登录都原样保留。已有的席位各运行一次 `codex-pool add 名字`，就会补上[现在共用的那些配置](#-席位和你平时的配置共用什么)的链接；Codex 共用的 `config.toml` 不会重新复制，想用上你自己的设置，就运行 `cp ~/.codex/config.toml ~/.codex-pool/shared/config.toml`。1.x 的状态文件会在下次运行时自动升级：原来的 Codex 席位原样保留；如果命令行 Claude 已经登录，它会变成一个叫 `claude` 的席位（你平时的登录），预热照常进行。

## 🔑 给席位登录

每个席位应该是不同的账号。登录时浏览器里登着哪个账号，席位就绑定哪个，所以要在**无痕窗口**里登录。

- **Claude 席位**：`codex-pool login 名字` 不会让浏览器自己打开。你平时用的浏览器多半登着主账号，在那里点一下"授权"，这个席位就绑到主账号上了。所以登录链接会复制到剪贴板（macOS 用 `pbcopy`；Linux 上 Wayland 用 `wl-copy`、X11 用 `xclip`，装了就用），并完整地打印在终端里。然后：
  1. 先关掉所有无痕窗口：Chrome 的无痕窗口共用一个登录状态，旧窗口里可能还登着别的号。
  2. 新开一个无痕窗口（Chrome：Cmd+Shift+N）。
  3. 粘贴链接，登录这个席位要用的账号。
  4. 如果网页上显示一串代码，把它粘贴回终端。

  想让浏览器自己打开，就加 `--open-browser`；用你平时登录的席位（`--home default`）默认就是这样。
- **Codex 席位**：`codex login` 会打开你的默认浏览器。别在那里登录，把它打印出来的链接复制到无痕窗口里；或者用 `codex-pool login 名字 --device-auth`，凭一次性代码登录，在远程机器上也能用。`--device-auth` 只对 Codex 席位有效。
- **检查**：`codex-pool status` 会列出每个席位背后的账号。同一类的两个席位登了同一个账号时，`login` 当场就会提醒，`status` 也会一直提醒：一个账号只有一份额度。
- **给席位换个账号**：重新登录一次就行。旧账号留下的额度缓存、冷却状态和最近的报错都会清掉，这个席位的预热安排也会清掉，下一轮预热会重新检查它。

## 📟 命令一览

| 命令 | 作用 |
|---|---|
| `codex-pool add 名字 [--claude] [--home 路径\|default] [--no-share]` | 添加席位：默认是 Codex，加 `--claude` 是 Claude Code。`--home default` 用你已有的登录（`~/.codex` / `~/.claude`）；`--home 路径` 用你自己的某个目录。`--no-share` 不把你的配置链接进去（见[共用什么](#-席位和你平时的配置共用什么)） |
| `codex-pool add 名字 [--no-pool] [--no-prime] [--reserve]` | 席位的开关，新的、已有的席位都能用（改已有的席位不用再写 `--claude`）。改回来用 `--pool`、`--prime`、`--no-reserve` |
| `codex-pool init 名字… [--config-from 文件]` | 快捷方式：一次添加几个 Codex 席位。`--config-from` 把这个文件当作所有 Codex 席位共用的 `config.toml` |
| `codex-pool login 名字 [--device-auth] [--open-browser]` | 给席位登录（[注意事项](#-给席位登录)）。`--device-auth`：Codex 席位凭一次性代码登录。`--open-browser`：Claude 席位让浏览器自己打开 |
| `codex-pool remove 名字 [--delete-login]` | 从池子里去掉一个席位。`--delete-login` 连它的目录一起删（Claude 席位会先登出），但用 `--home` 指定的你自己的目录绝不会删 |
| `codex-pool status [--check]` | 账号、冷却、禁用和备用状态；同一个账号登了两个席位会提醒。打开了 `reserve-usual` 的话，还会说你平时的登录现在是哪个账号。`--check` 再用 `codex login status` / `claude auth status` 核对一遍 |
| `codex-pool limits [名字…] [--no-sync]` | 各席位额度，以及下一个任务给谁。Codex：从后端实时读取（免费，不会让窗口开始计时），并据此校正冷却状态（`--no-sync` 只看不改）；Claude：最近一次的快照 |
| `codex-pool claude [--seat 名字] [claude 参数]` | 在额度最宽裕的 Claude 席位上启动 Claude Code（`--seat` 自己指定）。`-c` / `-r 会话ID` 会把对话从它所在的席位带过来 |
| `codex-pool run [--claude] [--wait] "任务" [-- 额外参数]` | 不装替身命令时，直接在池子上跑一个任务（任务写 `-` 表示从 stdin 读） |
| `codex-pool delegate [--review] [--resume 会话ID] [--seat 名字] "任务说明"` | 在 Claude 会话里用：另一个 Claude 席位把任务做完，只交回一份短报告（[详见](#-从-claude-会话委派任务)）。它改文件、跑 Bash 都不问你，但发布类命令（`git push`、`gh`……）一律拒绝 |
| `codex-pool prime [名字…] [--dry-run] [--force] [--no-claude]` | 马上预热还没开始计时的 5 小时窗口。`--dry-run` 只说会做什么；`--force` 窗口已经在计时也照样发 |
| `codex-pool strategy [balance\|order]` | 选席位的规则：按额度平衡（默认）/ 按添加顺序 |
| `codex-pool reserve-usual [claude\|codex] [on\|off]` | 备用跟随你平时的登录：对某一类席位打开后，这一类里和你平时的登录同一个账号的席位自动当备用（详见下面的「选席位」）。默认关。不写 `on` / `off` 就只看：开没开、你平时的登录是哪个账号、哪个席位因此当备用 |
| `codex-pool fallback [codex\|claude] [on\|off\|顺序]` | 模型一直满时，任务交不交给另一家（[详见](#-模型满了先重试再交给另一家)）。默认开；`off` 让这一家的任务只重试；也可以写交给哪几家（逗号隔开）。不写 `on` / `off` 就只看设置 |
| `codex-pool lang [auto\|zh\|en]` | 输出语言：跟随系统（默认），或固定中文 / 英文 |
| `codex-pool reset [名字…]` | 清除冷却 / 禁用标记 |

`codex-pool --help` 列出所有命令，每个命令也都有自己的 `--help`（比如 `codex-pool login --help`）。`codex-pool claude` 后面的参数全部交给 Claude Code，所以 `codex-pool claude --help` 显示的是 Claude Code 自己的帮助。

**退出码 `75`** 表示这一类席位都在冷却。运行 `codex-pool limits` 能看到最早哪个席位、几点恢复；用 `codex-pool run --wait …` 的话，它会一直等到那时再跑，而不是直接退出。

| `sh install.sh …` | 装上 |
|---|---|
| *（不带参数）* | `codex-pool` 命令（`~/.local/bin/codex-pool`；程序本身复制到 `~/.codex-pool`） |
| `--shim` | `codex exec` / `codex review` 走池子 |
| `--claude-shim` | `claude -p` 走池子；交互式 `claude` 和它的子命令不受影响 |
| `--prime` | 每 10 分钟定时预热（macOS launchd；22:00–6:00 静默） |
| `--claude` | 一个普通的 `claude` 命令，用 Claude 桌面 App 自带的那份（macOS） |

选项可以一起写（`sh install.sh --shim --claude-shim --prime`），重复运行也没问题。替身命令装在 `~/.local/bin`；如果那里已经有你自己的 `codex` / `claude`，就改装到 `~/.codex-pool/bin`，安装脚本会打印一行 `export PATH="…/.codex-pool/bin:$PATH"`，把它加进你的 shell 配置文件（比如 `~/.zshrc`）就行。合盖唤醒要另外装：`sudo sh wake/install.sh`。

| 环境变量 | 作用 |
|---|---|
| `CODEX_POOL_ROOT` | 席位、状态和日志放在哪（默认 `~/.codex-pool`）。要改的话，写进 shell 配置文件，并且在运行 `install.sh` 之前就设好 |
| `CODEX_BIN` | 真正的 `codex`。默认：`PATH` 里第一个不是替身命令的 `codex`，找不到再用 ChatGPT App 里自带的那份 |
| `CLAUDE_BIN` | 真正的 `claude`。默认：`PATH`（或 `~/.local/bin`）里第一个不是替身命令的 `claude`，找不到再用 Claude App 里自带的那份 |
| `CODEX_POOL_LANG` | `zh` 或 `en`：指定输出语言 |
| `CODEX_POOL_BYPASS` | `1`：替身命令把一切原样交给真正的命令行（比如 `CODEX_POOL_BYPASS=1 codex exec …`） |
| `CODEX_POOL_NO_CLIPBOARD` | `1`：Claude 登录时不碰剪贴板（链接照样打印出来） |
| `CODEX_POOL_DELEGATE_MODEL` / `CODEX_POOL_DELEGATE_EFFORT` | `delegate` 默认用的模型和推理强度（不设就是 `opus` / `max`）；每次可以用 `--model` / `--effort` 覆盖 |
| `CODEX_POOL_DELEGATE` | 被委派的 Claude 会话带着它（`=1`）；设了它，`codex-pool delegate` 拒绝运行 |
| `CODEX_POOL_BUSY_WAITS` | 模型满了时，每次重试前等几秒，逗号隔开（默认 `30,60,90,120`） |
| `CODEX_POOL_NO_FALLBACK` | `1`：模型一直满也只重试，不交给另一家 |
| `CODEX_POOL_FALLBACK_CLAUDE_MODEL` | Claude 席位接手 Codex 任务时用的模型（默认 `opus`） |
| `CODEX_POOL_HANDOFF` | 接力过来的任务（和它起的命令）带着它；这样的任务不会再往下交 |

定时任务不会读你的 shell 配置文件：`sh install.sh --prime` 会替它记下你的 `PATH` 和 `CODEX_POOL_ROOT`；运行时设了 `CODEX_BIN` / `CLAUDE_BIN` 的话，也会一起记下。

## ⚖️ 选席位：用不完就作废的先用

```
分数 = 每周剩余% ÷ 离每周重置还有几小时
```

| 席位 | 每周剩余 | 离重置 | 分数 | |
|---|---|---|---|---|
| A | 60% | 1 天 | **2.50** | ← 先用：明天就重置，不用就浪费了 |
| B | 90% | 6 天 | 0.62 | |
| C | 30% | 6 天 | 0.21 | 留着 |

几条附加规则：
- 5 小时窗口剩不到 15% 的往后放，免得任务跑到一半被迫换号；
- 分数只差一点时，接着用上一个席位，不来回切换，缓存更热；
- `resume` 优先回到会话原来的席位，除非那个席位快见底了（5 小时窗口不到 15%，或者每周不到 5%）；
- `codex-pool strategy order` 不看分数，改成按添加顺序用第一个能用的席位，备用席位排在其它席位后面；
- 冷却：撞到用量上限，席位歇到真实的重置时间。报错里没写时间的，Codex 席位会去问后端，问不到就歇 1 小时；Claude 席位没法问，直接歇 1 小时（`run --limit-cooldown`）。429 限流歇 2 分钟（`run --rate-cooldown`）。登录失效的席位会被禁用，重新登录后恢复；
- Codex 额度最多每 10 分钟重新查一次（查询免费，约 1 秒）。Claude 没有免费的查询接口，它的额度快照来自每次预热、每个走池子的任务，以及交互式会话撞线时 Claude Code 写进会话记录的准确恢复时间。

### 🛟 备用席位：省着用 5 小时窗口

备用席位的每周额度一样会过期作废，所以它照样参加按额度平衡，只是分数打五折：

```
备用席位的分数 = 每周剩余% ÷ 离每周重置还有几小时 × 0.5
```

它护的是 5 小时窗口，也就是你自己用这个号时最先感觉到的那部分。最近一次知道的 5 小时窗口剩不到 50% 时，这个席位就**留给你**：只有同类的其它席位都用不了（冷却中、被禁用、没登录）时才派任务给它，放在它上面的会话，接着跑时会搬到别的席位。还没有读数的窗口当作够用，过了重置时间的当作满的。举个例子，R 是备用席位，A 就是上表里的 A：

| 席位 | 每周剩余 | 离重置 | 5 小时剩余 | 分数 | |
|---|---|---|---|---|---|
| R | 90% | 3 小时 | 80% | 30 × 0.5 = **15.00** | ← 先用：这周的额度大半眼看就要作废 |
| A | 60% | 1 天 | 70% | 2.50 | |

R 的 5 小时窗口降到 50% 以下后，任务改派给 A，直到 R 的窗口重置。`limits` 的优先级那一行会写出打折后的分数 `R 15.00（备用 ×0.5）`；R 留给你的时候则显示 `Claude 备用席位 R 留给你：5小时剩 40% < 50%`。备用席位和其他席位一样预热。

**备用可以跟随你平时的登录。** 运行 `codex-pool reserve-usual claude on`（或 `codex`）之后，进池子的席位里，和你平时的登录同一个账号的也算备用席位，你用 `--reserve` 设的照样算。比的是邮箱，从 `~/.claude.json` / `~/.codex/auth.json` 读，读法和 `--home default` 的席位一样，所以这种席位总能对上；没登录、或者读不出邮箱的登录，谁都对不上。每个命令都会重新读一次你平时的登录，所以你切换账号后，备用会自动换到对得上的那个席位。`status` 会把这些席位标成 `备用（跟随你平时的登录）`，并多打一行，说明你平时的登录是哪个账号、哪个席位因此当备用。

## 🧳 席位和你平时的配置共用什么

每个席位的登录、历史和会话都是自己的，但会沿用你平时的配置，所以走池子的 `codex` / `claude` 用起来和你自己的一样。

**Codex 席位**
- 放在 `~/.codex-pool/seats` 里的 Codex 席位共用一份 `config.toml`：`~/.codex-pool/shared/config.toml`。加第一个这样的席位时，它从你的 `~/.codex/config.toml` 复制过来，模型、MCP 服务器这些设置都会带上。它是一份副本：以后想改池子的设置，就改这份共用的（或者用 `codex-pool init … --config-from 文件` 整个换掉）。
- `AGENTS.md`、`AGENTS.override.md`、`prompts/`、`skills/`、`rules/` 用符号链接指向 `~/.codex`：改一处，每个席位都生效。

**Claude Code 席位**
- `CLAUDE.md`、`settings.json`、`keybindings.json`、`agents/`、`commands/`、`skills/`、`output-styles/`、`plugins/` 用符号链接指向 `~/.claude`。
- **MCP 服务器不共用。** Claude Code 把它们和账号信息一起存在每个配置目录自己的 `.claude.json` 里。要给某个席位加：`CLAUDE_CONFIG_DIR=~/.codex-pool/seats/名字 claude mcp add --scope user …`；或者写进项目的 `.mcp.json`，每个席位都会读。（`codex-pool claude mcp …` 用的是你平时的登录，不是某个席位。）

**两种席位都一样**
- 只链接运行 `add` 时已经存在的东西。之后新建了？再运行一次 `codex-pool add 名字`，就会补上链接。
- `--no-share` 什么都不链接（Codex 席位照样用共用的 `config.toml`）。
- 用你自己目录的席位（`--home 路径` 或 `--home default`）一律原样不动。

## 🤝 Claude Code 席位的细节

- **登录各自独立，配置共用。** 每个 Claude 席位是一个独立的 `CLAUDE_CONFIG_DIR`（登录、历史、会话都分开），你的配置按[上面说的](#-席位和你平时的配置共用什么)链接进来，所以每个席位用起来都和你平时的 Claude Code 一样。
- **`claude -p` 任务中途换号。** 撞到用量上限时，会话记录复制到下一个席位，用 `--resume` 接着跑。text、`json`、`stream-json` 三种输出都支持；用 `stream-json` 时能看到每一次尝试的事件，最后只有一个 `result`。加了 `--no-session-persistence` 就没有会话记录可搬，任务会在下一个席位上从头再跑。
- **交互式会话在重新启动时换号。** 交互界面是你在用的，codex-pool 绝不在聊天中途插手。某个号用完了，就退出，运行 `codex-pool claude -c`：它会从会话记录里读到撞线信息，让那个席位冷却，然后在下一个账号上接着这段对话。
- **替身命令很保守。** 只有文字输入的 `claude -p` 会走池子。交互式 `claude`、子命令、`--help`，以及没法重放的 `--input-format stream-json`，都原样交给真正的命令行。

## 📨 从 Claude 会话委派任务

Claude 会话每回一句话都要把整段对话重读一遍，所以在一段长对话里做一个大任务，额度花得很快，花的还是这个会话所在的账号（常常就是你在 App 里用的那个号）。`codex-pool delegate` 让这个会话把任务交给另一个 Claude 席位去做，自己只拿回一份短报告：

```bash
codex-pool delegate "给 src/parser.py 加上输入校验，并补上测试"
codex-pool delegate --brief-file brief.md     # 任务说明很长时（或者：codex-pool delegate - < brief.md）
codex-pool delegate --review "把手写的 CSV 解析换成 csv 模块"
codex-pool delegate --resume 3f2c9a1e-… "README 也更新一下"
```

- **选席位和普通的池子任务一样：** 按额度平衡、照顾备用席位，撞线了就把会话搬到下一个席位接着做。`--seat 名字` 指定从哪个席位开始。
- **stdout 只有它最后的报告**：最多 25 行，分成 *Result*（done / partial / failed）、*Changes*、*Checks*、*Open issues* 四段；然后是一行汇总，再往下是它被拒的权限（如果有）：

  ```
  [delegate] 席位 claude2 · 6.4 分钟 · 31 轮 · 折合 API 价 $2.87 · 日志 ~/.codex-pool/delegate-logs/20261205-141502-claude2.jsonl · 会话 3f2c9a1e-… · 接着做：codex-pool delegate --resume 3f2c9a1e-… "补充要求"
  被拒的权限：Bash: git push origin main
  ```

  完整过程（每一次工具调用和它的输出）都在 `~/.codex-pool/delegate-logs/` 里（只有你自己能读，保留最新的 50 份），`[pool …]` 开头的行在 stderr。费用是 Claude Code 报告的、按 API 价折算的数字；用订阅的话，花的是这个席位的额度而不是钱。报告超过 60 行时，stdout 上只打印开头，日志里是全文。
- **任务前面会自动加一小段背景：** 当前目录；在 git 仓库里再加上分支和 `git status --short` 的前 30 行。它还会被告知：它是替另一个 Claude 会话干活的；任务要自己做，做完自己检查（有测试就跑测试）；不能 commit、push 或发布；最后的报告怎么写。
- **`--resume 会话ID`** 在同一个 delegate 会话里接着提要求，那个席位能用就回到那个席位。**`--review`** 在做完后让另一个席位上的第二个 delegate 复查这次的改动（仓库里看 `git diff`，不是仓库就看报告里提到的文件），只修明显的 bug，报告不超过 15 行；没有别的席位能用，就说一声、跳过复查。默认不复查。
- **模型和推理强度：** 默认 `opus`、`max`；可以用 `CODEX_POOL_DELEGATE_MODEL` / `CODEX_POOL_DELEGATE_EFFORT` 改默认值，或者每次用 `--model` / `--effort`（`low`、`medium`、`high`、`xhigh`、`max`）指定。
- **放到后台跑。** 大任务要跑一阵子，而 Claude Code 的 Bash 工具默认 2 分钟就会停掉前台命令。delegate 一开始就把会话 ID 打到 stderr 上；万一还是被打断（Ctrl-C，或者超时发来的 SIGTERM），它的 Claude Code 也会一起停下，日志照样留着，用 `--resume 会话ID` 就能接着做。
- **退出码就是这个任务自己的：** 做完是 0，所有 Claude 席位都在冷却是 75，被打断是 130。
- **Claude 的模型一直满的话，** 由一个 Codex 席位在 `workspace-write` 沙箱里接着做，报告格式不变，汇总下面多一行说明（[详见](#-模型满了先重试再交给另一家)）。

**delegate 不用问你就能做什么。** 它用 `--permission-mode acceptEdits` 运行：改文件、**跑 Bash 命令都不会问你**，测试和构建可以无人值守地跑完。例外只有发布、发消息和提权的命令，一律拒绝：`git push`、`git commit`、`git tag`、`gh`、`sudo`、`rm -rf`、`npm` / `yarn` / `pnpm` / `cargo publish`、`twine upload`、`gem push`、`docker push`、`osascript`、`mail` / `sendmail`。`--allow-git` 只放开 `git commit` / `git tag`；`--add-dir 目录` 再给它一个能用的目录。它带着 `--strict-mcp-config` 启动、又不给 MCP 配置，所以你配置的 MCP 服务器（Slack、邮件之类）一个都不加载。这些是按命令开头匹配的 Claude Code 权限规则，不是沙箱（`git -C 仓库 push`、或者一个会 push 的脚本，就拦不住），所以只在你放心让 Claude Code 无人值守干活的目录里委派，commit 之前看一遍 diff。

**被委派的一方不能再委派。** 它带着 `CODEX_POOL_DELEGATE=1` 运行，这个变量在的时候，`codex-pool delegate` 拒绝启动（退出码 3）。

**调用方会话要花多少：** 大约是 *它自己回复的次数 × 它的上下文大小*，因为每回一句话都要把整段对话重读一遍。委派一个任务只给它添一条命令和一份短报告，不管 delegate 干了多久。所以调用方的对话要短（一份任务说明、一份报告，后续要求用 `--resume`），报告说出了问题才去翻日志，默认也别让调用方自己再复查一遍。改动有风险时用 `--review`，它花的是另一个席位的额度，不是调用方的。

**建议写进 `CLAUDE.md` 的规则：**

```markdown
- 大而独立的任务（改很多文件、要反复跑测试或调试），在后台运行 `codex-pool delegate "任务说明"`（说明很长就用 `--brief-file 文件`），不要在这里自己做。
- 任务说明要写得让完全不了解背景的人也能做：目标、涉及的文件、限制条件、怎么验证做完了。
- 只读它打印的报告；报告说 partial 或 failed 时，才去看它给的日志。
- 后续要求用 `codex-pool delegate --resume 会话ID "…"`。别重做或复查它的工作；只有改动有风险时才加 `--review`。
- 如果设了 CODEX_POOL_DELEGATE，你就是被委派的那一方：绝不再委派，自己把任务做完。
```

## 🚦 模型满了：先重试，再交给另一家

有时是服务商那边满了。Codex 可能说 "Selected model is at capacity" 或 "Flex capacity unavailable."，Claude 可能报 `API Error: 529 … Overloaded`。任务会留在同一个席位重试，席位不会进入冷却。

- **同一个席位、同一个模型、同一个会话。** 隔 30、60、90、120 秒各重试一次（一共约 5 分钟），resume 原来的会话接着做。模型满了绝不算"resume 失败"，所以不会丢掉会话从头重跑。模型满了之后再 resume，如果因为别的原因没成功（比如 Codex 不能 resume `--worktree` 的会话），任务就停下，日志写明保留下来的会话。
- **还满，就交给另一家。** Codex 的任务（`codex exec`、`codex review`、`codex-pool run`）交给 Claude 席位，用 `opus`；Claude 的任务（`claude -p`、`run --claude`、`delegate`）交给 Codex 席位，用它的默认模型。席位照常挑；那一家没有能用的席位（没加、没登录、都在冷却），任务就失败，日志里写明原因。推理强度跟着带过去（Codex 的 `ultra` 对应 Claude 的 `max`）。
- **只带一份精简的交接说明，不带整段对话。** 会话跨不了公司，接手方只拿到：原任务、一行交接原因、最后一条助手消息（最多 2000 字）、当前目录、分支、`git status --short` 和 `git diff --stat`，再加一句：先检查工作区，从中断的地方接着做，做完的步骤别重做。
- **只交一次，不来回。** 同一个任务每家最多接一次。接手方那边也满，就再试两次（隔 30、60 秒），然后任务失败，日志写明两家都满了，输出和不交接时一样。
- **输出和原来的工具一样。** `codex exec` 在 stdout 打印最终回复，也写进 `-o` 的文件；`claude -p` 照样是 text 或 `json`（`json` 的字段照旧，另加一个 `codex_pool_handoff`，写明接手的席位和会话）；delegate 照样打印报告，再加一行说明谁接手了。退出码是接手方的，成功还是出错也看接手方。
- **有些任务只重试。** 包括要求 JSON 事件流（`codex exec --json`、`claude -p --output-format stream-json`）或固定输出格式（`--output-schema`、`--json-schema`）的任务、在 Codex 管理的 worktree 或远程 app server 上跑的 Codex 任务（`--worktree`、`--remote`）、使用 `--worktree` / `-w` 的 Claude 任务、带着接手方守不住的限制的 Claude 任务（`--restricted`、`--settings`、`--agent`、`--max-turns`、`--max-budget-usd`），以及只给了自定义说明的 `codex review`。日志会写明原因。delegate 复查交给 Codex 时，还必须有未参与实现的席位。

**权限只会更严：**

| 原来的任务 | 接手方拿到的 |
|---|---|
| Codex，只读沙箱，或者没写沙箱 | Claude，只有 `Read`、`Grep`、`Glob`；Codex 开了实时联网搜索（`--search` 或 `web_search="live"`，`cached` 不算）才加 `WebSearch` / `WebFetch` |
| Codex，`workspace-write`、`danger-full-access` 或 `--dangerously-bypass-approvals-and-sandbox` | Claude，只有 `Read`、`Grep`、`Glob`、`Edit`、`Write`，以 `acceptEdits` 将写入限制在工作目录和 `--add-dir`。原任务开了实时联网搜索才加联网工具 |
| Claude，`acceptEdits` 或 `bypassPermissions` 且未指定工具选项，或者 delegate | Codex，`--sandbox workspace-write` |
| Claude，指定了工具选项的非 delegate 任务 | 原任务允许不受工具规则限制地读文件时，Codex 用 `--sandbox read-only`。否则只重试 |
| Claude，其它模式 | Codex，`--sandbox read-only` |

Claude 接手方禁用 Bash 和用户、项目钩子。它会在报告里列出需要验证的项目（例如测试），由调用方运行。Codex 接手方跳过席位的用户配置，避免加载继承的 MCP 服务器。原任务未开联网时，显式关闭 Codex 联网搜索。两边都会保留不持久化会话的设置。Claude 任务只看命令行参数：Claude 设置文件里的权限规则和钩子不会带给接手的 Codex。

`-C` 和 `--add-dir` 跟着带过去。源任务的沙箱模式如果只写在 `config.toml`，交接时按只读算。交给 Claude 的 `codex review --uncommitted` 分开提供暂存区和工作区 diff，以及全仓库的未跟踪文件清单。清单太长时会注明省略数量。`--base X` 取 `git diff X...HEAD`，`--commit SHA` 取 `git show SHA`。

**改设置或关掉：** `codex-pool fallback` 看设置，`codex-pool fallback codex off`（或 `claude off`）让这一家的任务只重试，`on` 再打开。`CODEX_POOL_NO_FALLBACK=1` 只关这一条命令，`CODEX_POOL_BUSY_WAITS="10,20"` 改重试间隔，`CODEX_POOL_FALLBACK_CLAUDE_MODEL=sonnet` 改 Claude 席位接手时用的模型。

## ⏰ 预热和定时唤醒

**席位是怎么预热的**
- **Codex 席位**：先免费查一下额度，看 5 小时窗口有没有在计时。没在计时，就跑一次 `codex exec` 让它开始（`Reply with exactly: OK`，推理强度 low、只读、在一个空目录里、不留会话记录）。已经在计时的不打扰，等它重置之后再来看。
- **Claude 席位**：Claude 没有免费的查询接口，所以要等它上一个已知的窗口结束了（或者从来没 ping 过），才 ping 一下（给 Haiku 发一句话，不带工具）。回复里有新窗口的重置时间，到那时再来看。
- 随时可以用 `codex-pool prime --dry-run` 看看它现在会做什么。`--no-prime` 让某个席位不参与预热；备用席位和其他席位一样预热。

**定时任务**（`sh install.sh --prime`）是一个 launchd agent，名叫 `com.codexpool.prime`，以你自己的身份每 10 分钟运行一次，22:00 到 6:00 什么都不做。没有席位到期时，它只看一眼自己的记录，不联网。
- 它按你运行 `sh install.sh --prime` 时的 `PATH` 找 `codex` / `claude`，所以用 npm、Homebrew 等装的都能找到。之后挪了位置？重新运行一次 `sh install.sh --prime`。如果 `prime.log` 里还是"找不到 codex"或"找不到 claude"，就把路径写死：`CODEX_BIN=/path/to/codex CLAUDE_BIN=/path/to/claude sh install.sh --prime`。
- 想改静默时段，就改 `launchd/com.codexpool.prime.plist` 里紧跟在 `--quiet-hours` 后面的 `22-6`（写 `none` 就是不静默），再运行一次 `sh install.sh --prime`。
- 定时任务本身出错（比如 Python 报错）会写进 `~/.codex-pool/prime.err.log`。

**合盖定时唤醒**（`sudo sh wake/install.sh`）：合上盖子 Mac 就睡了，定时任务也跟着停下；不装唤醒的话，预热要等你打开盖子才接着做。唤醒这部分是一个很小的 root launchd daemon，名叫 `com.codexpool.wake`，每小时运行一次，确保接下来三天每天 06:00:30、12:00:30、17:00:30 都排好了唤醒（`pmset schedule wake`，名字叫 `codex-pool`）。它只能把睡眠中的 Mac 叫醒，关了机就不行。
- **为什么是这三个时间**：让早上、中午、下午的 5 小时窗口在你坐下来之前就已经开始计时。6:00 开始的窗口，到 11:00 就刷新了。
- **它做什么、不做什么**：这个 root daemon 只负责排唤醒，需要 root 的也只有这一步。它不运行 codex-pool，不读你的席位，也不碰你的账号。Mac 醒来后，是你自己的定时任务（以你的身份，不是 root）去做预热。
- **改唤醒时间**：改 `wake/com.codexpool.wake.plist` 里 `for t in 06:00:30 12:00:30 17:00:30` 这一行，然后先运行 `sudo sh wake/uninstall.sh`，再运行 `sudo sh wake/install.sh`（先卸载，才会取消按旧时间排好的唤醒）。

## 💡 小贴士

- **走池子的会话存在各个席位的目录里。** 直接运行 `codex resume` 或 `claude -c` 只看你平时的登录，别的席位上跑过的会话它找不到。要接着聊，请走池子：Claude 用 `codex-pool claude -c`（或 `-r 会话ID`），Codex 通过替身命令运行 `codex exec resume --last "…"`。
- **交互式 `codex` 永远不走池子。** codex 替身命令只接管 `codex exec` / `codex review`；交互界面、`codex login`、`codex mcp` 等都用你平时的 `~/.codex`。想在池子上交互式地用 Claude，就用 `codex-pool claude`。
- **`[pool …]` 开头的行打在 stderr 上**，stdout 里只有命令行工具本身的输出（`codex exec` 就是最终回复），解析输出的脚本照常能用。
- **临时不走池子：** `CODEX_POOL_BYPASS=1 codex exec …` 或 `CODEX_POOL_BYPASS=1 claude -p …`。

## 🧹 卸载

每样东西都能单独卸掉。

| 要去掉 | 运行 |
|---|---|
| 一个席位 | `codex-pool remove 名字`（登录目录保留）。加 `--delete-login` 连目录一起删；Claude 席位会先登出，用 `--home` 指定的你自己的目录绝不会删 |
| 某个席位的某个功能 | `codex-pool add 名字 --no-pool` 或 `--no-prime` |
| codex 替身命令 | `grep -q codex-pool-shim ~/.local/bin/codex && rm ~/.local/bin/codex`（装在 `~/.codex-pool/bin/codex` 的同理） |
| claude 替身命令 | `grep -q codex-pool-claude-shim ~/.local/bin/claude && rm ~/.local/bin/claude`（装在 `~/.codex-pool/bin/claude` 的同理） |
| `--claude` 装的 `claude` 命令 | `grep -q claude-cli-wrapper ~/.local/bin/claude && rm ~/.local/bin/claude` |
| 定时预热 | `launchctl bootout gui/$(id -u)/com.codexpool.prime; rm -f ~/Library/LaunchAgents/com.codexpool.prime.plist` |
| 合盖定时唤醒 | `sudo sh wake/uninstall.sh`（顺便取消已经排好的唤醒） |
| 除了席位以外的全部 | `sh uninstall.sh`：删掉 `codex-pool` 命令、两个替身命令、`--claude` 装的 `claude` 和定时任务。`~/.codex-pool`（各席位的登录和会话）保留，重新安装后接着用 |
| 全部 | `sh uninstall.sh --purge`：同上，再登出它创建的 Claude 席位，并删掉 `~/.codex-pool`。你平时的 `~/.codex` / `~/.claude` 登录绝不会动。合盖唤醒要单独卸；它还装着的话，`uninstall.sh` 会提醒你 |

卸载不会删你 clone 下来的目录，用完了自己删掉就行；不过要先运行 `sudo sh wake/uninstall.sh`（这个脚本就在里面）。如果你为替身命令加过 `export PATH="…/.codex-pool/bin:$PATH"` 那一行，也记得从 shell 配置文件里删掉。

## 📊 实测数据

| 项目 | 结果 |
|---|---|
| 查询 Codex 额度会不会让窗口开始计时 | **不会**：没开始计时的窗口，重置时间会跟着查询时间往后挪 |
| 一次 Codex 预热的花费 | 约 1.7 万输入 token（大部分命中缓存），5 个输出 token；额度面板仍显示剩 100% |
| 一次 Claude 预热的花费 | Haiku，换掉默认系统提示：约 600 输入 token、4 输出 token |
| 空闲检查 | 0.07 秒，约 18 MB，不联网 |
| 合盖定时唤醒 | 醒约 45 秒；检查在 2 秒内完成；电量看不出变化 |
| 刷新额度 | 3 个 Codex 席位并行查询约 1 秒；检查 45 个 Claude 会话记录里有没有撞线只要 3 毫秒 |

## 🛠 开发历程

这个项目是在一次和 [Claude Code](https://claude.com/claude-code) 的长对话里，一步步迭代出来的。每个阶段都保留在提交历史和 tag 里（`v0.1` 到 `v2.1.0`），包括中途走错的那一步：

| 版本 | 做了什么 |
|---|---|
| v0.1 | 初版：多席位、撞限额自动切换、跨账号 `resume` |
| v0.2 | 没登录的席位不参与调度 |
| v0.3 | 识别 "workspace out of credits"。⚠️ 当时以为额度是整个工作空间共享的，就把同一空间的席位一起冷却了 |
| v0.4 | **纠错**：实测同一空间两个成员的额度互不影响，说明额度按成员算。改成只冷却撞线的席位，并新增 `limits`，从后端读真实用量和重置时间 |
| v0.5 | `limits` 改成显示"剩余%"，和 Codex App 一致 |
| v0.6 | 加上替身命令：`codex exec` / `review` 自动走池子；调度核心重写 |
| v0.7 | `prime`：给没开始计时的 5 小时窗口发一句话 |
| v0.8 | 合盖友好：没联网就跳过、单次限时、"窗口有没有开始"判断得更准 |
| v0.9 | 按真实重置时间安排下次检查；夜间不运行；命令行 Claude 也纳入 |
| v0.10 | 合盖定时唤醒（`wake/`：一个很小的 root 任务排好每天 6:00、12:00、17:00 的唤醒）；几分钟内就到期的窗口，等到期再一起处理 |
| v0.11 | 各席位并行处理，在合盖唤醒的约 45 秒内跑完 |
| v0.12 | 刷新后十几秒内就处理；只在联网那几秒阻止睡眠 |
| v0.13 | 按额度平衡选席位 |
| v1.0 | 打包：README、一键安装 / 卸载、定时预热的 launchd 模板 |
| v1.1 | 中英双语输出：跟随系统语言，`codex-pool lang` 可以固定 |
| v2.0 | **通用化**：Codex 和 Claude Code 席位都不限个数；每个功能都能单独用（`add` / `remove`、`--home default`、`--no-pool`、`--no-prime`）；Claude 也能组池：`claude -p` 撞线换号并交接会话、`codex-pool claude` 启动器（`-c` 跨账号接着聊）、claude 替身命令。1.x 的状态自动升级 |
| v2.0.1 | **登录更安全、备用席位、少踩安装的坑**：Claude 登录不再打开你平时用的浏览器，登录链接放进剪贴板、打印在终端里，粘贴到无痕窗口登录（`--open-browser` 保留老做法）；登录的账号已经被别的席位用着时当场提醒；重新登录会清掉旧账号的额度缓存、冷却和预热安排。`add --reserve`：备用席位，其它席位都用不了时才用，适合 App 里也要用的号；用 `add` 改已有的席位也不用再写 `--claude`。新的 Codex 席位继承 `~/.codex/config.toml`，并链接 `AGENTS.md`、prompts、skills、rules；Claude 席位还会链接 `keybindings.json` 和 `plugins/`。定时任务记下你的 `PATH`（以及 `CODEX_BIN` / `CLAUDE_BIN` / `CODEX_POOL_ROOT`），找不到 codex / claude 时直说，不再误报成"没联网"或"没登录"。codex 替身命令也和 claude 替身命令一样：`~/.local/bin` 里是你自己的命令行工具时，改装到 `~/.codex-pool/bin`；`uninstall.sh --purge` 会登出它创建的 Claude 席位；唤醒脚本注释里的路径改对了 |
| v2.0.2 | **备用席位改成护住 5 小时窗口；备用可以跟随你平时的登录；Claude 会话可以委派任务**：备用席位现在也参加按额度平衡，分数打五折，每周额度不至于白白作废；只在 5 小时窗口剩不到 50% 时留给你（其它席位都用不了时照样用它）；`limits` 标出 `（备用 ×0.5）`，或者说明为什么留给你。新命令 `codex-pool reserve-usual claude\|codex on`（默认关）让和你平时的登录同一个账号的席位自动当备用，每个命令都重新读一次，所以切换账号后备用自动跟着换，不用再运行别的命令；用 `--reserve` 设的照样是备用。`status` 把这些席位标成 `备用（跟随你平时的登录）`，并说明你平时的登录现在是哪个账号。README 里新增一条建议：会在 Claude 或 ChatGPT App 里切换账号的话，每个账号单独一个席位，别用 `--home default`。新命令 `codex-pool delegate "任务说明"` 让 Claude 会话把大任务交给另一个 Claude 席位，只拿回一份短报告和一行汇总（完整过程记在 `delegate-logs/` 里）；撞线照样换号，`--resume` 接着提要求，`--review` 让另一个席位复查改动，`git push` 这类发布命令一律拒绝，也不能层层委派 |
| v2.1.0 | **模型满了先等，等不到就交给另一家**："Selected model is at capacity"、"Policy-restricted capacity is unavailable" 和 Claude 的 529 Overloaded 不再当成别的错误：不冷却、不换席位，同一个席位、同一个模型重试约 5 分钟，resume 同一个会话（以前这些报错直接让任务失败，resume 时遇到还会从头重跑）。还满，Codex 的任务交给 Claude 席位（`opus`），Claude 的任务（包括 delegate）交给 Codex 席位，只带一份精简的交接说明，不带对话记录。权限只会更严（只读的还是只读，绝不 `bypassPermissions` 或 `--dangerously-bypass-approvals-and-sandbox`），每家最多接一次，输出格式或限制带不过去的任务（要 JSON 事件流、用 worktree、带 `--max-turns` 等）只重试。新命令 `codex-pool fallback` 可以按家关掉；`CODEX_POOL_NO_FALLBACK=1` 只关一条命令 |

## ❓ 常见问题

<details>
<summary><b>登录信息存在哪？会上传吗？</b></summary>

每个席位有自己的目录 `~/.codex-pool/seats/<席位名>/`（一个 `CODEX_HOME` 或一个 `CLAUDE_CONFIG_DIR`），除非你用 `--home` 指到了别处。Codex 的凭据在这个目录的 `auth.json` 里；Claude Code 每个配置目录各有一份独立的登录（macOS 上存在钥匙串里）。codex-pool 没有服务器，自己也不往外发任何东西：它只调用你本机的 `codex` / `claude` 命令。
</details>

<details>
<summary><b>Linux 能用吗？</b></summary>

池子本身（换号、resume、平衡、两个替身命令、Claude 启动器、登录）只依赖 Python 标准库和 Unix 文件锁，Linux 上也能用；Claude 登录时，装了 `wl-copy` 或 `xclip` 就用它们复制链接。定时预热和合盖唤醒用的是 macOS 的 launchd / pmset；在 Linux 上，可以用 cron 或 systemd timer 每 10 分钟运行一次 `codex-pool prime --auto`（找不到命令行工具的话，在那里设好 `CODEX_BIN` / `CLAUDE_BIN`）。
</details>

<details>
<summary><b>我的 <code>~/.local/bin/claude</code>（或 <code>codex</code>）是自己装的，替身命令会覆盖它吗？</b></summary>

不会。那个文件不是本项目放的，替身命令就会装到 `~/.codex-pool/bin/`，安装脚本会打印一行 `PATH` 设置，把它排到前面。替身命令底下调用的永远是你真正的命令行工具。
</details>

<details>
<summary><b>其中一个账号我还要在 Claude 或 ChatGPT App 里用，行吗？</b></summary>

行。把它的席位设成备用席位（`codex-pool add 名字 --reserve`）：池子照样会用它的每周额度，只是没有别的席位那么积极；它的 5 小时窗口剩不到 50% 时就留给你，同类的其它席位都用不了才派任务给它。预热照常。如果你会在 App 里切换账号，就改用 `codex-pool reserve-usual claude on`（或 `codex`），并且给每个账号单独加席位、别用 `--home default`（[怎么做](#-快速开始)，在第 2 步下面）：备用会跟着你平时的登录，换到它正在用的那个账号。codex-pool 从不改变桌面 App 自己用哪个账号。
</details>

<details>
<summary><b>"提前开始倒计时"能多给我额度吗？</b></summary>

不能。每周上限不变，它只是让 5 小时窗口更早开始、更早刷新。如果你常常先撞到每周上限，它帮不上什么忙。
</details>

## ⚠️ 免责声明

本项目与 OpenAI、Anthropic 没有任何关系。请只用于**你本人合法持有**的账号，并遵守各服务的使用条款。多账号轮换、自动发送请求等用法，可能不被某些服务条款允许，请自行判断，风险自负。

## 📄 License

[MIT](LICENSE)
