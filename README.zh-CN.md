[English](README.md) | **简体中文**

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/banner-zh-light.svg">
    <img alt="Baton Relay：主动预瞄净窗接力" src="docs/assets/banner-zh-light.svg" width="680">
  </picture>
  <p>作者原创：<a href="https://github.com/yts8885">@yts8885</a> &middot; 官方 B 站：<a href="https://space.bilibili.com/163160">yts8885（UID：163160）</a> &middot; <a href="https://www.bilibili.com/video/BV1wakvz4EtA/">中文讲解视频（BV1wakvz4EtA）</a></p>
</div>

**让长程 AI 编码告别越聊越笨与压缩失忆，始终在干净窗口满血接力。**

跑复杂长任务时，AI 对话越长越慢、越聊越忘事，触发自动压缩更常丢掉关键进度。Baton Relay 会在对话退化前主动切进全新干净会话无缝续跑，免去手动重建上下文且零仓库污染，让智能体全程保持刚开新对话时的清醒与精准，同时大幅省下重复上下文开销。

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

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-vs-comparison-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-vs-comparison-zh-light.svg">
    <img alt="为什么选择 Baton Relay：对比 /clear 与 /compact" src="docs/assets/fig-vs-comparison-zh-light.svg" width="920">
  </picture>
</div>

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-token-savings-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-token-savings-zh-light.svg">
    <img alt="Baton Relay 实测省 Token 一览" src="docs/assets/fig-token-savings-zh-light.svg" width="920">
  </picture>
</div>

## 快速安装

- **让 AI 帮我安装（推荐）**：直接复制发给你的 AI 编码助手：“请按 `https://github.com/baton-relay/baton-relay` 的 `INSTALL.md` 第 1 节帮我安装并校验 Baton Relay（先 `--dry-run` 再安装并 `--verify`）。”
- **原生支持 Antigravity**：直接安装本仓库（`agy plugin install https://github.com/baton-relay/baton-relay`），或下载 Release 中的 `antigravity-plugin.zip` 解压后执行 `agy plugin install ./antigravity-plugin`，即可启用原生 5 钩子生命周期集成（经 `launch_hook.cmd` 跨平台启动）、大文件读取提示与受控自动接力（自动派发需显式启用并受空闲白名单保护，无 token 遥测时回落 T0 结构边界）。
- **通用 Skill 支持其他 AI 客户端**（Claude Code、Codex、Gemini CLI、DeepSeek、Cursor 等）：运行 `python3 -B scripts/install.py --host <host> [--with-hooks]`，或把 `skills/baton-relay/` 复制到客户端 `skills/` 目录；详情见 [INSTALL.md](INSTALL.md)。

## 运行机制

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fig-mechanism-flow-zh-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/fig-mechanism-flow-zh-light.svg">
    <img alt="Baton Relay 四步闭环运行机制流程图" src="docs/assets/fig-mechanism-flow-zh-light.svg" width="920">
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

## 主流模型与客户端支持矩阵

| 模型与客户端 | 分层与默认剖面 | 验证状态 |
| --- | --- | --- |
| **Antigravity（`agy 1.5.15` / `1.5.21`）** | 原生 5 钩子（`launch_hook.cmd`）+ Connect RPC（`antigravity-1m`，暂定 `75K/100K/120K`，无 token 遥测时回落 T0 结构边界） | **已实机验证**（`agy 1.5.21` 17/17 钩子往返与严格 `protojson` 通过；`dist` 包裸 `--strict` 0 错 0 告警；Desktop 与 AGY CLI 对等；受控 `Stop` 派发与 `--reconcile` 对账） |
| **Codex（CLI 与 Desktop）** | T0 + T2（`codex-272k` / `codex-400k` / `codex-1m`，`inclusive`） | **已实机验证**（CLI P2/P3A/P3B `0` 压缩，Desktop 对等） |
| **DeepSeek（`dsh` CLI 与 Desktop）** | T0 + T1 + T2（`default`，`exclusive`，`--compact-limit`） | **已实机验证**（CLI P2/P3A/P3B 与 Desktop 对等） |
| **Claude Code（`2.1.330`）** | T0 + T1 + T2（`claude-200k` / `claude-1m`，三段缓存；锁 `75K/100K/120K`） | **已实机验证（Plan OAuth，`C0-C4` + `R3` 全绿）**（`C2` 放行 `Read(limit=60)`，`Stop` 扩展键 `outcome=success`，2 跳 T2 流式遥测/费用与 T1/T2 逐字一致已实证） |
| **Gemini CLI（`0.71.1`）** | T0 + T1 + T2（`gemini-1m` `separate_input` 窗口；`AfterModel` `included_in_input` 采集） | **已实机验证（`G1-G4` 全绿）**（Skill 发现、`AfterModel` `10,605 -> 22,823` 与双 advisory、2 跳 T2 与 `2.69s` 看门狗；不含 108 次 CLI 基准） |
| **Cursor / OpenCode / Cline** | T0 CLI + 结构兜底（`shared-128k` `51K/69K/83K`，`shared-64k` `21K/29K/35K`） | **T0 结构兜底**（`exit_gate`、`12` 轮或 `128 KiB` 工具输出） |

范围与说明：Gemini CLI 实机范围覆盖 `G1-G4`（不含 108 次 CLI 基准），基准图中的 `*Claude Desktop Code` 为无辅助单会话对等基线（[BENCHMARKS.md](BENCHMARKS.md#44-cross-ecosystem-client-parity--quadratic-prefix-tax-live_summary_v1json)）；完整五列遥测矩阵、Claude Code 边界与 `t2_loop.py` 参数见 [INSTALL.md](INSTALL.md#4-host-verification--github-topics-policy)，`Q/I/C/M` 公式与 SQLite WAL 四域租约见 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 安全机制与英文在线附录导航

Baton Relay 将全部跨会话文本视为**被动不可信数据**，每次渲染均以独立 128 位随机围栏（`<<<BATON_UNTRUSTED_DATA:<nonce> ...>>>`）包裹，并严格存放于仓库之外的 `BATON_STATE_DIR`；用户可在不执行下载物的前提下本地核验发行包：`python3 -B scripts/build_pyz.py --verify dist/baton.pyz`、`python3 -B scripts/build_dist.py --verify` 与 `gh attestation verify dist/baton.pyz --owner baton-relay`。

| 英文附录 / 参考文档 | 核心内容 |
| --- | --- |
| [BENCHMARKS.md](BENCHMARKS.md) | 6 张基准图、P2/P3A/P3B/Desktop 数据表、36 种子最坏情形审计、四档延迟与复现指南 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 单核布局、四域 SQLite CAS 互斥锁、Antigravity RPC 与钩子、T0/T1/T2 与 `Q/I/C/M` 闸门 |
| [INSTALL.md](INSTALL.md) | AI 辅助安装器（`scripts/install.py`）、路径速查、`fig-cross-platform`、五列矩阵与供应链核验 |
| [SECURITY.md](SECURITY.md) | 威胁模型、`fig-tamper-demo` 与 `baton.py demo` JSON、128 位围栏、回环 RPC 与泄露哨兵 |
| [RFC.md](RFC.md) | 向 Antigravity 提议四项原生平台原语的技术 RFC |
| [CHANGELOG.md](CHANGELOG.md) | `v0.1.2`（多车道 `L<n>#<s>` 短码寻址与正交 SQLite WAL `v2` 内核）、`v0.1.1` 与 `v0.1.0` 版本更新说明 |
| [skills/baton-relay/references/PROTOCOL.md](skills/baton-relay/references/PROTOCOL.md) | 不可变快照与清单模式、多车道寻址、确定性裁剪顺序及退出码定义（`0..7`、`20`、`21`） |

## 作者与官方渠道

Baton Relay 由 GitHub 用户 [@yts8885](https://github.com/yts8885) 独立原创设计与维护；官方中文讲解与实测演示视频已发布于 B 站：[BV1wakvz4EtA](https://www.bilibili.com/video/BV1wakvz4EtA/)（官方频道：[yts8885，UID：163160](https://space.bilibili.com/163160)）。

## 致谢

特别感谢 GitHub 用户 [@YimingYang23](https://github.com/YimingYang23) 的大力帮助与支持。

本项目依据 [Apache License, Version 2.0](LICENSE) 许可发布，详见 [NOTICE](NOTICE)。
