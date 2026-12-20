# OpenSmash-Lite 实施状态

2026-12-20 在 `D:\opensmash\OpenSmash-Lite` 的 `main` 完成三批本地移植。Yuzu 集成基线为 `ab796501`，M1 基线为 `6ce011f2`。比对使用 Lite 已有的 `upstream/main` 快照 `8bf99afd`，逐笔用 `git show` 选取差异。没有合并上游整条分支，也没有推送。

## 保留范围与离线默认

**保留全部 online / 联机相关代码实现，供后续改进联机体验。** 新安装或空配置仍写入 `online_server.txt = off`，已有选择不覆盖。保留 Yuzu Room UI、`net_yuzu.c`、`net_yuzu_wire.c`、LAN、直连、私房、rollback（`hle_rb_*`）、NEX、大厅、`net_relay.c`、`net_region.c`、`net_nex_ranked.c` 和 `net_results.c`。Yuzu 继续强制 `SSBU_RB=0`，保留 `tools/skyline.py prepare`。

**默认关闭、后续只剥离非联机生态。** 范围包括 Discord/RPC、社区账号授权、PLAY/NEWS/社区页、排位/Mastery/成就面板、HDR 商店及专属启动器、上游强制自动更新。混合模块先分离界面与协议，保留联机所需的身份、匹配、排名通信和战果处理。

M1 的 `OpenSmash.Core/StandaloneMode.cs` 继续用 `SSBU_STANDALONE_ECOSYSTEM=1` 显式开启既有生态入口。Avalonia、WinForms、Web 启动器与 runtime 的离线默认保持不变。保留 GPL-3.0 的 `LICENSE` 和 `NOTICE.md`。

## 三批提交与裁剪

### 1. 稳定性、图形与文件保护 · `c7380a04`

- `69ba254e` 延迟释放异步解码替换的 D3D11 纹理和视图。`bd3d6d73`、`fb558a92` 在驱动编译器崩溃且只有一个候选时写入 `vulkan_skip_auto.txt`，下次跳过。相关特效可能缺失，可删除该缓存重试，或用 `SSBU_VK_AUTO_SKIP=0` 禁用读写。
- `80fe29dd` 将 Windows 的 120/240 FPS 限在离线战斗，菜单、联机、影片及 run-ahead 维持 60。帧率判断落在 `gpu_display.c`，`gpu_menu.c` 按本地上下文只改两行提示，Yuzu 菜单未被覆盖。新增实际编译的帧率切换测试。
- `4df38b92` 补齐预览解码的 SIMD 折半加减和饱和高位乘法，增加执行生成 C 的测试。`5b2865a3` 把 inline hook 表从 512 扩到 4096，满表时记录遗漏地址。
- `2fdce749` 只取响应文件逻辑，覆盖 clang-cl、llvm-lib、编译器探测和 vkd3d 归档。排除安装器、更新后放宽编译器检查及其测试。`42573e39` 在替换生成文件遇到临时占用时有限重试。
- `6762fb80`、`32950e15` 检查包截断、选错游戏和补丁依赖的 base 截断。Lite 将检查复用到直接调用 `build_game.py` 的路径，保留压缩包例外。
- `11a3d3ae`、`1b03b262` 只恢复缺失或空的 fighter NRO。文件校验和 `skyline.needs_build` 提示重建，构建时从 `data.arc` 按原名原子替换，保留 `bases.txt` 中的地址和插件行。跳过删除插件行、其他平台的构建过滤、更新器和 Arena 日志断言。未更改 `prepare`。
- `309472e2` 仅改 `hle_rb_core.c`，首次名字标签搜索减少重复查询并成对暂停、恢复冻结检测。`debug_watchdog.c` 和设置步骤的等待标注实际来自 `da4a6dc9`，在本批单独抽取。

### 2. Mod 与 Skyline · `f9343539`

- `ea1dd1b5` 仅取 `hle_fs.c` 的只读 `arc:` 挂载、`hle_hooks.c` 和 `host.c` 的 `rt_hook_route` 串联，以及必需的 `hookable.h` 声明。同步移植 `tools/dev/fstest.c` 和 `test_hookable.py`，增加 Windows clang-cl 编译分支，实际执行嵌套回调测试。
- `716050ba` 依据现有 DLL、构建记录或发布标签保留 Windows `--game-dll` 链接方式。原来单文件的普通构建保持原状。
- `bb226d4b` 仅取 `std_plugins.outdated()`、构建原因检查和已有插件获取流程中的旧版刷新。通过缺少 `smashline_replace_fighter_vtable` 识别旧版，显式获取或构建插件时按原有校验获取 2.0.0。用模拟下载测试旧版、新版和失败保留。排除 HDR workspace、队列、商店、专属启动器、PLAY 入口及专用探测提示。

### 3. 联机结束判定与中继日志 · `04255862`

- `da4a6dc9` 的其余对局结束逻辑与 `c1929eb5` 采用最终布局，规则留在 `hle_rb_core.c`，跳过先改后还原的 `quit_notice.h`。Battle Arena 和 Local Wireless 正常结束不因房间暂时静默触发断线提示。仅在正常结束后、特定来源且链路健康时抑制 Arena 的 `-984`。
- `67b17ce2` 结合对端 LEFT 消息、结束帧、错误来源和链路状态过滤 Quickplay 双人回滚正常结束的 `-989`，保留真实断线处理。`db7f0d65` 首次拒绝或原因变化立即记录，相同原因每十分钟汇总。
- `8ad123fa`（Auto 输入延迟）本轮未合入，**保留供后续联机/回滚改进按需评估**。未改变 Yuzu 协议、启动参数或回滚开关。

## 本轮实测

工作目录为 `D:\opensmash\OpenSmash-Lite`。全部 Python 测试使用 `D:\opensmash\OpenSmash-Ultimate\.venv\Scripts\python.exe -B -m unittest`，子进程继承 `PYTHONDONTWRITEBYTECODE=1`。只调用该解释器，未对 Ultimate 执行 Git 操作或写入。仅在测试进程中配置 MSYS2 UCRT64 clang-cl、MSVC 14.42 和 Windows SDK 10.0.22621.0。Yuzu 依赖由 Lite 自带的 `tools/yuzu_client_deps.py` 按固定版本和摘要在本地构建，未纳入版本控制。

| 测试范围 | 通过 | 跳过 | 失败 |
| --- | ---: | ---: | ---: |
| `test_codec_libs`、`test_gamefiles`、`test_vk_stack_landing`、`test_inline_hook_table`、`test_modcache_replace`、`test_nro_repair`、`test_arc_table`、`test_build_game`、`test_nca_containers` | 142 | 0 | 0 |
| `test_lift_simd`、`test_renderer_option` | 17 | 0 | 0 |
| `test_fs_journal`、`test_hookable`、`test_weblauncher.LinuxMods.test_plugin_link_on_windows_keeps_the_game_library`、全部 `test_skyline*.py` | 50 | 8 | 0 |
| `test_standalone_defaults`、`test_launcher_defaults`、`test_online_ban_off`、`test_quit_notice` | 32 | 0 | 0 |
| `test_yuzu_wire`、`test_yuzu_launcher`、`test_yuzu_client`、`test_yuzu_menu` | 38 | 0 | 0 |
| **Python 合计** | **279** | **8** | **0** |
| `dotnet run --project tests/core/OpenSmash.Core.Tests.csproj -c Release` | 652 | 0 | 0 |
| `dotnet run --project tests/launcher_yuzu_ui/LauncherYuzuUiTests.csproj -c Release` | 31 | 0 | 0 |

- 前四行合跑 249 项。Windows 跳过 4 项 POSIX 目录刷盘与锁测试、1 项从其他平台交叉编译 Windows 的测试、3 项 Apple Silicon 执行测试。Windows 原生编译及新移植的 fs、hook 测试均通过。另跑的 38 项使用本地模拟房间和启动器，测试时将 `tests` 加入 `PYTHONPATH`，并用 `SSBU_CLANG` 指向 clang-cl 的完整路径。
- 首轮 Vulkan 测试未找到 `windows.h`，配置 SDK 后通过。扩展构建测试中两项下载模拟受 `SSBU_CLANG` 干扰，合跑改由 PATH 查找编译器。另两项进程断言把虚拟环境启动器当成当前进程，改用 `GetModuleFileNameW` 取实际路径，保留原 PID 和进程保护断言。重跑均通过，生产进程处理未改。
- `tools/dev/runtime_compile_check.py --jobs 6` 和追加 `--game-dll` 的 Windows AVX2 模拟构建均已编译、链接成功。DLL 加载绑定 480 个运行时函数和 1 个 hook slot，0 个 NRO。Lite 的 `deps/SDL3` 缺失，未覆盖 SDL3 手柄路径。
- 单独编译源码片段实测 Vulkan 缓存写入的禁用、无候选、单图形管线、多候选与计算管线分支。模拟时钟验证中继日志在首次、十分钟边界和原因变化时的输出与计数。这两项独立检查未计入 unittest 数量。
- 仍有既有 `WindowsBase` 版本冲突警告和 Skyline 读清单未显式关闭的 `ResourceWarning`。未启动真实游戏、复现显卡驱动崩溃或进行公网对战。M1 曾记录的独立 `launcher_settings` ArenaUi 清理断言本轮未复测，不计入上表。

## M1 历史对照

`6ce011f2` 的首次报告记录了 21 项默认值测试、651 项 Core 和 31 项 Yuzu UI 通过。当时 Yuzu 客户端相关测试因依赖缺失跳过，runtime 编译遇到 `WinError 2`。本轮补齐测试环境后，这两组均已实际执行。历史记录保留在 `git show 6ce011f2:docs/FORK-STATUS.md`。

## 下一步 M2

1. 按 [架构路线图](FORK-ARCHITECTURE.md) 建立六个高频依赖的 ABI 覆盖表，先验证 ParamConfig、One Slot、CSK 和 NRO hook，再分解 ARCropolis 与 Smashline。
2. 用安装、切换、卸载回归约束主程序和游戏 DLL 的重链接次数。普通资产只重算 overlay，代码插件使用独立缓存和稳定 hook 分发，补足缺失的 hook 点。
3. 分离非联机面板和自动服务。以离线首次启动、Yuzu 房间、LAN/直连和原生回滚测试保护联机实现。详见 [上游同步审计](UPSTREAM-SYNC-AUDIT.md)。
