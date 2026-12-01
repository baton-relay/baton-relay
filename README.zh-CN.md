[English](README.md) | **简体中文**

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/banner-zh-light.svg">
    <img alt="Baton Relay：自适应净窗接力" src="docs/assets/banner-zh-light.svg" width="680">
  </picture>
</div>

面向长程软件工程智能体的确定性会话接力、全量 SHA-256 工件校验与有界上下文视界方案。

Baton Relay 将双层预瞄相结合：一方面通过 `baton_plan` 的 `exit_gate` 主动执行战略级阶段切棒（约 `~70k`，低于监测带宽），另一方面在 `75k-100k` 区间结合自适应 `Q/I/C/M` 战术斜率预瞄（`H <= 3`），以不可变的 `<= 4096 B` 检查点取代有损的线程内压缩，并将任务接力至全新的顶层上下文窗口。全部 SQLite 租约、计划与快照均存放在目标仓库之外的 `BATON_STATE_DIR` 或 `PLUGIN_DATA` 中（Git 仓库内零 `.pyz` 二进制）。

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-clean-window-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-clean-window-zh-light.svg">
    <img alt="双层预瞄净窗接力与自动压缩对比" src="docs/assets/fig-clean-window-zh-light.svg" width="900">
  </picture>
</div>

*图 1：双层预瞄净窗接力与线程内自动压缩对比（Baton 1 经战略 `plan exit_gate` 切棒，Baton 2 在 `75k-100k` 区间由战术斜率预瞄触发切棒，Baton 3 在洁净窗口自然收尾，全程零线程内压缩）。*

## 60 秒离线防篡改演示

**前置依赖**：`Python 3.10+`（仅依赖标准库，零第三方运行时依赖）与 `PATH` 中的 `Git 2.30+`。

```bash
python3 -B skills/baton-relay/scripts/baton.py demo   # 源码目录直接运行
python3 -B baton.pyz demo                             # 发行版 zipapp 运行（Windows 可用 py -3）
```

演示会在隔离的临时 Git 工作树中运行（无需 API 密钥，零改动目标仓库）：先打包一份 `<= 4096 B` 的六段式快照并记录工件全量 SHA-256 与 `src/cache_keys.py#L1-L10` 焦点切片；随后在**不移动 `HEAD`** 的前提下篡改文件内容，验证系统以 `ARTIFACT_DRIFT`（`exit 4`）拒绝认领并维持未认领状态（`ready`）；恢复字节后验证每次渲染独立生成 128 位随机围栏、原子单次认领（`ready -> in_progress`）以及重复认领拦截（`ALREADY_CLAIMED`，`exit 7`）。步骤图与代表性 `baton.py demo` JSON 输出见英文安全文档 [SECURITY.md](SECURITY.md#3-integrity-verification--anti-tamper-controls)。

## 为什么选择 Baton Relay（对比 `/clear` 与 `/compact`）

| 对比维度 | `/clear`（手动清空） | `/compact`（线程内摘要） | Baton Relay（`plan` + `pack` + `resume`） |
| --- | --- | --- | --- |
| **窗口洁净度** | 全新空窗口 | 持续增长的长线程叠加有损摘要 | 基于 `<= 4096 B` 有界快照在全新顶层窗口启动 |
| **约束留存** | 仅靠人工重新提示 | 早期规则随轮次衰减漂移 | 确定性 `Decisions` + `Next actions` + SQLite CAS 租约 |
| **静默漂移检测** | 无 | 无 | 发现 SHA-256、`HEAD` 或工作树漂移即拦截认领（`exit 4`） |
| **有界重读** | 全文重读 | 摘要丢失行级细节后被迫重读 | 按 SHA-256 校验流式读取 `--focus` 切片（`<= 60` 行） |
| **仓库洁净度** | 洁净 | 洁净 | 零仓库文件写入（全部状态落盘 `BATON_STATE_DIR` / `PLUGIN_DATA`） |

## 核心实测基准亮点

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-four-ai-robustness-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-four-ai-robustness-zh-light.svg">
    <img alt="跨生态算法稳健性：4 大 AI 家族（6 组客户端）对比 Baton Relay" src="docs/assets/fig-four-ai-robustness-zh-light.svg" width="920">
  </picture>
</div>

*图 2：跨生态算法稳健性横向对比（`journal-migration` 同题，四大 AI 家族六组客户端对比 `Codex/DSH T2` 接力；全员通过 `5/5` 盲测且产出完全一致的 `routes.json` SHA-256，其中 `*Claude Desktop Code` 仅为无辅助单会话基线）。*

| 基准分组 | 范围与核验口径 | 核心实测结果 | 坦诚权衡与边界说明 |
| --- | --- | --- | --- |
| **4 大 AI 家族 / 6 组客户端**（`journal-migration`） | DeepSeek、OpenAI、Anthropic*、Google 对比 `Codex/DSH T2`（`5/5` 通过，相同 `routes.json` SHA-256） | **峰值降 `-27.9%` 至 `-66.2%`**（`89.6k` 对比 `124k-265k`）；**计费降 `-19.9%` 至 `-80.6%`**（`1.70M` 对比 `2.12M-8.78M`） | 截断工具输出仅延缓增长；`*Claude Desktop Code` 仅为无辅助单会话基线 |
| **108 次真实 CLI 试次**（`P2/P3A/P3B`，Codex 与 `dsh`） | `106/108` 通过 `5/5` 保留测试（`0` 回归；`2` 次为预期内 Codex `C=64k C0` 超时） | **`36/36` 配对种子 `0` 次压缩**；对比 `continuous` **峰值降 `-52.6%` 至 `-75.6%`**，计费降 `-31.2%` 至 `-60.8%` | Codex 帕累托拐点在 `Q=120k`（`249.9s`）；`dsh` 未缓存输入降 `-24.7%` 至 `-65.5%` |
| **252 次合成 SWE 试次**（`summary_v1.json`） | 3 任务 x 12 种子（`cache-refactor`、`journal-migration`、`build-log-triage`），离线可复现 | **`100%`（`36/36`）通过**对比 `native_compact` 的 `33.3%`；`--focus` 将重读从 **`75.4 KiB` 降至 `614 B`** | 基于预置 `legacy-120k` 合成轨迹（`bench/harness.py --mode replay`） |
| **四档延迟与墙钟速度**（`bench_latency.py`） | 进程内对比冷启动 CLI（Windows `Python 3.12.10`）加 `36` 组真实配对墙钟核验 | 进程内 p50 为 `148.6 ms`；冷启动 CLI p50/p95 为 **`275.0 / 306.9 ms`**（`baton.py`）与 **`302.8 / 381.2 ms`**（`baton.pyz`） | **冷启动 CLI 绝不宣称 `< 80 ms`**；`dsh` 权衡换棒冷启动（`21/36` 速度占优：Codex `16/18`、`dsh` `5/18`） |

### 最优与最差实测优化边界（`live_summary_v1.json`）

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-optimization-bounds-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-optimization-bounds-zh-light.svg">
    <img alt="最优与最差实测优化边界（36 组真实配对种子）" src="docs/assets/fig-optimization-bounds-zh-light.svg" width="920">
  </picture>
</div>

*图 3：最优与最差实测优化边界（覆盖 36 组真实配对种子与桌面基线；绿点为 T2 增益，琥珀点为 `dsh` 局部反转；全程 `36/36` 零压缩并避免 `2/2` 次 Codex `C=64k` 超时）。*

> [!NOTE]
> **英文在线附录（完整数据与审计轨迹）**：全部 5 张基准图、完整 P2 / P3A / P3B / 六客户端表、36 种子最坏情形与反转审计、四档延迟方法学、合成消融与隐私分箱统计，详见 **[BENCHMARKS.md](BENCHMARKS.md)**。

## 快速开始与双套件交付

基于单一零依赖核心（`src/baton_core/`），Baton Relay 构建两套产物：面向 Antigravity 的**原生插件**（`dist/antigravity-plugin.zip`，含 5 钩子与 Connect RPC）及跨平台**通用 Skill**（`dist/universal-skill/baton-relay.zip`，覆盖 T0 CLI / T1 钩子 / T2 看门狗）。

```bash
# Antigravity 原生插件（已在 agy 1.5.15 实机验证）
agy plugin install ./antigravity-plugin && agy plugin validate --strict --json ./antigravity-plugin
# 通用 Skill（离线 zipapp 或锁定 SHA 的 npx skills 模板，Git 内零 .pyz）
unzip dist/universal-skill/baton-relay.zip -d ./baton-relay-skill
npx skills@<VER> add https://github.com/baton-relay/baton-relay/tree/<SHA>/skills/baton-relay --skill baton-relay --global
# 核心四命令工作流（plan -> pack -> resume -> 自适应 gate）
python3 -B skills/baton-relay/scripts/baton.py --worktree . --json plan init --input-json '{"goal":"Migrate cache","batons":[{"id":"B1","title":"Keys","exit_gate":"Tests pass"}]}'
python3 -B skills/baton-relay/scripts/baton.py --worktree . --json pack --input-json '{"goal":"Migrate cache","checkpoint":"Updated encoder","decisions":["Keep v2 prefix"],"artifacts":["src/cache_keys.py"],"open_issues":["Fallback test"],"next_actions":["Run contract suite"],"focus":"src/cache_keys.py#L1-L40"}'
python3 -B skills/baton-relay/scripts/baton.py --worktree . --json resume --id <handoff_id> --claimer-id session_2
python3 -B skills/baton-relay/scripts/baton.py --json gate --profile codex-272k --log-file usage.jsonl --cache-semantics inclusive --usage-scope single_turn
```

> [!NOTE]
> **实机验证范围（`v0.1.0`）**：端到端实机验证覆盖 **Antigravity（`agy 1.5.15`）**、**Codex**、**DeepSeek（`dsh`）**（含 CLI 与 Desktop）及 **Claude Code（`2.1.330` Plan OAuth，`C0-C4` 与 `R3` 全绿）**。Claude Code 三项边界（`C2` 放行、`Stop` 扩展键、`Q=120K` 上限）、`R3` 2 跳流式遥测/费用及 Windows CLI 路径详见 [INSTALL.md](INSTALL.md#claude-code-marketplace-template-live-verified-on-plan-oauth-21330)；基准图中的 `*Claude Desktop Code` 仅为无辅助单会话基线（[BENCHMARKS.md](BENCHMARKS.md#44-cross-ecosystem-client-parity--quadratic-prefix-tax-live_summary_v1json)）。

## 宿主支持矩阵

| 宿主环境 | 分层与默认剖面 | `v0.1.0` 验证状态 |
| --- | --- | --- |
| **Antigravity（`agy 1.5.15`）** | 原生 5 钩子 + Connect RPC（`antigravity-1m`，暂定 `75K/100K/120K`） | **已实机验证**（`agy plugin validate` 0 错 0 告警；Desktop 与 AGY CLI 对等） |
| **Codex（CLI 与 Desktop）** | T0 + T2（`codex-272k` / `codex-400k` / `codex-1m`，`inclusive`） | **已实机验证**（CLI P2/P3A/P3B `0` 压缩，Desktop 对等） |
| **DeepSeek（`dsh` CLI 与 Desktop）** | T0 + T1 + T2（`default`，`exclusive`，`--compact-limit`） | **已实机验证**（CLI P2/P3A/P3B 与 Desktop 对等） |
| **Claude Code（`2.1.330`）** | T0 + T1 + T2（`claude-200k` / `claude-1m`，三段缓存；锁 `75K/100K/120K`） | **已实机验证（Plan OAuth，`C0-C4` + `R3` 全绿）**（`C2` 放行 `Read(limit=60)`，`Stop` 扩展键 `outcome=success`，2 跳 T2 流式遥测/费用与 T1/T2 逐字一致已实证） |
| **Gemini CLI** | T0 + T1 + T2（`gemini-1m`，`AfterModel` 令牌采集） | **仅过离线契约**（待实机验证） |
| **Cursor / OpenCode / Cline** | T0 CLI + 结构兜底（`shared-128k` `51K/69K/83K`，`shared-64k` `21K/29K/35K`） | **T0 结构兜底**（`exit_gate`、`12` 轮或 `128 KiB` 工具输出） |

完整五列遥测矩阵、`fig-cross-platform` 架构图、双装去重与 `t2_loop.py` 参数见 [INSTALL.md](INSTALL.md#5-host-verification--github-topics-policy)；`Q/I/C/M` 公式与 SQLite WAL 四域租约设计见 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 安全机制与英文在线附录导航

Baton Relay 将全部跨会话文本视为**被动不可信数据**，每次渲染均以独立 128 位随机围栏（`<<<BATON_UNTRUSTED_DATA:<nonce> ...>>>`）包裹，并严格存放于仓库之外的 `BATON_STATE_DIR`；用户可在不执行下载物的前提下本地核验发行包：`python3 -B scripts/build_pyz.py --verify dist/baton.pyz`、`python3 -B scripts/build_dist.py --verify` 与 `gh attestation verify dist/baton.pyz --owner baton-relay`。

| 英文附录 / 参考文档 | 核心内容 |
| --- | --- |
| [BENCHMARKS.md](BENCHMARKS.md) | 5 张基准图、P2/P3A/P3B/Desktop 数据表、36 种子最坏情形审计、四档延迟与复现指南 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 单核布局、四域 SQLite CAS 互斥锁、Antigravity RPC 与钩子、T0/T1/T2 与 `Q/I/C/M` 闸门 |
| [INSTALL.md](INSTALL.md) | 供应链核验、Antigravity 与通用 Skill 安装、`fig-cross-platform` 与完整五列宿主矩阵 |
| [SECURITY.md](SECURITY.md) | 威胁模型、`fig-tamper-demo` 与 `baton.py demo` JSON、128 位围栏、回环 RPC 与泄露哨兵 |
| [RFC.md](RFC.md) | 向 Antigravity 提议四项原生平台原语的一页纸技术 RFC |
| [skills/baton-relay/references/PROTOCOL.md](skills/baton-relay/references/PROTOCOL.md) | 不可变快照与清单模式、确定性裁剪顺序及退出码定义（`0..7`） |

本项目依据 [Apache License, Version 2.0](LICENSE) 许可发布，详见 [NOTICE](NOTICE)。
