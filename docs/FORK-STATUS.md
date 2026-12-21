# OpenSmash-Lite 实测状态

## 2026-12-21 Lite 便携测试包与 GitHub Releases 更新验收

已在 `D:\opensmash\OpenSmash-Lite` 内完成 `tools/packager/`、`OpenSmash.Core/PortableUpdate.cs`、`PortableLauncher.cs` 及上游解耦改造，并完成本地测试、端到端模拟升级与轻量发布物审计。未修改 `D:\OpenSmash-Packager`、`D:\opensmash\OpenSmash-Ultimate` 或只读参考目录，未执行 `git push`，`upstream` 推送保持 `DISABLED`。

| 验证项 | 实际结果 |
| --- | --- |
| `tests/test_lite_packager.py` | 12 passed，0 failed（含新增外壳 `OpenSmash.exe` 替换、ABI 失败回滚及 `running-*.exe` 清理测试） |
| 16 组 Python 回归套件 | 158 ran，OK（skipped=2）；涵盖 `test_game_dll`、`test_runtime_fetch`、`test_lite_pipeline`、`test_lite_presets`、`test_yuzu_client`、`test_yuzu_launcher`、`test_standalone_defaults`、`test_m2b_cleanup`、`test_native_arena`、`test_launcher_fetch`、`test_make_release`、`test_codec_libs`、`test_launcher_old_copy_update`、`test_launcher_defaults`、`test_skyline_outdated`、`test_plugin_dll_bind` |
| `test_linux_installer.UpdateTests` | 8 passed，0 failed（含空 `LITE_REPO` 安全跳过） |
| `test_installer.InstallerDecisionTests` 6 项更新用例 | 6 passed，0 failed（含无仓库/指向上游仓库安全跳过） |
| `OpenSmash.Core.Tests` (Release) | 636 passed，0 failed（新增 7 项仓库解耦与 `PortableUpdate.IsPortable` 检查） |
| `LauncherYuzuUiTests` (Release) | 31 checks passed |
| `runtime_compile_check.py --game-dll` | 通过，`ssbu.exe` 4.5 MB 加载 `ssbu_game.dll` 0.1 MB（interface 1，480 runtime functions bound，1 hook slot，0 NROs） |
| 隐私与公开审计 | `dist/private/Lite-1.0.0` `privacy` 通过（`{"ok": true, "findings": []}`），初始构建校验 `3698` 项全通过；`dist/releases/2.0.0` 通过 `tools.packager audit`（`['launcher', 'presets', 'runtime']`） |
| 本地 `OPENSMASH_RELEASE_DIR` v1→v2 闭环演练 | 已在临时副本 `build/lite-smoke` 与 `build/lite-shell-smoke` 验证 `1.0.0 → 2.0.0` 升级、`check-result.json`（`game_library: true`、`yuzu_client: true`、`standard_plugins: 5`）、`verify`（`3626` checked、`72` mutable skipped、`0` failures）；演练后已清理临时副本释放约 21.2 GB |

说明：`tests/test_weblauncher.py` 有 4 项与 Lite 离线默认（`off`/`offline` vs 上游 `auto`/`public`）相关的既有差异，`tests/test_installer.py` 的 `test_update_game_build_checks_prerequisites_before_build` 受本机既有 `deps/msvc/windowsmash.json` 影响，`tests/test_linux_installer.py` 的 `test_pick_llvm_bin` 为 Windows 无 Linux LLVM 环境既有报错；均未通过削弱生产安全约束来强行掩盖。

保留产物：
- `build/lite-split/`（隔离 `--game-dll` 构建产物，不替换开发用 `build/ssbu.exe`）
- `dist/private/Lite-1.0.0/`（完整便携测试包 v1.0.0；于最终 `Releases.cs`/`portable_update.py` 加固提交前生成，如需同步最新外壳与核心代码可重新执行 `portable` 命令）
- `dist/releases/2.0.0/`（将在本地提交后基于最新 HEAD 重新导出并通过 `audit`）

待后续配置/验证：
- 在 `portable/update.json` 或环境变量 `OPENSMASH_REPO` 中填入用户自己的 GitHub `owner/repo`；
- 将 `dist/releases/<version>/` 下的清单、`SHA256SUMS` 与 ZIP 上传至对应 GitHub Release 做一次真实在线拉取验证。

## 2026-12-21 Native Arena 集成验收

本节记录当前 Native Arena 改动的结果。下方旧状态保留为历史记录。

Yuzu 房间模式自动启用 `ssbu-native-arena v0.1.0` 的 `NARENA01` v2 协议，UDP 39733，无需额外 UI 开关。`SSBU_NATIVE_ARENA=0` 是可选调试逃生设置。普通 `YW_LDN` 路径保留，模拟器兼容模式继续使用 `SSBU_RB=0`。Nintendo 域名解析经过虚拟地址重定向或失败处理，不向其外部 DNS 回退。

已完成协议和参考实现审阅，补齐可靠流队列上限、同一房间 IP 重连清理、错误 Epoch 不刷新存活时间、连接超时后的关闭命令，以及未初始化 LDN 时的房间 UDP 清理。重复账号 PID 和 `109/48` 查询适配只在 Native Arena 匹配器启用。

| 验证 | 实际结果 |
| --- | --- |
| `test_native_arena` | 15 项通过，无跳过。使用参考 Rust 真实传输层及参考 C 匹配器，包含逐字节黄金向量、CRC32、异常包、选举/重选、Epoch、可靠流边界和清理 |
| 两人/三人离线协议模拟 | Lite 与独立参考对端轮流当匹配房主，登录、复制账号、公房列表、建房、房间码 `109/56 → 109/48`、加房、PIA 两地址三种探测、观战位 app_buffer、进度与赛后房主轮换均通过 |
| 十组既有 Python 回归 | 89 项通过，涵盖 `test_yuzu_client`、`test_yuzu_launcher`、`test_yuzu_menu`、`test_yuzu_wire`、`test_standalone_defaults`、`test_m2b_cleanup`、`test_lite_pipeline`、`test_lite_presets`、`test_net_results`、`test_quit_notice` |
| 额外 `test_nex_c` 参考回归 | 43 项通过，验证普通 NEX 匹配行为。既有测试夹具有未关闭管道的 ResourceWarning |
| Core Release | `dotnet run --project tests/core/OpenSmash.Core.Tests.csproj -c Release`，629 passed，0 failed |
| Launcher Yuzu UI Release | `dotnet run --project tests/launcher_yuzu_ui/LauncherYuzuUiTests.csproj -c Release`，31 checks passed |
| 运行时普通编译 | `runtime_compile_check.py` 通过，链接 108 个对象 |
| 运行时 `--game-dll` | 编译并加载通过，interface 1，480 个 runtime 函数绑定成功 |

已在确认没有运行中的 `ssbu.exe` 后，使用 Lite 的 `deps/venv/Scripts/python.exe -B` 和便携 LLVM/MSVC 工具链完成增量编译及真实游戏重链。最终重链编译的运行时文件共 8 个，链接复用 1712 个对象，新 `build/ssbu.exe` 为 **1,092,376,064 字节**。没有生成或重编译 main，`build/main` 的全部 793 个文件大小与修改时间前后相同。

`build/plugins` 下八个 DLL 完好，包含 `training_modpack.dll` 和 `ml_combo_fx.dll`。所有插件的 SHA-256 和修改时间与开工前一致，插件零重链接。`tools/skyline.py uptodate --tree D:\opensmash\OpenSmash-Lite` 返回无需构建。构建标识在本地提交后写入新程序，测试日志、main 快照、参考目录快照和构建指纹保留在忽略的 `build/checks/na-*` 中。

上述端到端结果属于协议层离线模拟，尚未替代 **Lite ↔ Eden 0.2.0 实机跨端房战验收**。本轮没有验证真实对局画面、逐帧同步或观战渲染，也没有在 Linux/macOS 实机编译。测试产生的游戏进程均退出，用户启动器没有被终止。三个只读参考目录用于读取和快照核对，生成物留在 Lite 的忽略目录。本地提交保留在 `main`，上游推送地址保持 `DISABLED`。

实机验收时，双方先加入同一个 Yuzu/Eden 房间。Eden 朋友使用 0.2.0 和 Native Arena v0.1.0 插件，Lite 无需另装插件或启用开关。双方进入 Online → Battle Arena，先用公房列表加入，再用房间码加入，交换建房者重复一次。完成两人对局后加入第三人，检查观战、赛后轮换、退出重进以及掉线后的重新登录。普通未装插件玩家另用 Local Wireless 验证互通。为排除游戏本身的不同步因素，先对齐双方游戏版本及影响玩法的 Mod。

实测日期：2026-12-20

## 本轮准备

- 只在 Lite 工作树准备了运行数据。`keys/`、`save/`、`dump/`、所选 Mod 和已校验 Skyline 插件均从 Ultimate 只读复制。
- `dump/modules/romfs.cfg`、`romfs_base.cfg`、`romfs_vanilla.cfg`、`dump/build_folders.txt` 和 `dump/game_source.txt` 中的旧 Lite/Ultimate 根路径已处理。关键配置扫描没有发现 `OpenSmash-Ultimate` 路径，指向 `D:\yuzu\...` 的只读 NSP 路径保留。
- 复制的游戏程序 `build/ssbu.exe` 大小为 1,091,728,384 字节，SHA-256 为 `A83FADF84F7CCEAB48667FDD7B7953FCA134B1473AF5D3313D587B5FFDE57CA9`，时间为 2026-12-14 20:53:21。它是从 Ultimate 复制的预编译程序，本轮没有重新链接。`build/ssbu_game.dll` 不存在。
- Windows 启动器通过 `tools/build_launcher.ps1` 成功发布到仓库根目录。构建输出有既存 WindowsBase 版本冲突和 C# 可空性警告，没有构建错误。
- `online_server.txt` 已设置为 `off`。训练预设启用被重链接保护拒绝，`mods/mods.json` 中仍是关闭状态。游戏目录中还留有中文流萤替换罗伊 Mod。
- `dump/`、`build/`、`keys/`、`save/`、`mods/`、`skyline/` 和 `OpenSmash.exe` 均被 `.gitignore` 忽略。

## 四项冒烟测试

| 测试 | 结果 | 证据与限制 |
| --- | --- | --- |
| 1. 离线游戏启动 | 未验证通过 | `online_server.txt` 为 `off`。曾运行 `build/ssbu.exe` 约 15 秒，随后命令结束，但没有取得 stdout/stderr 或可确认标题画面、RomFS/HLE 初始化的日志。没有证据证明启动成功或无崩溃，因此不记为通过。测试后没有发现 `ssbu` 进程。 |
| 2. 中文皮肤 Mod 零重链接 | 未通过完整验收 | 中文 Mod 已复制并启用，`tools/mods.py apply` 返回 ARCropolis 运行时加载提示，`applied.json` 记录该 Mod 且 `files` 为 0。`dump/modules/romfs.cfg` 仍是原 layered 配置，没有切到 `romfs_mods.layers`，因此要求的 overlay/RomFS 更新未发生。apply 后 `ssbu.exe` SHA-256 为 `A83FADF8...DE57CA9`，文件时间为 2026-12-14 20:53:21。由于 apply 前没有记录基线，不能证明哈希前后相同。没有 `ssbu_game.dll`。 |
| 3. 核心依赖与训练场 v7.1.1 | 阻塞 | 预设状态验证了 v7.1.1 ZIP 和 NRO SHA-256。初次 `prepare core` 因未找到 `clang-cl` 返回 `[WinError 2]`。改用本机 `C:\msys64\ucrt64\bin\clang-cl.exe` 后，构建安全检查发现预编译主程序缺少所需 hook、inline hook 和 patch 点，返回 `Game relink blocked`，拒绝重链接。启用训练预设和 `prepare training` 也在同一检查处被拒绝，最终 `mods/mods.json` 中 TrainingModpack 仍为关闭。没有独立插件 DLL，没有生成 `dump/skyline/probe.log` 或 `hooks.txt`，也没有插件运行日志。游戏程序哈希和时间保持不变。 |
| 4. `OpenSmash.exe` 启动 | 未验证 | 启动器发布文件存在，但本机 UI 自动化的启动请求被自动审批拦截。没有观察到窗口，不能声称启动器冒烟通过。 |

### 训练场阻塞明细

主程序重链接保护报告以下目标缺失或不匹配：

```text
hook lua2cpp_common+0xa1e0
hook lua2cpp_common+0x15df0
hook lua2cpp_common+0x18cea0
hook main+0x4b620, +0x2da180, +0x3ff9c0, +0x4cf6c0, +0x4ee480
hook main+0x67a7b0, +0x68cda0, +0x8dc160, +0xb308d0, +0xb971d0
inline main+0x1378e50, +0x13e88c0, +0x13e88c4
hook main+0x165be40 through +0x165bf20
hook main+0x1668c90 through +0x1668d70
hook main+0x1750dd0
hook main+0x1ff0ab0, +0x1ff0ac0, +0x2001030, +0x2001080
hook main+0x2001260, +0x2001280, +0x2001430, +0x2001440
hook main+0x2001600, +0x2001610, +0x2001630, +0x2001710
hook main+0x20176b0, +0x20176f0, +0x2017730, +0x2017bb0
hook main+0x2027bb0, +0x205cb30, +0x2081940, +0x208dd60
hook main+0x208de30, +0x208de50, +0x2092d40, +0x20aeda0
hook main+0x2281a20, +0x2284b20, +0x22ac290
inline main+0x2311bec
hook main+0x2610a40, +0x3158e00, +0x34b6cd0
inline main+0x34cec44
hook main+0x3720ec0
inline main+0x3774704
patch main+0x184dcc8, expected bytes 390be39f, replacement d503201f
```

这些位置来自当前内置依赖的 13.0.5 转译要求，不能据此认定是游戏运行时实测的 hook 缺失。为遵守零重链接要求，本轮没有使用 `--allow-relink`。

## 用户试玩前状态

- 可执行文件位于仓库根目录 `OpenSmash.exe`，游戏程序位于 `build/ssbu.exe`。
- 离线开关为 `off`。
- 中文皮肤 Mod 已启用，但实际游戏加载尚未通过日志验证。
- Training Modpack 没有启用，尝试启用和构建时被主程序重链接安全检查阻止，尚不能视为可用。
- 本轮没有证明游戏进入标题画面，也没有手柄、渲染或训练场实操结果。

## 提交与隔离

本轮没有改动游戏运行时代码或测试源码。所有运行输入和生成物留在 Lite 的 gitignored 目录。Ultimate 与 `D:\yuzu\` 只作为只读来源使用。本地提交不推送。

## 2026-12-21 Lite bottom rebuild acceptance

This section supersedes the earlier historical pre-rebuild status above.

The Lite bottom was rebuilt once with `OPENSMASH_ALLOW_MOD_RELINK=1` and
`--allow-relink`. The resulting `build/ssbu.exe` is a Lite build.

- Size: `1092345856` bytes
- Last write: `2026-12-21 00:43:31`
- SHA-256: `9B8E99483E6AA829B0942DF812C65D564610AC206A26C28218E3F36A7D53E36A`
- Build commit: `702a736565407d40af85836ff5fac6dfb4247bde`
- Ultimate reference SHA was `A83FADF84F7CCEAB48667FDD7B7953FCA134B1473AF5D3313D587B5FFDE57CA9`

The seven generated plugin DLLs under `build/plugins` are `nro_hook.dll`,
`param_hook.dll`, `arcropolis.dll`, `one_slot_eff.dll`, `smashline.dll`,
`the_csk_collection.dll`, and `training_modpack.dll`. The runtime load lists
keep the standard built-in plugins in `dump/skyline/plugins.txt`; the dynamic
DLL list `dump/skyline/plugin_dlls.txt` contains `param_hook.dll` and
`training_modpack.dll`.

With `OPENSMASH_ALLOW_MOD_RELINK` unset and no `--allow-relink`, the following
operations all returned zero and did not change the executable SHA-256, size,
or last-write time. Each row is `operation | SHA-256 | bytes | last write`.

| Operation | SHA-256 | Bytes | Last write |
| --- | --- | ---: | --- |
| Baseline | `9B8E99483E6AA829B0942DF812C65D564610AC206A26C28218E3F36A7D53E36A` | 1092345856 | 2026-12-21 00:43:31 |
| `lite_presets.py disable training` | same as baseline | 1092345856 | 2026-12-21 00:43:31 |
| `lite_presets.py enable training` | same as baseline | 1092345856 | 2026-12-21 00:43:31 |
| `lite_presets.py prepare training` | same as baseline | 1092345856 | 2026-12-21 00:43:31 |
| `mods.py apply --tree D:\\opensmash\\OpenSmash-Lite` | same as baseline | 1092345856 | 2026-12-21 00:43:31 |

Training Modpack v7.1.1, core dependencies, and the Chinese skin mod remained
enabled. `online_server.txt` is `off`.

`dump/skyline/probe.log` records successful load and `main returned` for
`nro_hook`, `param_hook`, `arcropolis`, `one_slot_eff`, `smashline`,
`the_csk_collection`, and `training_modpack`, followed by
`[skyline] probe done (60 s after the plugins loaded)`. No additional runtime
hook target was reported by the probe. The log still contains non-fatal
environment notices for optional Arcropolis hash/config files, missing optional
stage narration resources, Training Modpack's update check, and the absent
Vulkan shader translator. None caused a plugin load failure or process crash.

The offline launch used `build/ssbu.exe dump/modules --status 30 --online`,
with `online_server.txt` set to `off`. Output was redirected to
`dump/offline-launch.stdout.log` and `dump/offline-launch.stderr.log`, then the
process was closed after about 15 seconds. The captured output includes the
Lite build commit, RomFS initialization, HLE initialization, all seven plugin
loads, NRO hook installation, and the first display present at 9.19 seconds.
No Discord or community-service error was observed. Non-fatal notices for
optional files and the missing Vulkan shader translator are listed above.
The probe/launcher recorded the built commit as `702a736565407d40af85836ff5fac6dfb4247bde`.
The final source commit is newer because it records the acceptance report and
the host-side `missing_targets()` forwarder-check correction. The executable
still has the SHA-256 and timestamp recorded above. Startup prints the expected
commit-mismatch notice because the current source commit is newer than the
embedded build marker. After the final commit, both `tools/build_commit.py` and
`tools/skyline.py uptodate --tree D:\\opensmash\\OpenSmash-Lite` reported that
no build is needed for the current source because the recorded build inputs
match. No `ssbu.exe` or `OpenSmash.exe` process remains.

The implementation fix in `tools/skyline.py` makes `missing_targets()` detect
generated native HLE and HLE_WRAP forwarders in partitioned `g*.c` files.
`tests/test_lite_pipeline.py` adds regression coverage for those forwarders.
The focused regression suite passed: 22 tests, `OK`.
