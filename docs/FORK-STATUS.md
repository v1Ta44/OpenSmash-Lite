# OpenSmash-Lite 实施状态

## M2-A（2026-12-20）

### 已完成

- 资产 Mod apply 零重链接，代码 Mod 使用独立 DLL 和内容/build/ABI 缓存。
- 缺失 hook、inline hook、patch 默认阻止主程序全量重生成，支持显式 `--allow-relink` 和环境变量授权。
- 核心依赖入口 `tools/lite_presets.py` 已提供 JSON 状态、SHA-256 校验、离线目录/ZIP 导入和原生 ParamConfig 去重。
- Training Modpack v7.1.1 已内置预设，支持 `status`、`prepare`、`enable training`、`disable training`，启停会恢复 vanilla 或其他 Mod 状态。
- OpenSmash.Core 与 WinForms Mods/Plugins 页面已加入核心准备和训练场开关。现有 Yuzu 导航契约保持不变。
- `tools/skyline_seed/` 未添加未经验证的条目。

### 官方版本和校验

Training Modpack release URL 为
`https://github.com/jugeeya/UltimateTrainingModpack/releases/download/v7.1.1/TrainingModpack.zip`。
ZIP SHA-256 为 `edf1ca8fdf479feb801e6afacc3abf440e05263af9f5d872d0d16978fb6590d9`。三个 NRO 的 SHA-256 记录在 `tools/lite_presets.py` 和架构文档中。

### 依赖矩阵

| 依赖 | 管理方式 | 状态 |
| --- | --- | --- |
| `libparam_config` | runtime 原生实现 | 默认跳过外部 NRO |
| `libnro_hook` | 固定版本元数据和 SHA-256 | 按需获取/本地导入 |
| `libthe_csk_collection` | 固定版本、移植表和 SHA-256 | 未宣称完整 API 等价 |
| `libone_slot_eff` | 固定版本和 SHA-256 | 按需获取 |
| `libsmashline_plugin` | 固定版本和 SHA-256 | 保留正式库依赖 |
| `libarcropolis` | 固定版本、资源包和 SHA-256 | 保留 VFS/菜单依赖 |
| Training Modpack | v7.1.1 release ZIP 和三个文件哈希 | 需要 13.0.5 真实 dump 做目标匹配 |

### 测试结果

| 范围 | 通过 | 跳过 | 失败 |
| --- | ---: | ---: | ---: |
| M2-B 精简 Python 套件 | 84 | 4 | 0 |
| OpenSmash.Core | 629 | 0 | 0 |
| Launcher Yuzu UI | 31 | 0 | 0 |
| Windows runtime 编译、链接和 `--game-dll` | 通过 | - | 0 |

未进行真实游戏启动、训练场实操、真实 hook 命中或 SDL3 手柄验证。

### M2-B 已完成

已删除社区动态、Discord 账号/状态、竞技和排位页面、在线人数/社区轮询、旧 Standalone 生态开关及对应 UI/测试。保留 `tools/ladder.py` 编译依赖、`tools/weblauncher/` 跨平台启动依赖、全部 online/rollback/NEX/relay/region/Yuzu/HostJoin 文件、M2-A Mod/训练场管线和 `LICENSE`、`NOTICE.md`。

剩余风险是实机验证。真实 SSBU dump、训练场启动、hook 命中、网络大厅实连和 SDL3 手柄尚未在本轮运行。
