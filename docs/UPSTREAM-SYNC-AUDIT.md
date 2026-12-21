# OpenSmash-Lite 上游同步审计

> **基线标记（2026-12-21）**：机读清单见 [upstream-baseline.json](upstream-baseline.json)，本地 Git 标签为 `upstream-sync/v0.6.3`，日常排查与增量筛选使用 `tools/dev/upstream_tracker.py`。详见文末第 8 节。

2026-12-20 已在 `D:\opensmash\OpenSmash-Lite` 的 `main` 上完成三批本地移植。第 1 至 4 节保留移植前的盘点和候选项，实际采纳范围见第 6 节。

**保留全部 online / 联机相关代码实现，供后续改进联机体验。** 新安装或空配置仍写入 `online_server.txt = off`，已有选择不覆盖。保留 Yuzu Room UI、`net_yuzu.c`、`net_yuzu_wire.c`、LAN、直连、私房、rollback（`hle_rb_*`）、NEX、大厅、`net_relay.c`、`net_region.c`、`net_nex_ranked.c` 和 `net_results.c`。Yuzu 继续强制 `SSBU_RB=0`，保留 `tools/skyline.py prepare`。

**默认关闭、后续只剥离非联机生态。** 范围包括 Discord/RPC、社区账号授权、PLAY/NEWS/社区页、排位/Mastery/成就面板、HDR 商店及专属启动器、上游强制自动更新。混合模块先分离界面与协议，保留联机所需的身份、匹配、排名通信和战果处理。

## 1. 移植前的比较快照

本节固定比较 `6ce011f2` 和本地已获取的 `upstream/main`（`8bf99afd`），数字不随本轮提交更新。

| 项目 | 结果 |
| --- | --- |
| 移植前 main | 6ce011f2，M1 独立离线基线。Yuzu 集成基线是 ab796501 |
| merge-base | 066ca1ea，正好是上游 v0.5.9，提交时间 2026-12-11 14:35:00 +0100 |
| 审计时 upstream/main | 8bf99afd，提交时间 2026-12-18 00:46:09 +0100 |
| 上游领先 | 157 个提交。first-parent 62 个，非 merge 提交 132 个 |
| 本地独有 | 3 个提交，包含 Yuzu 集成保存提交、ab796501 和 M1 提交 |
| 日期跨度 | 约 6 天 10 小时 |
| 新正式版本 | v0.6.0、v0.6.1、v0.6.2、v0.6.3，共 4 个 |
| 版本提交量 | 109、6、19、23 个，分别对应 v0.5.9 到 v0.6.0、v0.6.0 到 v0.6.1、v0.6.1 到 v0.6.2、v0.6.2 到 v0.6.3 |
| 变更规模 | main...upstream/main 约 201 个路径，新增 17,243 行，删除 1,321 行 |

前次审计运行了 `git fetch upstream --tags`。当时远端 main、v0.6.3 和 launcher-main 都指向 8bf99afd。由于本地已有一个不同对象的 launcher-main 标签，Git 拒绝覆盖这一枚标签并返回 1。其余远端分支和 v0.6.0 至 v0.6.3 已拉到本地。这个标签冲突没有影响 main 和正式版本盘点。

## 2. A 类候选，核心修复

### 图形和性能

| 建议 | 提交 | 模块 | 实际好处 |
| --- | --- | --- | --- |
| 强烈建议 | 69ba254e | runtime/gpu_d3d11.c | 修复异步纹理解码替换时提前释放 D3D11 view 的崩溃。上游说明中 Linux/DXVK 重赛长测由 12/459 降到 0/473。 |
| 强烈建议 | bd3d6d73、fb558a92 | runtime/gpu_vk.c | NVIDIA 驱动编译某条 Vulkan 管线会直接崩溃。现在把确认会崩的管线写入缓存，下一次自动跳过，玩家可以继续玩。代价是对应特效可能不显示。 |
| 强烈建议 | 80fe29dd | runtime/gpu_display.c、runtime/gpu_menu.c | 离线战斗可以开 120/240 FPS，菜单仍锁 60 FPS，避免菜单速度异常。 |
| 建议 | 43157551、bdb0701f、dd97bd28 | Linux DXVK/Mesa 缓存、ShaderWarm | 修复损坏缓存，减少首次编译和首次进场卡顿，warm pass 会持续保存进度。 |

### 崩溃、稳定性和诊断

| 建议 | 提交 | 模块 | 实际好处 |
| --- | --- | --- | --- |
| 强烈建议 | 309472e2 | runtime/hle_rb_core.c、runtime/debug_watchdog.c | 首次在线设置的名字标签搜索可能持续数秒，旧逻辑会误报冻结。现在把它当成正常等待，并在报告里写出线程正在等什么。 |
| 强烈建议 | da4a6dc9、c1929eb5 | runtime/hle_rb_core.c、退出提示测试 | Battle Arena 和 Local Wireless 正常结束后不再假报对手断线或错误退回菜单。规则放回 .c 也减少无意义的 Linux/macOS 全量重编译。 |
| 强烈建议 | 67b17ce2 | runtime/hle_rb_core.c | Quickplay 回滚正常结束时不再错误出现 -989 Connection error。 |
| 建议 | db7f0d65 | runtime/net_relay.c | 中继拒绝日志限频，首次显示，之后每 10 分钟汇总一次。 |
| 有条件建议 | 8ad123fa | hle_rb_autodelay.h、hle_rb_core.c、hle_rb_net.c | Auto 输入延迟按网络抖动和本机回滚成本动态取 2 到 7 帧。对原生 rollback 有价值，Yuzu 模式必须保持关闭。 |

### 重编译器、HLE 和 Windows 体验

| 建议 | 提交 | 模块 | 实际好处 |
| --- | --- | --- | --- |
| 强烈建议 | 4df38b92 | tools/lift_simd.py | 补齐 shadd、uhadd、sqdmulh 等 SIMD 指令。ARCropolis Mod 管理器预览用到它们，旧版会 guest trap 后崩溃。 |
| 强烈建议 | ea1dd1b5 | runtime/hle_fs.c、runtime/hle_hooks.c、runtime/host.c | 支持 ARCropolis 的只读 arc 文件系统，并让后装 hook 正确串到先装 callback 后面。 |
| 建议 | 5b2865a3 | runtime/hle_skyline.c | Inline hook 表从 512 扩到 4096，并在满时明确报错。HDR 约有 600 个 hook。 |
| 建议 | 2fdce749 | tools/cc.py、tools/codec_libs.py | Windows 路径含中文、日文或其他非 ASCII 字符时，clang-cl 和 llvm-lib 仍能正确读取响应文件。 |
| 建议 | 42573e39 | tools/modcache.py | 杀毒软件或搜索索引器短暂占用文件时，替换动作重试数秒。 |
| 强烈建议 | ff05cab0、0c9cdc49 | 安装脚本、更新窗口、更新锁 | Defender、Smart App Control、旧锁、游戏文件占用和磁盘空间不足都给出明确原因，并支持清理后重试。 |
| 强烈建议 | 11a3d3ae、1b03b262 | tools/nro_repair.py、tools/arc.py、tools/build_game.py、FileCheck.cs | dump/nro 中的 fighter 文件被清理软件删掉后，校验发现缺失后，构建从 data.arc 恢复。 |
| 强烈建议 | 6762fb80、32950e15 | tools/gamefiles.py、tools/nca.py | 游戏包截断、选错成另一款游戏、补丁所需 base 不完整时，在编译前直接说清楚。 |

## 3. B 类候选，Mod、Skyline 和底层依赖

### 零编译 Mod 的实际进展

上游没有把所有代码 Mod 变成零编译。普通资产 Mod 仍是现有 mods.py 的 overlay、VFS、槽位、参数和资源合并路径。

上游新增的主要是 HDR 专用工作区。393a3ca5、bb226d4b、tools/arc_workspace.py、tools/hdr.py、tools/hdr_motion.py 让 HDR 文件进入独立 ARCropolis workspace，Play Modded 不再误载 HDR，Play HDR 只加载 HDR。切换 workspace 不需要重新 apply 或重链，motion_patch.yaml 会提前烘焙进 mods/hdr-motion。这个模式隔离值得借鉴，但 HDR 依赖大型外部包和专门插件，不适合整套成为独立版默认流程。

从相关提交中可单独移植以下四项。

- 716050ba 修复 Windows 插件链接时丢失 ssbu_game.dll 的问题。
- ea1dd1b5 的 rt_hook_route 让后装 hook 正确跟随先装 callback，减少插件互相覆盖。
- 11a3d3ae 的 nro_repair.py 处理被清理软件删掉的 fighter NRO。
- bb226d4b 的 std_plugins.outdated() 能识别旧 Smashline 1.x 并重拉 2.0.0。

重要核对结果是，当前本地 main 已经有 tools/skyline.py prepare 命令，来源是本地 Yuzu 集成提交 da74889b，不是 upstream/main 新增内容。不要重复拿一个同名功能。

### 六个标准依赖的状态

| 依赖 | 上游状态 | 判断 |
| --- | --- | --- |
| libarcropolis | 外部 4.1.1 NRO，仍负责 VFS、workspace 和 Mod 菜单 | 可拿 hle_fs.c 的 arc 适配，未原生替代 |
| libparam_config | 标为 native，但只覆盖有限参数查询和现有 TOML/槽位逻辑 | 不是完整 ParamConfig API |
| libthe_csk_collection | 外部 6.0.1，通过端口表适配 13.0.5 | 可复用版本和端口检测，未原生内置 |
| libone_slot_eff | 外部 13.0.5 build | 只能借鉴常用槽位规则 |
| libsmashline_plugin | 外部 Smashline 2.0.0，能识别旧 1.x 并重拉 | 版本检测值得拿，本体仍是外部依赖 |
| libnro_hook | 外部 0.4.0 | 可拿兼容性检测和测试，未完整内置 |

结论是，上游没有完成六个标准依赖的整体原生内置，也没有消除缺 hook slot 时需要重新生成模块 C 的限制。HDR 下载、更新、专属 Quickplay、启动卡片、预设编辑器和社区插件安装流程都太重，建议跳过整套，只抽通用小块。

## 4. C 类候选，Yuzu、直连、LAN 和 rollback

merge-base 到 upstream/main 没有发现 runtime/net_yuzu.c 或 runtime/net_yuzu_wire.c 的功能性改动，也没有新的 Yuzu 协议、LAN 握手或直连传输实现。Yuzu 相关变化主要是上游 PLAY 页面重排和启动前插件准备。

所以不要替换我们当前 Yuzu 实现。保留现有 SSBU_RB=0 强制兼容逻辑和 Yuzu UI 契约即可。上游仍有一些原生 rollback 改动可以单独参考。

- 8ad123fa 改善原生 rollback 的 Auto 输入延迟。Yuzu 显式关闭 rollback，不能当作 Yuzu 修复。
- da4a6dc9、c1929eb5 修复 Battle Arena 和 Local Wireless 正常结束后的假断线及错误退出。
- 67b17ce2 修复 Quickplay 回滚正常结束后的 -989。
- db7f0d65 限制 relay 拒绝日志。
- 7ebb2d46 把 rollback UDP 和 UPnP 扩到 Linux，但 21fca44b、3101ab0f 又把 Linux 默认回滚关闭，仅允许 SSBU_RB_LINUX=1 测试。独立版的 Yuzu/LAN 路线不建议整组搬入。

此组没有需要替换 net_yuzu.c、net_yuzu_wire.c 或 Yuzu 房间 UI 的补丁。本轮仅取原生 rollback 结束处理和诊断日志，Auto 输入延迟单独评估。

## 5. 未采纳的范围

不合入新的 PLAY/NEWS/PROFILE、排位与成就展示、Discord 授权、HDR 商店和强制更新入口。保留现有大厅、联机票据、NEX、排位协议和结果上报实现。原审计中另列的 Linux 缓存与预热（`43157551`、`bdb0701f`、`dd97bd28`）、安装与更新窗口（`ff05cab0`、`0c9cdc49`）以及 Linux 回滚平台改动也不在本轮范围。

## 6. 实际移植与冲突处理

用 Lite 本地对象逐笔执行 `git show`，按文件与代码段移植。各批的差异可用 `git show <本地提交>` 复核。没有覆盖启动器、Discord、Yuzu 或 M1 的默认开关。

| 本地提交 | 上游来源 | 处理结果 |
| --- | --- | --- |
| `c7380a04` | `69ba254e`、`bd3d6d73`、`fb558a92`、`80fe29dd` | 修复 D3D11 资源生命周期和 Vulkan 崩溃管线缓存。Windows 高帧率限离线战斗，菜单、联机 60 FPS。按本地上下文应用 `gpu_menu.c` 的两行文案，无须替换 Yuzu 逻辑 |
| `c7380a04` | `4df38b92`、`5b2865a3`、`2fdce749`、`42573e39` | 预览 SIMD、inline hook 容量与满表日志、Unicode 响应文件和替换重试。保留探测与归档的编码修复，排除安装器及更新软检查 |
| `c7380a04` | `6762fb80`、`32950e15`、`11a3d3ae`、`1b03b262` | 扫描与命令行构建共用游戏及截断检查，文件校验触发缺失或空 fighter 的恢复。保留插件行，跳过平台过滤、Arena 日志测试和更新流程 |
| `c7380a04` | `309472e2`、`da4a6dc9` 的等待标注 | 名字标签搜索暂停冻结检测，复用可读区间。只有后者涉及 `debug_watchdog.c`，按职责拆分 |
| `f9343539` | `ea1dd1b5`、`716050ba`、`bb226d4b` | 只读 `arc:`、`rt_hook_route` 及声明和测试、保留 `ssbu_game.dll`、旧 Smashline 检测与通用刷新。保持 `skyline.py prepare`，排除 HDR 工作区、队列、启动卡片与商店 |
| `04255862` | `da4a6dc9` 的结束逻辑、`c1929eb5`、`67b17ce2`、`db7f0d65` | 排除房间正常静默，限定 Arena `-984`、Quickplay 回滚 `-989` 的过滤条件，中继同原因拒绝每十分钟汇总。取最终 C 文件规则，跳过 `quit_notice.h` 的往返修改 |

`8ad123fa`（Auto 输入延迟）未移植，保留供后续联机/回滚改进按需评估。所有代码批次都保留 GPL-3.0 的 `LICENSE` 和 `NOTICE.md`。未执行 push，`remote.upstream.pushurl` 保持 `DISABLED`。

## 7. 实测与限制

- Python 合跑 249 项，通过 241 项，跳过 8 项。另跑 Yuzu 房间、协议、菜单和启动器 38 项全部通过。8 项为 POSIX 文件系统 4 项、跨平台编译 1 项、Apple Silicon 3 项。Core 652 项和 Yuzu UI 31 项通过，最终失败 0 项。
- Windows AVX2 普通与 `--game-dll` 模拟构建均通过，DLL 已加载。另以独立 C 测试验证 Vulkan 自动缓存写入和 relay 日志时间边界。
- 未覆盖 SDL3 手柄、真实 GPU 长测、真实 Mod 组合或公网对战。前文 D3D11 重赛数字来自上游说明。环境调整、警告与测试清单详见 [实施状态](FORK-STATUS.md)。

## 8. 机读基线与后续跟进流程

为避免后续跟进上游时重复盘点或误搬已剥离功能，仓库在 `2026-12-21` 建立了覆盖 `v0.5.9..v0.6.3`（`066ca1ea..8bf99afd`）全部 **132 个非 merge 提交**的机读基线：

| 项目 | 值 |
| --- | --- |
| 基线清单 | [docs/upstream-baseline.json](upstream-baseline.json)（`schema: 1`） |
| 检查工具 | [tools/dev/upstream_tracker.py](../tools/dev/upstream_tracker.py)（纯标准库、只读） |
| 分叉基点 | `066ca1ea`（`v0.5.9`，2026-12-11） |
| 已审计上游 | `8bf99afd`（`v0.6.3`，2026-12-18） |
| 本地基线标签 | `upstream-sync/v0.6.3`（仅本地 annotated tag，不推送） |
| 覆盖统计 | `backported: 14`、`partial: 6`、`deferred: 19`、`skipped: 93` |

### 日常跟进命令

```powershell
# 1. 拉取上游最新提交（upstream 推送地址保持 DISABLED）
git fetch upstream --tags

# 2. 查看当前基线覆盖与上游领先量
python -B tools/dev/upstream_tracker.py status

# 3. 列出未覆盖项：新增上游提交 + 待评估（deferred）+ 部分移植（partial）
#    工具会自动标记 likely-skip:stripped 与 conflict-risk:<受保护路径>
python -B tools/dev/upstream_tracker.py pending

# 4. 按状态 / 分类 / 版本筛选基线清单
python -B tools/dev/upstream_tracker.py list --status deferred
python -B tools/dev/upstream_tracker.py list --status partial --category mod-pipeline

# 5. 每次更新 docs/upstream-baseline.json 后校验完整性（100% 覆盖、无漏记、引用有效）
python -B tools/dev/upstream_tracker.py verify
```

### 后续迁移后如何推进基线

1. 将已采纳、部分采纳、暂缓或确认跳过的上游新提交补录进 `docs/upstream-baseline.json` 的 `commits`，并推进 `audited_commit` / `audited_tag` / `audited_date` 与 `lite_head_at_baseline`。
2. 运行 `python -B tools/dev/upstream_tracker.py verify` 确认无遗漏和无效本地提交引用。
3. 提交基线变更后打新的本地标签（例如 `git tag -a upstream-sync/v0.6.4 -m "..."`），旧标签保留作为历史里程碑。
