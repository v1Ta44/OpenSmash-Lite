# OpenSmash-Lite 实测状态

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
