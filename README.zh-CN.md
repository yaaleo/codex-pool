<div align="center">

# 🧵 codex-pool

**把几个 Codex 席位缝成一个池子。**
撞到额度自动换号、接着跑；用不完会作废的额度先用；合上盖子也能准点"预热" 5 小时窗口。

![Python](https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white)
![macOS](https://img.shields.io/badge/macOS-launchd-000000?logo=apple&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)
![License](https://img.shields.io/badge/license-MIT-blue)

[English](README.md) · **简体中文**

</div>

---

## 😩 痛点

Codex 订阅的额度是**按人**算的：每个账号都有一个 5 小时窗口，外加一个每周上限。手上有好几个席位时，经常是这样：

- 任务跑到一半撞线 → 手动切账号 → 把任务重新讲一遍
- 总是先用第一个号，用空了才轮到别的号，最后只能在剩下的几个里来回挤
- 5 小时窗口从**第一次使用**才开始倒计时：早上 10 点开工，要到下午 3 点才刷新

codex-pool 把这三件事都自动化了。

## ✨ 它能做什么

| | |
|---|---|
| 🔁 **自动换号，接着跑** | 撞到用量上限 / 429，这个席位就冷却到后端给的**真实**重置时间。任务的会话文件会搬到下一个席位，用 `resume` 继续，不用从头再来。 |
| ⚖️ **按额度平衡** | 每个席位的分数 = 每周剩余% ÷ 离每周重置还有几小时。**用不完就会作废的额度先用**，几个号一起往下走，不会出现一个号先被用空的情况。 |
| 🪄 **对你和 AI 都透明** | 装上 shim 后，`codex exec` / `codex review` 自动走池子，其他子命令原样交给真正的 codex。Claude Code 之类的工具调用 codex 时，也会自动用上池子。 |
| ⏰ **提前开始倒计时** | 5 小时窗口还没开始计时的席位，发一句 `Reply with exactly: OK`，让它的窗口开始计时；已经在计时的绝不打扰。Codex 会先**免费**查询再决定。命令行 Claude 也支持。 |
| 🌙 **合上盖子也准点** | 每天 6:00、12:00、17:00 定时唤醒 Mac：屏幕不亮，大约醒 45 秒，干完活再睡回去。22:00 到 6:00 不运行。 |
| 🪶 **很轻** | 没有常驻进程，纯 Python 标准库，零依赖。没到期时每 10 分钟只"看一眼表"：0.07 秒，不联网。 |

## 🧠 工作原理

```mermaid
flowchart LR
    A["codex exec 任务"] --> S{"shim"}
    S -->|"挑分数最高的席位"| P["seat A"]
    P -->|"完成"| D["输出最终回复"]
    P -->|"撞到上限 / 429"| C["seat A 冷却到真实重置时间"]
    C -->|"会话文件搬过去 + resume"| Q["seat B 接着跑"]
    Q --> D
```

```mermaid
flowchart LR
    T["每 10 分钟<br/>（合盖时 6/12/17 点唤醒）"] --> R{"有窗口到期了？"}
    R -->|"没有：0.07 秒结束"| Z["继续睡"]
    R -->|"有"| Q["免费查询额度"]
    Q -->|"已在计时"| N["记下重置时间，到时再看"]
    Q -->|"没在计时"| P["发一句话，倒计时开始"]
```

## 🚀 快速开始

先准备好：
- [Codex CLI](https://github.com/openai/codex)：`npm i -g @openai/codex`，或者用 ChatGPT 桌面 App 自带的那份；
- Python 3.9+（macOS 自带）；
- `~/.local/bin` 在 `PATH` 里。

```bash
git clone https://github.com/yaaleo/codex-pool.git && cd codex-pool
sh install.sh --shim                 # 装 codex-pool 命令，并让 codex exec 走池子

codex-pool init seat1 seat2 seat3    # 每个席位一个独立的 CODEX_HOME
codex-pool login seat1               # 浏览器登录；建议用无痕窗口，每个席位登录不同的账号
codex-pool login seat2
codex-pool login seat3

codex-pool limits                    # 看各席位额度、优先级，以及下一个任务会用谁
codex exec "把 README 里的错别字改掉"   # 照常使用即可
```

想开启"提前开始倒计时"（macOS）：

```bash
sh install.sh --prime                # 每 10 分钟看一眼，到期且没在计时才发一句话
sudo sh wake/install.sh              # 合盖时也在 6:00 / 12:00 / 17:00 准点唤醒
codex-pool prime --dry-run           # 看看现在的计划
```

> 🌐 输出语言跟随系统（中文或英文）。想固定的话：`codex-pool lang zh`，或者设环境变量 `CODEX_POOL_LANG`。

## 📟 命令一览

| 命令 | 作用 |
|---|---|
| `codex-pool init seat1 seat2 …` | 创建席位 |
| `codex-pool login seatN [--device-auth]` | 给席位登录 |
| `codex-pool status [--check]` | 账号、冷却、禁用状态；同一个账号登了两个席位会提醒 |
| `codex-pool limits` | 从后端读真实额度（不会让窗口开始计时），校正冷却，显示优先级 |
| `codex-pool run "任务" [-- codex exec 参数]` | 不装 shim 时直接跑任务 |
| `codex-pool prime [seat…\|claude] [--dry-run]` | 提前开始倒计时 |
| `codex-pool strategy [balance\|order]` | 选席位的规则：按额度平衡（默认）/ 按顺序 |
| `codex-pool lang [auto\|zh\|en]` | 输出语言：跟随系统（默认），或固定中文 / 英文 |
| `codex-pool reset [seat…]` | 清除冷却 / 禁用标记 |

退出码 `75` 表示所有席位都在冷却。这时运行 `codex-pool limits`，能看到最早哪个席位、几点恢复。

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
- 额度数据最多每 10 分钟刷新一次（查询免费，约 1 秒）。

## 📊 实测数据

| 项目 | 结果 |
|---|---|
| 查询额度会不会让窗口开始计时 | **不会**：没开始计时的窗口，重置时间会跟着查询时间往后挪 |
| 一次 Codex 预热的花费 | 约 1.7 万输入 token（大部分命中缓存），5 个输出 token；额度面板仍显示剩 100% |
| 一次 Claude 预热的花费 | Haiku，换掉默认系统提示：约 600 输入 token、4 输出 token |
| 空闲检查 | 0.07 秒，约 18 MB，不联网 |
| 合盖定时唤醒 | 醒约 45 秒；检查在 2 秒内完成；电量看不出变化 |
| 刷新额度 | 3 个席位并行查询约 1 秒，临时进程用完即退出 |

## 🛠 开发历程

这个项目是在一次和 [Claude Code](https://claude.com/claude-code) 的长对话里，一步步迭代出来的。每个阶段都保留在提交历史和 tag 里（`v0.1` 到 `v1.0`），包括中途走错的那一步：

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

## ❓ 常见问题

<details>
<summary><b>登录信息存在哪？会上传吗？</b></summary>

每个席位有自己独立的 `CODEX_HOME`，登录信息在 `~/.codex-pool/seats/<席位名>/auth.json`，只在你自己的电脑上。本项目没有任何服务器，只调用你本机的 `codex` / `claude` 命令。
</details>

<details>
<summary><b>Linux 能用吗？</b></summary>

席位池本身（换号、resume、平衡、shim）只依赖 Python 标准库和 Unix 文件锁，Linux 上也能用。定时预热和合盖唤醒用的是 macOS 的 launchd / pmset；在 Linux 上，可以用 cron 或 systemd timer 每 10 分钟运行一次 `codex-pool prime --auto`。
</details>

<details>
<summary><b>怎么临时不走池子？怎么卸载？</b></summary>

临时不走池子：`CODEX_POOL_BYPASS=1 codex exec ...`

卸载：`sh uninstall.sh` 会保留各席位的登录，加 `--purge` 连登录一起删；合盖唤醒用 `sudo sh wake/uninstall.sh` 卸载。
</details>

<details>
<summary><b>"提前开始倒计时"能多给我额度吗？</b></summary>

不能。每周上限不变，它只是让 5 小时窗口更早开始、更早刷新。如果你常常先撞到每周上限，它帮不上什么忙。
</details>

## ⚠️ 免责声明

本项目与 OpenAI、Anthropic 没有任何关系。请只用于**你本人合法持有**的账号和席位，并遵守各服务的使用条款。多账号轮换、自动发送请求等用法，可能不被某些服务条款允许，请自行判断，风险自负。

## 📄 License

[MIT](LICENSE)
