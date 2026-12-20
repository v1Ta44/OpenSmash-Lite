# SSBU-Standalone 架构与路线图

基线为 **ab796501fc34a25175891c7af0f9387730f4e035**（2026-12-12，feat/yuzu-integrated-launch）。原则是先保留本地运行、Yuzu 兼容房间客户端、直连/LAN 与资产 Mod 路径，再把生态服务变成显式选项，最后逐步替换运行逻辑 Mod 的重型构建链。不得把 dump/、密钥、游戏文件、.nro 或构建产物纳入版本控制。

## 1. 旧仓库核对

只读查询 v1Ta44/SSBU-yuzu 默认分支 yuzu。GitHub API 报告最近提交 32846c14870b，日期为 2026-11-02，标题为记录 Yuzu 0.3.0 稳定版审批。GitHub compare API 无法以 ab796501 为旧仓库基点，因为该提交不在旧仓库对象图中（请求返回 404/422）。另将两个提交树的路径与 blob SHA 逐项对照，目标基线有 1946 个跟踪路径，旧分支树有 857 个路径。该树对照不是可直接 cherry-pick 的共同祖先差异。

旧分支包含目标基线没有的功能族，不能判为旧功能全已涵盖。

| 文件/功能 | 旧分支用途 | 建议 |
| --- | --- | --- |
| runtime/net_minilobby.c、tools/net/ssbu_lobby.py、tools/net/test_ssbu_lobby.py | 自托管大厅协议、LAN/自建大厅配对与寻找对手 | M2/M3 评估协议与部署复杂度；本地直连/LAN 优先，不默认引入大厅服务 |
| runtime/rb_*、tests/rbn_pair.py、tests/lbr_pair.py 等 | 回滚模拟、状态捕获及房间/大厅对战网络流程 | 有价值但与游戏地址、状态页和旧网络协议强耦合，暂不迁入；先独立复核正确性、版本适配和关闭回滚后的离线等价性 |
| runtime/yuzu_ldn.c、runtime/yuzu_net*.c、runtime/yuzu_packet.h、tests/yuzu_backend.c | 旧版 Yuzu LDN / 房间传输实现 | 目标已有 runtime/net_yuzu.c 与 runtime/net_yuzu_wire.c 及相应 UI，保留目标实现；只对协议互通差异做测试，不整套替换 |
| extensions/net_delay/ | 原生延迟控制扩展与面板 | 目标已有 Yuzu 房间参数 UI，暂不迁入；对照需求评估是否形成通用输入延迟选项 |
| fighter_sdk/、mods/ | 新角色/动作代码 Mod SDK 和样例 | 目标有 runtime/hle_native_mods.c 的 Windows DLL 接口，SDK API 不同；可借鉴开发体验，需单独审计许可证和 ABI |
| runtime/ 中 Vulkan、退出流程、Linux/macOS 修复及相关测试 | 独立运行时修复与平台适配 | 不按文件缺失直接搬运；逐项对照当前 runtime、测试和上游历史后择优吸收 |

核对结论是旧仓库仍有缺失的独有功能，最显著的是回滚对战/匹配和旧 LDN 实现。它们不等于当前 Yuzu 房间客户端的缺失补丁，不能基于文件名自动迁移。此审计以 GitHub API 读取的提交/树和本地基线树为证据，不声称已完成共同祖先逐提交 patch-id 比较。

## 2. 去平台化文件映射

| 模块/文件 | 现状与耦合 | M1 | M2/M3 |
| --- | --- | --- | --- |
| runtime/net_discord.c、runtime/net_discord_core.c、runtime/net_discord*.h、runtime/macos/discord.c | SDK 富状态、Discord token/授权和游戏 RPC；外部 discord.txt 与 SDK 文件可使 runtime 自动连接 | 默认要求 SSBU_STANDALONE_ECOSYSTEM=1 才启动 | 保留为显式可选功能；分离账号授权、RPC 和 Discord 房间身份依赖 |
| runtime/net_nex_ranked.c | NEX/官方竞技相关运行时网络路径 | 保留编译支持，默认离线配置不进入 | 盘点 NEX 调用点和协议依赖，建立独立开关及离线回归 |
| runtime/net_results.c | 在线比赛结果提交/排名联动 | 不因离线默认而删除 | 以网络 backend 能力协商隔离，未配置服务时无网络副作用 |
| runtime/net_relay.c、runtime/net_region.c | 官方大厅/中继、区域发现和官方地址选择 | online_server.txt 新配置默认为 off，不自动连接 | 归入可选官方服务 backend；保留 custom、lan、private 和 Yuzu |
| tools/ladder.py | 排位/梯子相关服务工具 | 启动路径不调用 | M2 隔离服务入口，确认无本地构建引用后 M3 删除或迁出独立扩展 |
| tools/discord_fetch.py、tools/online_files.py | 下载 Discord SDK/应用配置的在线资源 | 默认游戏不启动 Discord；检查构建步骤的下载调用 | 改成显式 --with-discord / 配置资源，默认不拉取 |
| tools/update.py、tools/install_opensmash.ps1、tools/linux/install_linux.py、tools/mac/install_mac.py | 更新源码/依赖和重建流程 | GUI 启动时不检查上游更新；用户显式调用更新仍可用 | 将上游渠道、版本检查、下载重建作为可选 updater；为 fork 更新源提供独立配置 |
| online_server.txt、OpenSmash.Core/OnlineSettings.cs、OpenSmash.Launcher/SettingDefaults.cs | 缺失配置曾由 EnsureLine 补成 auto 并连接官方大厅 | EnsureLine 写 off，UI 保留 Offline/LAN/Private/Custom/Yuzu 选项 | 明确迁移旧配置的规则，不覆盖用户已有选择 |
| OpenSmash.Avalonia/Updates.cs、ExternalChanges.cs、MainWindow.cs | 启动时检查更新、社区数据、插件状态和 Mod 变化；更新可调用安装器并重建 | 更新和社区入口要求生态显式启用，Mod 检查保留 | 拆分本地 Mod 扫描和网络/更新检查，避免一个总开关连带阻断本地 Mod 工作 |
| OpenSmash.Avalonia/MainWindow.Account.cs、MainWindow.Discord.cs、DiscordAccount.cs、DiscordPresence.cs | 账号恢复、token/票据、社区页和 Rich Presence | 禁用自动初始化，Discord runtime 默认关闭 | 可选账户插件化；Yuzu/直连联机不依赖账号 |
| OpenSmash.Avalonia/Visuals/CompetitiveArtwork.cs、CommunityArtwork.cs、Mastery.cs、RankedBoard.cs | SSBU Arena 排位、竞技卡片和在线数据 | 默认隐藏竞技入口，不设置竞技锁 | M3 迁出可选社区面板或删除未使用服务 UI |
| OpenSmash.Launcher/LauncherForm.*（Account、Community、Discord、Competitive、Arena、Release） | WinForms 启动器也有登录、刷新、更新、Arena 页面 | 启动登录/社区刷新/更新检查关闭，竞技 UI 隐藏 | 与 Avalonia 收敛到 Core 模式接口，后续统一删减旧启动器重复实现 |
| OpenSmash.Core/Account.cs、OnlinePass.cs、OfficialLobby.cs、LobbyBoard.cs、RankedBoard.cs、Updater.cs | 服务端票据、大厅 API、排名及更新协议 | 不从默认启动链触发 | 确认第三方/官方联机需要后分拆为可选服务适配器 |
| tools/weblauncher/launcher.py、discord_account.py、server_region.py | 浏览器启动器、Discord 登录和区域/大厅请求 | 不作为默认入口 | M2 停止默认打包/启动，M3 删除或独立维护 |
| OpenSmash.Launcher/LauncherForm.HostJoin.cs、OpenSmash.Avalonia/MainWindow.HostJoin.cs、runtime/net_yuzu.c、runtime/net_yuzu_wire.c、Yuzu UI 与 OpenSmash.Core/YuzuRoom.cs | 直连/私房和 Yuzu 兼容房间客户端 | 保留；离线为初始值，Yuzu 选项继续可见且契约不变 | 增加端到端兼容性测试，整理为独立连接 backend |

SSBU_COMPETITIVE 在基线跟踪源码中没有匹配引用，M1 不新增虚构的运行时锁。竞技隔离目前针对 launcher 自动入口；net_nex_ranked.c 等保留编译但在离线配置下不触发。OpenSmash.Core/OnlinePass.cs 与官方大厅票据的耦合是进一步拆除官方服务时的重点。

## 3. Mod 管线审计与低折腾设计

### 当前流程

**零编译资产层**：tools/mods.py apply 根据开启 Mod 生成 dump/mods/overlay.bin 和分层 romfs.cfg，重排 data.arc 的目录/文件表，支持文件覆盖、新增资源、皮肤槽位、UI、音频流，以及 .xmsbt、.prcx、.prcxml 合并。runtime/hle_fs.c 按层读取。普通资源改动不生成游戏 C，也不应触发重链接。tools/build_game.py 的首次游戏准备仍需读取用户本机游戏文件并生成运行时，这是安装基线成本，和每次切换资产 Mod 不同。

**代码插件层**：tools/skyline.py 读取 skyline/plugins、Mod plugin.nro 和开关状态，tools/recomp.py 把 NRO 转 C/目标文件。Windows 通过 cache_mod_plugins 翻译成各自 DLL，写 skyline/plugin_dlls.txt，runtime 分别加载。Linux/macOS 的 Mod NRO 当前并入主程序，切换可能需要 relink。tools/build_game.py 驱动完整游戏 C 的生成与链接。

痛点在 hook 目标：runtime/插件记录 dump/skyline/hooks.txt，tools/recomp.py 需要让对应函数可 hook。如果目标函数的直接调用没有合适 dispatch slot，会重新生成该模块的 C；目标位于 main 时可能触发耗时的 main 全量再生成，后续再链接程序。plugin_dlls.txt 只解决 Windows 插件载荷单独 DLL 化，不能补出缺失的游戏 hook 点，也没有消除非 Windows 的静态整合。

### 六个标准依赖现状

| 依赖 | 当前状态（tools/std_plugins.py、tools/skyline.py） | 内置判断与建议 |
| --- | --- | --- |
| libarcropolis.nro | 4.1.1，下载后校验 SHA-256；资源包还抽取 ARCropolis 菜单资源；状态 runs | 高价值但体量大，依赖虚拟文件系统、模块/符号与插件加载链；M2 先把已覆盖的资源/VFS 行为纳入原生实现，兼容性通过后再考虑整库内化 |
| libparam_config.nro | 6.5，std_plugins 标为 native，独立 NRO 在本 runtime 会挂起；Moveset 还会自带实现 | hle_paramconfig.c 仅覆盖 int/int64/float 查询和现有 TOML 表/槽位逻辑，不是完整 ParamConfig API。先列 API/类型/生命周期差距，避免宣称完整替代 |
| libthe_csk_collection.nro | 6.0.1，runs，通过 tools/ports/the_csk_collection-6.0.1.txt 从 13.0.4 地址适配 13.0.5 | hle_skyline.c 提供相关选择画面能力但并非全功能等价。先对照模块/函数/patch 表和新角色规模测试，再决定内置覆盖面 |
| libone_slot_eff.nro | 13.0.5 build，runs | 适合把已知特效槽位映射规则纳入受测原生代码；不能把任意插件代码自动替代为通用逻辑 |
| libsmashline_plugin.nro | Smashline 2.0.0，runs；runtime 有 Skyline/模块加载和 hook 支持 | hle_skyline.c 不是完整 Smashline。原生内化需覆盖 registry、ACMD、状态/模块 API、线程与异常语义，属于高风险大项 |
| libnro_hook.nro | 0.4.0，runs | runtime 已实现若干 NRO/模块与 hook 支持，但不能据此认定 API 完全等价；先用插件 API 对照测试再合并 |

### 三层目标架构

1. **L1 零编译开箱即用**：把现有 mods.py + overlay.bin/VFS 路径作为 Mod 首选。规范 mods/<name>/ 目录、资源冲突预览、启停后只重算 overlay；普通资产类 Mod 不调用 Skyline build/relink。测试资产、音频、MSBT、PRC、槽位和恢复到 vanilla 的字节/索引一致性。
2. **L2 常用依赖原生内置**：按需求和覆盖面逐个把 ParamConfig、One Slot、CSK 常见行为、NRO hook 能力内置到 runtime。每项采用 feature flag/兼容层，维护 API 覆盖清单和对应回归。ARCropolis 与 Smashline 不能以一个空壳替代，需拆分高频子功能并明确剩余兼容依赖。
3. **L3 长尾代码 Mod 解耦**：Windows 现有 plugin_dlls.txt + 每插件 DLL 是最接近目标的基础，可避免修改插件时重链主 exe，但仍受 hook 目标生成约束。建议稳定 runtime hook ABI 与版本化 guest-call API，将 plugin DLL/NRO 翻译结果按 NRO hash + game build ID 缓存为独立模块，加载器只校验 ABI 并载入模块。对新增 hook 点优先使用通用 dispatch/trampoline，禁止缺目标时自动触发 main 全量生成。非 Windows 再扩展相同独立模块装载，避免将每个 DLL 静态塞回程序。轻量解释执行适合窄 DSL/事件规则，不能承载任意 ACMD/Rust ABI，作为有限类型 Mod 的补充，不作为通用 Skyline 替代。

## 4. 里程碑

| 里程碑 | 范围 | 验收标准 |
| --- | --- | --- |
| M1 独立默认基线 | 关闭启动时上游更新/社区/Discord，默认离线，保留 Yuzu、LAN、直连和本地 Mod | 新配置不产生官方大厅连接；旧配置不被覆盖；LauncherYuzuUiTests 与 test_yuzu_*.py 原契约通过；构建/测试目标无断链 |
| M2 原生高频依赖 | 盘点六依赖 ABI，选择 ParamConfig、One Slot、CSK/NRO hook 优先实现 | 每项提供功能矩阵、开关和真实 Mod fixtures 测试；普通资源 Mod 始终不生成或链接游戏代码 |
| M3 插件模块化 | 固化独立模块 ABI、hash 缓存和 hook dispatch，处理 Linux/macOS；拆移生态 UI/工具 | 启停/替换代码 Mod 不触发 main 全量生成或主程序重链接；缺失 hook 明确失败并给出本地替代路径；离线及 Yuzu 端到端回归通过 |

## 5. M1 已落地范围

M1 将 online_server.txt 首次补行设为 off。SSBU_STANDALONE_ECOSYSTEM=1 是上游更新、社区/账号/RPC 和竞技 UI 的显式启用开关，默认不设置。Windows 与 macOS Discord runtime 也遵循该开关。已存在的自选服务器配置不会被重写。具体验证结果见 docs/FORK-STATUS.md。
