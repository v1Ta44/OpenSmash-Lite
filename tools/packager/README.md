# OpenSmash Lite 的 Windows 便携测试包

2.1.0 起的 Gitee / GitHub 双源、签名发布和 2.0.4–2.0.8 迁移流程见 [迁移说明](../../docs/LITE-UPDATE-MIGRATION.md)。官方发布使用 `--bootstrap --sign --migration`，两站点上传同一组审计通过的文件。

从 Lite 仓库根目录运行以下 PowerShell 命令。完整包仅限有权使用本地内容的环境。**公开发布只选择 `dist/releases/<版本>/` 中通过审计的文件**。不要上传整个 dist、build、private、工作缓存、插件缓存或完整包 ZIP。

## 本地构建

需要 Windows x64、Python 3.10+ x64、.NET 8 SDK 或兼容 SDK、.NET Framework 的 csc、可供复制的 WebView2 运行时，以及已准备好本地游戏、标准插件和 Training 7.1.1 的 Lite 工作树。Python 依赖沿用 deps/venv，打包器会先校验 ABI。SDL3 使用安装脚本固定的 VC 开发包，需有 deps/SDL3/include 和 lib/x64/SDL3.dll。缺少 glslang 时运行下列第一条命令。

```powershell
python tools/glslang_lib.py --out build/lite-split/ssbu_glslang.dll
dotnet publish OpenSmash.Launcher -c Release -o build/lite-launcher -p:Version=1.0.0
python -m tools.packager split --jobs 12
python -m tools.packager portable --version 1.0.0 --no-toolchain
```

- `split` 复用已生成的 C 源码，需要 build/main、subsdk0、sdk 和 nro 下的 lua2cpp 模块未被 trim。先确认这份构建支持 Training。编译副本位于 build/lite-split，使用 recomp.py link --game-dll。游戏库只链接游戏模块。开发用 build/ssbu.exe 不参与替换。重新运行可复用对象文件和未改变的游戏库。
- `portable` 默认复制工具链和可迁移着色器缓存。加 `--zip` 可另建混合策略 ZIP64（对 `.nca`、`romfs_patch.bin`、`.zst` 等已加密/已压缩大文件直接 `ZIP_STORED` 仅存储，其余可压缩文件走 `ZIP_DEFLATED` 快速压缩，兼顾体积与速度）。对已有目录也可单独运行 `python -m tools.packager zip dist/private/<目录>`。可用 `--plan` 检查计划，仍会准备插件缓存并检查游戏库。可选参数包括 `--python-home`、`--site-packages`、`--webview`、`--runtime`、`--launcher` 和 `--out dist/private/新目录`。中断后使用相同命令恢复，已复制的文件会重新计算散列。最终目录已存在时拒绝覆盖。
- 只从已跟踪源文件、固定运行库和明确的游戏、字体、插件输入组装新目录。重写 RomFS 引用，清空原机路径，默认离线。保留 Yuzu 的 enet、zstd 和 Native Arena。Training 的三个 NRO 使用固定 SHA-256 验证，独立的新 mods.json 默认开启 Training。其他自装 Mod、账号、配置、密钥、存档、日志、Discord SDK 均不进入包。
- 直接双击 `OpenSmash.exe`。启动器、WebView2 和 Python 使用本包路径。首次运行前可用 `deps\python\python.exe portable\support.py privacy` 检查纯净状态。运行后产生的配置和存档是正常的。日常使用 Verify Files.bat 或 `deps\python\python.exe portable\support.py verify`，仅制作阶段校验可变文件时加 `--strict`。

## 轻量发布

```powershell
dotnet publish OpenSmash.Launcher -c Release -o build/lite-launcher -p:Version=2.0.0
python -m tools.packager split --jobs 12
python -m tools.packager release --version 2.0.0 --channel testing
python -m tools.packager audit dist/releases/2.0.0
```

版本用三段数字递增，通道独立。将该目录下的 JSON、SHA256SUMS 和 ZIP 放在同一个 GitHub Release。testing 可用预发布，stable 需使用正式发布。清单指定同一 ISA。每个发布只含一个 ISA，客户端不跨 ISA 更新。选择可信仓库，保护发布权限。SHA-256 检测传输或文件损坏，无法代替发布者签名。

`opensmash-lite-release.json` 使用 schema 2，包含 product、version、channel、isa、commit、assets。每组记录 file、bytes、sha256 和 files 数组，成员包含 path、bytes、sha256。固定 ZIP 条目顺序，逐项核对。SHA256SUMS 包含清单和全部资产。发布端复用仓库审计规则，检查链接输入、文件类型、主机路径、密钥和 ZIP 内容。导出不读取 mods、dump、keys 或存档目录中的文件作为资产。

| 组 | 允许的内容 |
| --- | --- |
| runtime | 小型 ssbu.exe、SDL3、glslang、Yuzu 两个 DLL、isa.txt、commit.txt |
| launcher | OpenSmash.Launcher.exe、指定脚本、语言 JSON、图标、Mod 启动命令和 portable/support.py |
| presets | lite_presets.py、std_plugins.py 和 portable/presets.json 中的版本与可选本地插件散列 |
| bootstrap | 仅显式传入 `--bootstrap` 时单独打包 OpenSmash.exe |

**插件边界**。标准插件存在许可不明确或禁止再上传的情况。Training 使用针对游戏的匹配字节。二进制扫描无法证明每个 DLL 都可公开再分发。公开 ZIP 一律拒绝 NRO、插件 DLL、游戏库和 dump。需要同步已在本地合法生成的 DLL 时，在 release 命令加 `--plugin-digest training_modpack`，可重复。生成器只读取 build/lite-split/preset/build 的 DLL 散列和翻译输入指纹。测试机在升级前可将自己具备使用权的匹配文件放到 `portable/plugin-cache/<小写 SHA256>.dll`。只有指纹、散列和模块检查匹配才替换现有受管 DLL，缺缓存保留原 DLL。新插件仍需已缓存的 DLL 或本地 NRO 编译器。普通 `A64HookFunction` 请求由 Windows 运行时处理，便携包会保留 `dump/skyline/hooks.txt` 中的历史记录。排查时在 `build/play.log` 中查找 `A64HookFunction` 和插件名，若出现 `NOT a function entry` 则该地址未安装 Hook。新增内联 Hook、指令补丁或已内联的调用可能需要新的私有基线。更新不会自动重链接游戏或修改自装 Mod。

## 着色器准备与对局验证

- 制作本地完整包时，构建机需要可用的 Windows 编译工具链。打包器会构建并检查 `build/shaderaot.exe`，同时检查 glslang。玩家使用 `--no-toolchain` 制作的包也可以运行增量预编译。工具与着色器缓存版本不符时需要重新制作本地完整包。
- 默认只从本地缓存选取版本、文件名和头部检查通过的通用顶点及像素着色器，包括匹配 glslang 版本的 SPIR-V 和当前 DXBC，并合并压缩为单个 `dump/shadercache/seed.tar.zst` 种子包随完整包分发（避免数万个小文件拖慢打包、压缩和拷贝）。玩家首次双击启动时会自动弹出进度条将其释放到 `dump/shadercache/` 并删除种子包。加 `--no-shader-cache` 可省去这批文件。驱动缓存、使用历史和完成标记均不迁移。首次准备会扫描并补齐缺项。完整包内可运行 `deps\python\python.exe tools\shader_aot.py --priority low`。
- 公开更新白名单保持不变，排除预编译工具、游戏库、游戏着色器及缓存。旧包若缺少工具，应使用新私有基线验证。不要把本地补丁放入公开更新。
- 游戏显示设置中的“着色器加载”可即时切换并保存到 `config/display.ini`。默认 `shader_mode = smooth` 按设置帧率共享每帧图形等待预算，60、120、240 FPS 分别为 1.5、0.75、0.375 毫秒。超时可略过当前绘制。`shader_mode = complete` 等待编译结束，遇到未缓存的变体可能长时间停顿。两种模式都保留真实编译失败的处理。
- `SSBU_SHADER_WAIT_US` 可覆盖流畅模式的图形预算，0 关闭，最大 10000 微秒。两后端的 `SSBU_SHADER_MATCH_WAIT` 默认 2 秒，0 关闭对局等待。首次全量预编译及启动预热时间另计。
- 在独立的测试目录分别使用 Direct3D 11 和 Vulkan。核对 `build/play.log` 的实际后端、预编译退出结果、`match shaders` 的就绪和缺失数、首次和再次释放同一招式的跳过绘制增量及帧时间。分别测试冷缓存、二次启动、角色或场景切换和联机加载。

## 更新和测试

制作时可追加 `--repo YOUR-OWNER/OpenSmash-Lite --channel testing`。也可以修改包内 `portable/update.json`。

```json
{"repo":"","channel":"testing"}
```

本地目录优先于 OPENSMASH_REPO，再使用上述配置。空仓库跳过检查，拒绝上游。临时使用 `OPENSMASH_UPDATE=off` 可关闭检查。双击打开时检查，确认更新后退出启动器，由外壳应用并重启。也支持无窗口命令。

```powershell
$env:OPENSMASH_RELEASE_DIR = (Resolve-Path dist/releases/2.0.0).Path
$exe = (Resolve-Path dist/private/Lite-1.0.0/OpenSmash.exe).Path
Start-Process $exe -ArgumentList '--lite-check' -Wait -PassThru -WindowStyle Hidden
Start-Process $exe -ArgumentList '--lite-update' -Wait -PassThru -WindowStyle Hidden
Remove-Item Env:OPENSMASH_RELEASE_DIR
$env:OPENSMASH_REPO = 'YOUR-OWNER/OpenSmash-Lite'
```

检查状态见 portable/update-status.txt，诊断见 build/launcher_update.log、portable/bootstrap-error.log。仅下载散列有变化的组。解包只允许替换本机清单已登记、不可变、未被本地修改的文件。portable/updates 中保留 pending.json、事务日志和 .old 备份。应用时重新检查散列，在临时工作目录运行 ssbu.exe --game-library。失败恢复整批及旧清单。断电后从外壳重启可恢复并重放暂存事务。成功后 portable-manifest.json 记录新版本和受管哈希。新增文件或变更更新协议需要新基线。

以下实测命令会另复制一份完整包，目标目录须为新的 build 子目录。预留一整包的磁盘空间。只在有权使用的本机运行。可选 `--cache 文件路径` 提供本地插件，`--probe` 执行无窗口 Skyline 引导。

```powershell
python -m tools.packager.smoke dist/private/Lite-1.0.0 dist/releases/2.0.0 build/lite-smoke --probe
python tests/test_lite_packager.py
python tools/dev/runtime_compile_check.py --game-dll --tree build/lite-check
dotnet run --project tests/core
dotnet run --project tests/launcher_yuzu_ui
```

打包和便携支持代码基于 OpenSmash Packager 的 MIT 授权版本，原许可保存在本目录的 LICENSE。第三方组件和游戏内容受各自的许可和使用权约束。
