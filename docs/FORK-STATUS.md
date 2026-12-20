# M1 实施状态

## 基线

- 本地仓库：`D:\opensmash\SSBU-Standalone`
- 分支：`main`
- 基线提交：`ab796501fc34a25175891c7af0f9387730f4e035`
- 参考仓库 `D:\opensmash\OpenSmash-Ultimate` 未写入，工作树保持干净。
- 远端仅保留 `upstream`，其推送地址为 `DISABLED`，未执行任何 push。

## M1 改动摘要

M1 建立独立无生态默认模式。新增 `OpenSmash.Core/StandaloneMode.cs`，社区服务和上游更新检查只有在显式设置 `SSBU_STANDALONE_ECOSYSTEM=1` 时启用。默认行为包括：

- 新安装和空的 `online_server.txt` 写入 `off`，保持离线首选。
- Avalonia 和 WinForms 启动器跳过自动更新、Discord/账号初始化、社区刷新、竞技页面和 Arena 入口。
- Windows 和 macOS runtime 的 Discord 启动函数默认直接返回。
- Yuzu 房间、LAN、直连和原有离线流程保留，未改动 Yuzu UI 导航契约。
- `tools/weblauncher/launcher.py` 与 C# 设置逻辑保持相同的离线默认。

## 验证结果

以下命令在本机执行成功：

- `D:\opensmash\OpenSmash-Ultimate\.venv\Scripts\python.exe -m unittest tests/test_standalone_defaults.py tests/test_launcher_defaults.py tests/test_online_ban_off.py`
  - 21 tests passed。
- `dotnet run --project tests/core/OpenSmash.Core.Tests.csproj -c Release`
  - 651 passed，0 failed。
- `dotnet run --project tests/launcher_yuzu_ui/LauncherYuzuUiTests.csproj -c Release`
  - 31 checks passed。
- `D:\opensmash\OpenSmash-Ultimate\.venv\Scripts\python.exe tests/test_yuzu_client.py`
  - 3 项均因缺少 Yuzu client 依赖而 skip。
- `D:\opensmash\OpenSmash-Ultimate\.venv\Scripts\python.exe tests/test_yuzu_launcher.py`
  - 1 项因缺少依赖而 skip。
- `D:\opensmash\OpenSmash-Ultimate\.venv\Scripts\python.exe tests/test_yuzu_menu.py`
  - 1 项因缺少依赖而 skip。
- `D:\opensmash\OpenSmash-Ultimate\.venv\Scripts\python.exe tests/test_yuzu_wire.py`
  - 1 项因缺少依赖而 skip。

`tools/dev/runtime_compile_check.py` 已使用指定 Python 解释器启动，但在编译 `main` 时因本机找不到 C/C++ 编译器进程而以 WinError 2 失败。该检查未伪造为通过，也未产生受保护游戏文件。

`dotnet run --project tests/launcher_settings/LauncherSettingsTests.csproj -c Release` 的大部分检查通过，最后在既有 `ArenaUi` 的临时目录清理检查处失败：`FAIL remove: the folders that go, are kept and are left, at most 10 a list`。该测试文件未被 M1 修改，失败点与 M1 变更无直接关系，记录为本机环境/基线测试问题。构建同时出现既有 `WindowsBase` 版本冲突警告。

## M2 待办

1. 把 `libarcropolis.nro`、`libparam_config.nro`、`libthe_csk_collection.nro`、`libone_slot_eff.nro`、`libsmashline_plugin.nro`、`libnro_hook.nro` 的高频能力分层内置到 runtime，并为每项补充 ABI 与版本回归测试。
2. 让 `tools/mods.py` 的资产/槽位/MSBT/PRC/CSK 合并路径保持零编译，同时将 hooks、NRO 转 C、主程序重链与 `main` 重生成改为可选的独立插件路径。
3. 完善 `plugin_dlls` 轻量加载层，使长尾逻辑 Mod 的安装、切换和卸载不触发主程序重链接。
4. 增加无 `SSBU_STANDALONE_ECOSYSTEM` 环境变量的启动器集成测试，并在具备 clang-cl、SDL3 的构建机上重跑 runtime compile check。

## 已知风险

- 本机缺少 Yuzu client 依赖和 clang-cl，相关测试/编译检查未完成。
- 社区生态代码仍保留在仓库中，M1 通过默认关闭和显式环境变量隔离，M2/M3 再评估物理拆除。
- `tests/launcher_settings` 的 ArenaUi 清理断言仍需在基线环境复核。
