# OpenSmash-Lite 架构说明

## 2026-12-21 Lite 便携测试包与 GitHub Releases 更新

新增 `tools/packager/` 模块（`split`、`portable`、`release`、`audit`、`smoke`），将 OpenSmash-Lite 的 Windows 零个人资料便携测试包制作与不含游戏版权数据的轻量增量更新发布物导出分离。参考自 `D:\OpenSmash-Packager`，但完全独立在 Lite 仓库内维护。

- **隔离的 `--game-dll` 分离构建（`tools/packager/split.py`）**：复用已有生成的 C 源码（`build/main`、`subsdk0`、`sdk` 与 `build/nro/lua2cpp_*`），在 `build/lite-split/` 下产出固定大文件 `build/ssbu_game.dll` 与小体积可变运行时 `build/ssbu.exe`，不覆盖开发用单文件 `build/ssbu.exe` 与插件加载清单。
- **零个人资料便携测试包（`tools/packager/core.py`、`portable_support.py`、`plugins.py`）**：打包完整游戏数据、字体、Python、WebView2、VC++ 运行库、Yuzu `enet.dll`/`libzstd.dll`（保留 Native Arena 能力，不要求也不打包已移除的 Discord SDK）、以及 7 个预置 Skyline 插件 DLL 与 `TrainingModpack` 基础设施（默认关闭）。`online_server.txt` 默认设为 `off`，RomFS 配置转为包内相对路径，`build/plugins/*.dll.portable` 记录内容哈希 stamp 以摆脱本机构建路径依赖；`tools/skyline.py` 在便携分离构建中区分运行时函数 Hook 与需要构建支持的目标。Training 继续使用 `build/training-targets.json` 及内置目标清单。保留独立复制、断点恢复、SHA-256 清单（`portable-manifest.json`）与隐私审计。
- **轻量发布清单（`opensmash-lite-release.json` schema 2，`tools/packager/release.py`）**：导出至 `dist/releases/<version>/`，随附 `SHA256SUMS` 与最多四类独立资产 ZIP：`runtime`（小体积 `ssbu.exe`、`SDL3.dll`、`ssbu_glslang.dll`、`build/yuzu/*.dll`、`isa.txt`、`commit.txt`）、`launcher`（`OpenSmash.Launcher.exe`、受控脚本、本地化 JSON、图标与 `portable/support.py`）、`presets`（`lite_presets.py`、`std_plugins.py` 与 `portable/presets.json`）以及显式 `--bootstrap` 时单独导出的 `bootstrap`（便携外壳 `OpenSmash.exe`）。导出与 `audit` 命令复用 `.github/scripts/check_no_game_data.py`、密钥/游戏魔数/主机路径检查及链接输入白名单，严禁包含 `ssbu_game.dll`、`dump/`、NRO、插件 DLL 或个人数据。
- **插件再分发边界**：鉴于标准插件与 Training 插件存在许可或游戏匹配字节边界，公开 Release ZIP 一律不包含任何 NRO 或插件 DLL；`presets` 资产仅通过 `portable/presets.json` 记录受管插件的 SHA-256 与翻译输入指纹。测试机如需同步预置插件 DLL，可将本地合法构建的匹配文件放入 `portable/plugin-cache/<sha256>.dll`，更新器校验指纹、SHA-256 与 `ssbu_plugin_module` 标识后才执行替换，缺缓存则保留原 DLL。
- **便携引导与事务更新（`tools/packager/native/PortableLauncher.cs`、`tools/packager/portable_update.py`、`OpenSmash.Core/PortableUpdate.cs`）**：便携模式不再硬编码 `OPENSMASH_UPDATE=off`；运行中的 WinForms `OpenSmash.Launcher.exe` 仅负责 `check` 或 `stage`（绝不覆写根目录 `OpenSmash.exe` 外壳），实际文件替换由外壳进程在启动器退出后及启动时调用 `portable/update.py apply` 完成。支持仅下载哈希有变化的资产组、以 `running-<pid>.exe` 重命名替换运行中外壳并清理已解锁旧副本、`build/ssbu.exe --game-library` ABI 兼容探针、失败整批回滚（`.old` + `rollback.json`）及断电恢复。更新仅允许触及 `portable-manifest.json` 中登记的不可变受管文件，严格保护 `save/`、`config/`、`online_server.txt`、`portable/settings/`、`portable/webview-profile/`、自装 `mods/` 与 `dump/shadercache/`；完成后同步更新 `portable-manifest.json` 与时间戳，确保 `Verify Files.bat` / `portable/support.py verify` 通过。
- **上游彻底解耦**：`OpenSmash.Core/Releases.cs`、`Updater.cs`、`LauncherForm.cs`、`LauncherForm.Release.cs`、`ProjectSetup.cs` 以及 `tools/runtime_fetch.py`、`launcher_fetch.py`、`install_opensmash.ps1`、`tools/linux/install_linux.py`、`tools/weblauncher/launcher.py` 均不再回退到 `OpenSmash-Ultimate/OpenSmash-Ultimate`。便携更新源优先级为 `OPENSMASH_RELEASE_DIR` → `OPENSMASH_REPO` → `portable/update.json`；配置缺失、格式错误或指向上游仓库时安全跳过并提示。

## 2026-12-21 Native Arena 原生集成

Yuzu 房间后端现在默认启动 `ssbu-native-arena v0.1.0` 协议桥接，不需要增加 UI 开关。可用 `SSBU_NATIVE_ARENA=0` 临时关闭。原有 `YW_LDN` 收发路径继续保留，普通 Local Wireless 可与未安装插件的 Yuzu/Eden 玩家互通。此类玩家参与 Online → Battle Arena 时仍需安装 Native Arena 插件。启动器继续使用 `SSBU_RB=0` 模拟器兼容模式。

`runtime/net_native_arena.c/.h` 实现无系统套接字依赖的 C11 桥接器，由 `net_yuzu.c` 的 ENet 房间线程独占。`hle_online.c` 的游戏线程通过有界命令队列提交 NEX 流和 PIA 探测，回包唤醒虚拟套接字。房间断开、IP 重新分配和房主 Epoch 改变时清理连接、缓存和探测记录。

协议使用 `NARENA01` magic、小端 wire version 2、UDP 39733 和 IEEE CRC32。包头为 56 字节，含 CRC 的总长最多 1200 字节。500 ms Beacon、2500 ms 初次选举、6/10 秒超时和较小 node ID 的竞争房主收敛规则对齐参考实现。已有房主保持服务，后加入的低 ID 玩家等待原房主离线后再参选。游戏 build ID 不同只记录一次提示，匹配分区固定为 `eden020-ssbu1305-native-arena-1`。这保证协议层允许跨 build 连接，游戏版本和 Mod 的实战兼容性仍需双方确认。

当选节点运行嵌入式 `net_nex_*` 匹配器。可靠隧道使用 32 包窗口、累计 ACK、150 ms 重传、每轮 8 包预算、256 KiB 数据上限和 1024 条待发送上限，接收端只接受当前序号之后 31 个窗口位置内的帧，与 Rust 传输层一致。客户端通过隧道访问虚拟匹配器地址 `10.13.0.1` 的 60000/60001 端口。公房列表走 `109/52`，房间码按 `109/56 → 109/48` 查询后使用 `109/39` 加入。仅房间匹配器按虚拟 IP 区分复制存档产生的重复账号 PID，普通本地 NEX 行为保持原有约定。

PIA 的 `10.13.0.1` 和 `10.13.255.254`、10025/10125 探测、102 类型换源端口、33335 keepalive 和 33334 零字节预热在本地桥接。真实对局和观战数据继续走房间的原生虚拟 P2P UDP 路径。观战位置由游戏维护在 session app_buffer 中，赛后进度和房主轮换使用现有 NEX 方法。两个游戏解析器对 `*.nintendo.net` 及根域名进行大小写无关、带域名边界的重定向或失败处理，尾点形式也不会回退到外部 DNS。房间服务器配置和在线中继的系统 DNS 入口也拒绝该域名。

Windows `tools/recomp.py`、Linux 和 macOS 构建器已有的 `net*.c` 源文件枚举会自动包含新桥接器。Yuzu 后端保留非 Windows 平台的既有不可用 stub。Windows 普通模式与 `--game-dll` 模式均已编译验证，Linux/macOS 本轮完成源清单审阅，未在对应系统运行构建。

`tools/dev/nativearenatest.c` 与 `tests/test_native_arena.py` 提供离线兼容性验证。固定 Rust 黄金向量、CRC、异常包、重选、Epoch、有序重组、丢包、重复、ACK、重传、队列上限和断线清理均有覆盖。配置只读参考源码且可使用 Rust 编译器时，测试把参考传输源码和 C 匹配器复制到临时目录编译，验证独立对端轮流当房主以及两人/三人信令流程。缺少参考依赖时仅这些参考对端用例跳过，其余自包含用例继续运行。ENet 与普通 `YW_LDN` 共存由 `test_yuzu_client` 使用真实运行时链路回归验证。

本轮最终重链编译 8 个受影响的运行时文件并复用现有 1712 个对象。没有调用 main C 生成器，`build/main` 的 793 个文件与前置快照一致，八个插件 DLL 的 SHA-256 和修改时间均一致。具体验证结果见 `FORK-STATUS.md`。

## M2-A 已落地

M2-A 将 Mod 工作流分成三条路径。

- L1 资产 Mod 由 `tools/mods.py apply` 生成 overlay 和层映射，只更新资源清单和 ParamConfig 数据，不调用 Skyline C 生成、`build_game.py` 或游戏进程。
- Windows 代码 Mod 由 `tools/skyline.py prepare` 生成独立 DLL。缓存键包含插件 SHA-256、SSBU 主程序 build ID、模块地址、生成器和 ABI 输入、绑定代码、编译参数及编译器身份。切换或移除已缓存插件只更新 `plugins.txt` 和 `plugin_dlls.txt`。
- Windows 便携包同时具有 `portable-manifest.json`、`build/ssbu.exe` 和 `build/ssbu_game.dll` 时，`dump/skyline/hooks.txt` 中两列的普通函数 Hook 可以由运行时处理。仅对缺少生成表和裁剪标记的已知模块生效。检查要求地址按 4 字节对齐，位于现有模块镜像的代码段内。主模块边界取自 13.0.5 的 `RtModule.text_size`，升级游戏基线时须同步核对。NRO 使用自身头部的代码段大小。
- `rt_hook_function` 在加载时判断实际函数入口，通过分发表、已有槽位或入口跳转安装 Hook。已内联到调用方的副本不保证经过入口。插件停用后保留历史记录，重新启动或应用 Mod 无需清空清单。
- 显式要求的构建目标、内联 Hook、代码补丁以及源码构建继续检查覆盖情况。缺失时默认拒绝主程序重建。仅开发构建需要时使用 `--allow-relink` 或 `OPENSMASH_ALLOW_MOD_RELINK=1`。

`tools/skyline_seed/` 保持原样，没有添加未经全局验证的训练场地址。

## 核心依赖

`tools/lite_presets.py` 提供统一入口。

```text
python -B tools/lite_presets.py status
python -B tools/lite_presets.py prepare core
python -B tools/lite_presets.py prepare training --from-zip TrainingModpack.zip
python -B tools/lite_presets.py enable training
python -B tools/lite_presets.py disable training
```

所有下载文件按固定版本和 SHA-256 校验。`libparam_config.nro` 由 Lite runtime 原生提供并自动跳过，避免重复加载。标准库的重复副本会被去重，训练依赖按 `libnro_hook`、`libparam_hook`、其他 provider、`libtraining_modpack` 顺序处理。

## Training Modpack

内置预设固定为 `jugeeya/UltimateTrainingModpack` v7.1.1。官方 ZIP SHA-256 为
`edf1ca8fdf479feb801e6afacc3abf440e05263af9f5d872d0d16978fb6590d9`。

ZIP 内三个插件的 SHA-256 如下。

| 文件 | SHA-256 |
| --- | --- |
| `libnro_hook.nro` | `ca7aec03aee49fea539dcb92569fea5bc5389f77377ba2a30e4d0b7ebd0255e6` |
| `libparam_hook.nro` | `3ed7a2945084176cbb7742d99878f1e8d3a0992feb0fef74be2cfbc68ac8fb88` |
| `libtraining_modpack.nro` | `38260daeb8f917c99ea3443b7d533ce2bffd8bae4890fc4baca9b317d9fcf829` |

`prepare training` 在关闭状态下也会临时准备独立 DLL，完成后恢复玩家原来的开关和加载清单。`enable`、`disable` 会保留其他 Mod。训练包需要 SSBU 13.0.5 的真实 ExeFS 才能匹配运行时特征。缺少目标时不会静默重链接。显式授权流程是先带 `--allow-relink` 启用并暂存已匹配目标，再运行 `skyline.py build --allow-relink`。

## 兼容范围

`hle_paramconfig.c` 增加了解析失败整表拒绝、有限值和范围检查、溢出保护及缺符号安全回退。`hle_skyline.c` 和 `runtime/host.c` 对重复模块名、相同基址和 ParamConfig 外部副本做了去重保护。未在真机验证的 ParamConfig owner 语义、完整 Smashline/ARCropolis API 等仍按兼容边界处理，没有伪造实现。

## 联机和 M2-B 边界

M2-B 删除了社区动态、Discord 账号和状态、竞技/排位页面、在线人数/社区轮询、旧 Standalone 生态开关，以及对应的 Avalonia、WinForms 和测试文件。`tools/ladder.py` 不能删除，它仍是编译梯子并被 `tests/test_compile_ladder.py`、`test_compile_crash.py` 和 `test_build_progress.py` 使用。`tools/weblauncher/` 也保留，它仍被跨平台启动脚本、安装器、区域同步和启动器默认测试依赖。

刻意保留全部 `runtime/net_*`、`runtime/hle_net.c`、`runtime/hle_online*.c`、`runtime/hle_rb_*`、`OnlineSettings.cs`、`YuzuRoom.cs`、区域选择文件、Host/Join 和 Yuzu UI、`tools/update.py`，以及 M2-A 的 `tools/mods.py`、`tools/skyline.py`、`tools/lite_presets.py`、`LiteModPresets.cs` 和 `ENABLE TRAINING`。GPL-3.0 `LICENSE` 与 `NOTICE.md` 也保留。

## 验证

Python 使用 Ultimate 仓库的 `.venv\Scripts\python.exe -B`，但没有写入 Ultimate。本轮精简 Python 套件 84 tests，OK，4 skipped。Core 测试 629 passed，Launcher Yuzu UI 31 checks passed。三项 Release 构建均通过，Launcher 有既有 `WindowsBase` 版本冲突警告但 0 错误。Windows UCRT64 clang-cl、MSVC 14.42 和 Windows SDK 10.0.22621.0 下 runtime 普通编译通过，`--game-dll` 编译并加载通过，绑定 480 个 runtime 函数。真实 SSBU dump、训练场启动、hook 命中和 SDL3 手柄仍待实机验证。

# M2-B 结果

非联机生态清理已完成，联机实现、Yuzu 房间契约、Mod/训练场功能和离线首选默认保持不变。
