[English](README.md) | **简体中文**

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/banner-zh-light.svg">
    <img alt="Baton Relay：主动预瞄净窗接力" src="docs/assets/banner-zh-light.svg" width="680">
  </picture>
</div>

**让长程编码智能体告别线程内压缩失忆，每次都在洁净窗口满血接力。**

Baton Relay 在上下文退化前主动打包 <= 4 KB 确定性检查点，无缝移交至全新顶层会话；零仓库污染，完整架构与双层预瞄公式见 [ARCHITECTURE.md](ARCHITECTURE.md)。

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-clean-window-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-clean-window-zh-light.svg">
    <img alt="双层预瞄净窗接力与自动压缩对比" src="docs/assets/fig-clean-window-zh-light.svg" width="900">
  </picture>
</div>

*图 1：主动净窗接力与线程内自动压缩对比（按阶段与预瞄两次切棒，全程零压缩、峰值受控）。*

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-three-pillars-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-three-pillars-zh-light.svg">
    <img alt="Baton Relay 三大核心优势" src="docs/assets/fig-three-pillars-zh-light.svg" width="920">
  </picture>
</div>

## 为什么选择 Baton Relay（对比 `/clear` 与 `/compact`）

| 对比维度 | `/clear`（手动清空） | `/compact`（线程内摘要） | Baton Relay（`plan` + `pack` + `resume`） |
| --- | --- | --- | --- |
| **窗口洁净度** | 全新空窗口 | 持续增长的长线程叠加有损摘要 | 基于 `<= 4 KB` 有界快照在全新顶层窗口启动 |
| **约束留存** | 仅靠人工重新提示 | 早期规则随轮次衰减漂移 | 确定性 `Decisions` + `Next actions` + 原子单次认领 |
| **静默漂移拦截** | 无 | 无 | 发现 SHA-256、`HEAD` 或工作树漂移即刻拦截 |
| **有界重读** | 全文重读 | 摘要丢失行级细节后被迫重读 | 按 SHA-256 校验流式读取 `--focus` 切片（`<= 60` 行） |
| **仓库洁净度** | 洁净 | 洁净 | 零仓库写入（全部状态落盘仓外目录） |

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-token-savings-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-token-savings-zh-light.svg">
    <img alt="Baton Relay 实测省 Token 一览" src="docs/assets/fig-token-savings-zh-light.svg" width="920">
  </picture>
</div>

## 核心实测基准亮点

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-four-ai-robustness-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-four-ai-robustness-zh-light.svg">
    <img alt="跨生态算法稳健性：4 大 AI 家族（6 组客户端）对比 Baton Relay" src="docs/assets/fig-four-ai-robustness-zh-light.svg" width="920">
  </picture>
</div>

*图 2：跨生态算法稳健性横向对比（`journal-migration` 同题，四大 AI 家族六组客户端对比 `Codex/DSH T2` 接力；全员通过 `5/5` 盲测且产出完全一致的 `routes.json` SHA-256，其中 `*Claude Desktop Code` 仅为无辅助单会话基线）。*

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-benchmark-highlights-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-benchmark-highlights-zh-light.svg">
    <img alt="核心实测基准四维全景汇总" src="docs/assets/fig-benchmark-highlights-zh-light.svg" width="920">
  </picture>
</div>

*图 3：核心实测基准四维全景汇总（覆盖 4 大 AI 家族 6 组客户端、108 次真实 CLI 试次、252 次合成 SWE 试次及四档延迟核验，逐项附坦诚权衡与口径边界）。*

### 最优与最差实测优化边界（`live_summary_v1.json`）

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-optimization-bounds-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-optimization-bounds-zh-light.svg">
    <img alt="最优与最差实测优化边界（36 组真实配对种子）" src="docs/assets/fig-optimization-bounds-zh-light.svg" width="920">
  </picture>
</div>

*图 4：最优与最差实测优化边界（覆盖 36 组真实配对种子与桌面基线；绿点为 T2 增益，琥珀点为 `dsh` 局部反转；全程 `36/36` 零压缩并避免 `2/2` 次 Codex `C=64k` 超时）。*

> [!NOTE]
> **英文在线附录（完整数据与审计轨迹）**：全部 6 张基准图、完整 P2 / P3A / P3B / 六客户端表、36 种子最坏情形与反转审计、四档延迟方法学、合成消融与隐私分箱统计，详见 **[BENCHMARKS.md](BENCHMARKS.md)**。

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
> **实机验证范围（`v0.1.0`）**：端到端实机验证覆盖 **Antigravity（`agy 1.5.15`）**、**Codex**、**DeepSeek（`dsh`）**（含 CLI 与 Desktop）、**Claude Code（`2.1.330` Plan OAuth，`C0-C4` 与 `R3` 全绿）** 及 **Gemini CLI（`0.71.1`，`gemini-3.8-flash`，`G1-G4` 全绿）**。Gemini CLI 实机范围仅覆盖 `G1-G4`（Skill 发现、T1 `AfterModel` 与双 advisory、2 跳 T2 接力及 `2.69s` 看门狗清理进程树），不含 108 次 CLI 基准试次（`live_summary_v1.json` 仍为 Codex CLI 与 `dsh`）。Claude Code 边界（`C2` 放行、`Stop` 扩展键、`Q=120K` 上限）、`R3` 2 跳流式遥测/费用详见 [INSTALL.md](INSTALL.md#claude-code-marketplace-template-live-verified-on-plan-oauth-21330)；基准图中的 `*Claude Desktop Code` 仅为无辅助单会话基线（[BENCHMARKS.md](BENCHMARKS.md#44-cross-ecosystem-client-parity--quadratic-prefix-tax-live_summary_v1json)）。

## 宿主支持矩阵

| 宿主环境 | 分层与默认剖面 | `v0.1.0` 验证状态 |
| --- | --- | --- |
| **Antigravity（`agy 1.5.15`）** | 原生 5 钩子 + Connect RPC（`antigravity-1m`，暂定 `75K/100K/120K`） | **已实机验证**（`agy plugin validate` 0 错 0 告警；Desktop 与 AGY CLI 对等） |
| **Codex（CLI 与 Desktop）** | T0 + T2（`codex-272k` / `codex-400k` / `codex-1m`，`inclusive`） | **已实机验证**（CLI P2/P3A/P3B `0` 压缩，Desktop 对等） |
| **DeepSeek（`dsh` CLI 与 Desktop）** | T0 + T1 + T2（`default`，`exclusive`，`--compact-limit`） | **已实机验证**（CLI P2/P3A/P3B 与 Desktop 对等） |
| **Claude Code（`2.1.330`）** | T0 + T1 + T2（`claude-200k` / `claude-1m`，三段缓存；锁 `75K/100K/120K`） | **已实机验证（Plan OAuth，`C0-C4` + `R3` 全绿）**（`C2` 放行 `Read(limit=60)`，`Stop` 扩展键 `outcome=success`，2 跳 T2 流式遥测/费用与 T1/T2 逐字一致已实证） |
| **Gemini CLI（`0.71.1`）** | T0 + T1 + T2（`gemini-1m` `separate_input` 窗口；`AfterModel` `included_in_input` 采集） | **已实机验证（`G1-G4` 全绿）**（Skill 发现、`AfterModel` `10,605 -> 22,823` 与双 advisory、2 跳 T2 与 `2.69s` 看门狗；不含 108 次 CLI 基准） |
| **Cursor / OpenCode / Cline** | T0 CLI + 结构兜底（`shared-128k` `51K/69K/83K`，`shared-64k` `21K/29K/35K`） | **T0 结构兜底**（`exit_gate`、`12` 轮或 `128 KiB` 工具输出） |

完整五列遥测矩阵、`fig-cross-platform` 架构图、双装去重与 `t2_loop.py` 参数见 [INSTALL.md](INSTALL.md#5-host-verification--github-topics-policy)；`Q/I/C/M` 公式与 SQLite WAL 四域租约设计见 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 安全机制与英文在线附录导航

Baton Relay 将全部跨会话文本视为**被动不可信数据**，每次渲染均以独立 128 位随机围栏（`<<<BATON_UNTRUSTED_DATA:<nonce> ...>>>`）包裹，并严格存放于仓库之外的 `BATON_STATE_DIR`；用户可在不执行下载物的前提下本地核验发行包：`python3 -B scripts/build_pyz.py --verify dist/baton.pyz`、`python3 -B scripts/build_dist.py --verify` 与 `gh attestation verify dist/baton.pyz --owner baton-relay`。

| 英文附录 / 参考文档 | 核心内容 |
| --- | --- |
| [BENCHMARKS.md](BENCHMARKS.md) | 6 张基准图、P2/P3A/P3B/Desktop 数据表、36 种子最坏情形审计、四档延迟与复现指南 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 单核布局、四域 SQLite CAS 互斥锁、Antigravity RPC 与钩子、T0/T1/T2 与 `Q/I/C/M` 闸门 |
| [INSTALL.md](INSTALL.md) | 供应链核验、Antigravity 与通用 Skill 安装、`fig-cross-platform` 与完整五列宿主矩阵 |
| [SECURITY.md](SECURITY.md) | 威胁模型、`fig-tamper-demo` 与 `baton.py demo` JSON、128 位围栏、回环 RPC 与泄露哨兵 |
| [RFC.md](RFC.md) | 向 Antigravity 提议四项原生平台原语的一页纸技术 RFC |
| [skills/baton-relay/references/PROTOCOL.md](skills/baton-relay/references/PROTOCOL.md) | 不可变快照与清单模式、确定性裁剪顺序及退出码定义（`0..7`） |

本项目依据 [Apache License, Version 2.0](LICENSE) 许可发布，详见 [NOTICE](NOTICE)。
