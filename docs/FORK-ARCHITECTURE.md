# OpenSmash-Lite 架构说明

## M2-A 已落地

M2-A 将 Mod 工作流分成三条路径。

- L1 资产 Mod 由 `tools/mods.py apply` 生成 overlay 和层映射，只更新资源清单和 ParamConfig 数据，不调用 Skyline C 生成、`build_game.py` 或游戏进程。
- Windows 代码 Mod 由 `tools/skyline.py prepare` 生成独立 DLL。缓存键包含插件 SHA-256、SSBU 主程序 build ID、模块地址、生成器和 ABI 输入、绑定代码、编译参数及编译器身份。切换或移除已缓存插件只更新 `plugins.txt` 和 `plugin_dlls.txt`。
- 观察到的 hook、inline hook 或 patch 若没有当前构建覆盖，默认抛出中英文诊断并拒绝主程序重生成。只有 `--allow-relink` 或 `OPENSMASH_ALLOW_MOD_RELINK=1` 才能继续。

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
