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

Codex 和 Claude Code 订阅的额度都是**按账号**算的：每个账号有一个 5 小时窗口，外加一个每周上限。手上有好几个账号时，经常是这样：

- 任务跑到一半撞线 → 手动切账号 → 把任务重新讲一遍
- 总是先用第一个号，它先被用空，别的号却闲着
- 5 小时窗口从**第一次使用**才开始倒计时：早上 10 点开工，要到下午 3 点才刷新

codex-pool 把这三件事都自动化了，Codex 和 Claude Code 账号想加几个加几个。名字里虽然只有 codex，Claude Code 一样是正式支持的。

## 🧩 只用你需要的

每个功能都能单独用。一个**席位**就是一个账号：Codex 席位或 Claude Code 席位，各有自己的登录目录。你现在已经登录的账号也可以直接当席位（`--home default`），什么都不用搬。

| 你想要… | 这样装 |
|---|---|
| ⏰ **只要提前开始 5 小时倒计时**，账号就用你现在登录的 | `sh install.sh --prime`<br>`codex-pool add me --claude --home default`<br>`codex-pool add mycodex --home default` |
| 🔁 **几个 Codex 账号**合成一个 `codex exec` | `sh install.sh --shim`<br>`codex-pool init seat1 seat2 seat3`<br>`codex-pool login seat1`（其余同理） |
| 🤝 **几个 Claude 账号**缝在一起 | `sh install.sh --claude-shim`<br>`codex-pool add personal --claude --home default`<br>`codex-pool add work --claude && codex-pool login work`<br>`codex-pool claude` |
| 🧵 **全都要** | 随意组合：两种席位都不限个数 |

每个席位还可以单独关掉某些功能：`--no-pool`（任务永远不派给它）、`--no-prime`（永远不预热它）。

## ✨ 它能做什么

| | |
|---|---|
| 🔁 **自动换号，接着跑** | 撞到用量上限 / 429，这个席位就冷却到后端给的**真实**重置时间。会话记录搬到下一个席位，用 `resume` 接着跑，不用从头再来。`codex exec` / `codex review` 和 `claude -p` 都支持。 |
| 💬 **交互式 Claude Code** | `codex-pool claude` 在剩余额度最多的 Claude 账号上启动 Claude Code。聊到一半撞线了？退出，运行 `codex-pool claude -c`，**同一段对话**就在另一个账号上接着聊。 |
| ⚖️ **按额度平衡** | 每个席位的分数 = 每周剩余% ÷ 离每周重置还有几小时。**用不完就会作废的额度先用**，几个号一起往下走，不会出现一个号先被用空的情况。 |
| 🪄 **对你和 AI 都透明** | 装上 shim 后，`codex exec` / `codex review` 和 `claude -p` 自动走池子，其他用法（交互界面、`login`、`mcp`……）原样交给真正的命令行。调用它们的脚本和 AI 也会自动用上池子。 |
| ⏰ **提前开始倒计时** | 5 小时窗口还没开始计时的席位，发一句 `Reply with exactly: OK`，让它的窗口开始计时；已经在计时的绝不打扰。Codex 席位会先**免费**查询再决定。 |
| 🌙 **合上盖子也准点** | 每天 6:00、12:00、17:00 定时唤醒 Mac：屏幕不亮，大约醒 45 秒，干完活再睡回去。22:00 到 6:00 不运行。 |
| 🪶 **很轻** | 没有常驻进程，纯 Python 标准库，零依赖。没到期时每 10 分钟只"看一眼表"：0.07 秒，不联网。 |

## 🧠 工作原理

```mermaid
flowchart LR
    A["codex exec / claude -p 任务"] --> S{"shim"}
    S -->|"挑额度最宽裕的席位"| P["seat A"]
    P -->|"完成"| D["输出最终回复"]
    P -->|"撞到上限 / 429"| C["seat A 冷却到真实重置时间"]
    C -->|"复制会话记录 + resume"| Q["seat B 接着跑"]
    Q --> D
```

```mermaid
flowchart LR
    T["每 10 分钟<br/>（合盖时 6/12/17 点唤醒）"] --> R{"有窗口到期了？"}
    R -->|"没有：0.07 秒结束"| Z["继续睡"]
    R -->|"有"| Q["看看窗口状态"]
    Q -->|"已在计时"| N["记下重置时间，到时再看"]
    Q -->|"没在计时"| P["发一句话，倒计时开始"]
```

## 🚀 快速开始

先准备好：
- Python 3.9+（macOS 自带），并且 `~/.local/bin` 在 `PATH` 里；
- 用 Codex 席位：[Codex CLI](https://github.com/openai/codex)（`npm i -g @openai/codex`，或者 ChatGPT 桌面 App 自带的那份）；
- 用 Claude 席位：[Claude Code](https://docs.claude.com/en/docs/claude-code)（或者 Claude 桌面 App 自带的那份）。

```bash
git clone https://github.com/yaaleo/codex-pool.git && cd codex-pool
sh install.sh --shim --claude-shim   # codex-pool 命令 + 两个 shim（每个都可以不装）

codex-pool add seat1                 # Codex 席位，有自己独立的 CODEX_HOME
codex-pool add seat2
codex-pool add work --claude         # Claude Code 席位，有自己独立的 CLAUDE_CONFIG_DIR
codex-pool add me --claude --home default   # 你现在的 Claude 登录，原样用
codex-pool login seat1               # 浏览器登录；建议用无痕窗口，每个席位登录不同的账号
codex-pool login seat2
codex-pool login work

codex-pool limits                    # 看各席位额度、优先级，以及下一个任务会用谁
codex exec "把 README 里的错别字改掉"   # 之后照常用 codex / claude 即可
claude -p "总结一下 CHANGELOG.md"
codex-pool claude                    # 在额度最多的账号上打开交互式 Claude Code
```

想开启"提前开始倒计时"（macOS）：

```bash
sh install.sh --prime                # 每 10 分钟看一眼，到期且没在计时才发一句话
sudo sh wake/install.sh              # 合盖时也在 6:00 / 12:00 / 17:00 准点唤醒
codex-pool prime --dry-run           # 看看现在的计划
```

> 🌐 输出语言跟随系统（中文或英文）。想固定的话：`codex-pool lang zh`，或者设环境变量 `CODEX_POOL_LANG`。

> ⬆️ **从 1.x 升级？** 拉取新版本后重新运行 `sh install.sh` 即可。状态文件会在下次运行时自动升级：原来的 Codex 席位原样保留；如果命令行 Claude 已经登录，它会变成一个叫 `claude` 的席位（你平时的登录），预热照常进行。

## 📟 命令一览

| 命令 | 作用 |
|---|---|
| `codex-pool add 名字 [--claude] [--home 路径\|default] [--no-pool] [--no-prime]` | 添加席位：默认是 Codex，加 `--claude` 是 Claude Code。再运行一次可以改选项 |
| `codex-pool init 名字…` | 快捷方式：一次添加几个 Codex 席位 |
| `codex-pool login 名字 [--device-auth]` | 给席位登录 |
| `codex-pool remove 名字 [--delete-login]` | 从池子里去掉一个席位（你自己的目录绝不会删） |
| `codex-pool status [--check]` | 账号、冷却、禁用状态；同一个账号登了两个席位会提醒 |
| `codex-pool limits [名字…]` | 各席位额度，以及下一个任务给谁。Codex：从后端实时读取（免费，不会让窗口开始计时）；Claude：最近一次的快照 |
| `codex-pool claude [--seat 名字] [claude 参数]` | 在额度最多的 Claude 席位上启动 Claude Code。`-c` / `-r 会话ID` 会把对话从它所在的席位带过来 |
| `codex-pool run [--claude] "任务" [-- 额外参数]` | 不装 shim 时直接在池子上跑一个任务 |
| `codex-pool prime [名字…] [--dry-run] [--no-claude]` | 提前开始倒计时 |
| `codex-pool strategy [balance\|order]` | 选席位的规则：按额度平衡（默认）/ 按添加顺序 |
| `codex-pool lang [auto\|zh\|en]` | 输出语言：跟随系统（默认），或固定中文 / 英文 |
| `codex-pool reset [名字…]` | 清除冷却 / 禁用标记 |

| `sh install.sh …` | 装上 |
|---|---|
| *（不带参数）* | `codex-pool` 命令 |
| `--shim` | `codex exec` / `codex review` 走池子 |
| `--claude-shim` | `claude -p` 走池子；交互式 `claude` 和它的子命令不受影响 |
| `--prime` | 每 10 分钟定时预热（macOS launchd；22:00–6:00 静默） |
| `--claude` | 一个普通的 `claude` 命令，用 Claude 桌面 App 自带的那份（macOS） |

退出码 `75` 表示这一类席位都在冷却。这时运行 `codex-pool limits`，能看到最早哪个席位、几点恢复。

## ⚖️ 选席位：用不完就作废的先用

```
分数 = 每周剩余% ÷ 离每周重置还有几小时
```

| 席位 | 每周剩余 | 离重置 | 分数 | |
|---|---|---|---|---|
| A | 60% | 1 天 | **2.50** | ← 先用：明天就重置，不用就浪费了 |
| B | 90% | 6 天 | 0.63 | |
| C | 30% | 6 天 | 0.21 | 留着 |

几条附加规则：
- 5 小时窗口剩不到 15% 的往后放，免得任务跑到一半被迫换号；
- 分数只差一点时，接着用上一个席位，不来回切换，缓存更热；
- `resume` 优先回到会话原来的席位；
- Codex 额度最多每 10 分钟重新查一次（查询免费，约 1 秒）。Claude 没有免费的查询接口，它的额度快照来自每次预热、每个走池子的任务，以及交互式会话撞线时 Claude Code 写进会话记录的准确恢复时间。

## 🤝 Claude Code 席位的细节

- **登录各自独立，配置共用。** 每个 Claude 席位是一个独立的 `CLAUDE_CONFIG_DIR`（登录、历史、会话都分开）。你的 `CLAUDE.md`、`settings.json`、`agents/`、`commands/`、`skills/` 和 `output-styles/` 用符号链接指向 `~/.claude`，所以每个席位用起来都和你平时的 Claude Code 一样。不想共用就加 `--no-share`。
- **`claude -p` 任务中途换号。** 撞到用量上限时，会话记录复制到下一个席位，用 `--resume` 接着跑。text、`json`、`stream-json` 三种输出都支持；用 `stream-json` 时能看到每一次尝试的事件，最后只有一个 `result`。
- **交互式会话在重新启动时换号。** 交互界面是你在用的，codex-pool 绝不在聊天中途插手。某个号用完了，就退出，运行 `codex-pool claude -c`：它会从会话记录里读到撞线信息，让那个席位冷却，然后在下一个账号上接着这段对话。
- **shim 很保守。** 只有文字输入的 `claude -p` 会走池子。交互式 `claude`、子命令、`--help`，以及没法重放的 `--input-format stream-json`，都原样交给真正的命令行。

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

这个项目是在一次和 [Claude Code](https://claude.com/claude-code) 的长对话里，一步步迭代出来的。每个阶段都保留在提交历史和 tag 里（`v0.1` 到 `v2.0`），包括中途走错的那一步：

| 版本 | 做了什么 |
|---|---|
| v0.1 | 初版：多席位、撞限额自动切换、跨账号 `resume` |
| v0.2 | 没登录的席位不参与调度 |
| v0.3 | 识别 "workspace out of credits"。⚠️ 当时以为额度是整个工作空间共享的，就把同一空间的席位一起冷却了 |
| v0.4 | **纠错**：实测同一空间两个成员的额度互不影响，说明额度按成员算。改成只冷却撞线的席位，并新增 `limits`，从后端读真实用量和重置时间 |
| v0.5 | `limits` 改成显示"剩余%"，和 Codex App 一致 |
| v0.6 | 加上 shim：`codex exec` / `review` 自动走池子；调度核心重写 |
| v0.7 | `prime`：给没开始计时的 5 小时窗口发一句话 |
| v0.8 | 合盖友好：没联网就跳过、单次限时、"窗口有没有开始"判断得更准 |
| v0.9 | 按真实重置时间安排下次检查；夜间不运行；命令行 Claude 也纳入 |
| v0.10 | 配合定时唤醒：几分钟内就到期的窗口，等到期再一起处理 |
| v0.11 | 各席位并行处理，在合盖唤醒的 45 秒内跑完 |
| v0.12 | 刷新后十几秒内就处理；只在联网那几秒阻止睡眠 |
| v0.13 | 按额度平衡选席位 |
| v1.0 | 打包：README、一键安装 / 卸载、launchd 模板、合盖唤醒 |
| v1.1 | 中英双语输出：跟随系统语言，`codex-pool lang` 可以固定 |
| v2.0 | **通用化**：Codex 和 Claude Code 席位都不限个数；每个功能都能单独用（`add` / `remove`、`--home default`、`--no-pool`、`--no-prime`）；Claude 也能组池：`claude -p` 撞线换号并交接会话、`codex-pool claude` 启动器（`-c` 跨账号接着聊）、claude shim。1.x 的状态自动升级 |

## ❓ 常见问题

<details>
<summary><b>登录信息存在哪？会上传吗？</b></summary>

每个席位有自己的目录 `~/.codex-pool/seats/<席位名>/`（一个 `CODEX_HOME` 或一个 `CLAUDE_CONFIG_DIR`），除非你用 `--home` 指到了别处。Codex 的凭据在这个目录的 `auth.json` 里；Claude Code 每个配置目录各有一份独立的登录（macOS 上存在钥匙串里）。所有东西都只在你自己的电脑上：本项目没有任何服务器，只调用你本机的 `codex` / `claude` 命令。
</details>

<details>
<summary><b>Linux 能用吗？</b></summary>

池子本身（换号、resume、平衡、两个 shim、Claude 启动器）只依赖 Python 标准库和 Unix 文件锁，Linux 上也能用。定时预热和合盖唤醒用的是 macOS 的 launchd / pmset；在 Linux 上，可以用 cron 或 systemd timer 每 10 分钟运行一次 `codex-pool prime --auto`。
</details>

<details>
<summary><b>怎么临时不走池子？怎么卸载？</b></summary>

临时不走池子：`CODEX_POOL_BYPASS=1 codex exec ...` 或 `CODEX_POOL_BYPASS=1 claude -p ...`

卸载：`sh uninstall.sh` 会删掉命令、shim 和定时任务，但保留各席位的登录；加 `--purge` 连登录一起删。合盖唤醒用 `sudo sh wake/uninstall.sh` 卸载。
</details>

<details>
<summary><b>我的 <code>~/.local/bin/claude</code> 是官方安装的 Claude Code，<code>--claude-shim</code> 会覆盖它吗？</b></summary>

不会。那个文件不是本项目放的，shim 就会装到 `~/.codex-pool/bin/claude`，安装脚本会打印一行 `PATH` 设置，把它排到前面。shim 底下调用的永远是你真正的 `claude`。
</details>

<details>
<summary><b>"提前开始倒计时"能多给我额度吗？</b></summary>

不能。每周上限不变，它只是让 5 小时窗口更早开始、更早刷新。如果你常常先撞到每周上限，它帮不上什么忙。
</details>

## ⚠️ 免责声明

本项目与 OpenAI、Anthropic 没有任何关系。请只用于**你本人合法持有**的账号，并遵守各服务的使用条款。多账号轮换、自动发送请求等用法，可能不被某些服务条款允许，请自行判断，风险自负。

## 📄 License

[MIT](LICENSE)
