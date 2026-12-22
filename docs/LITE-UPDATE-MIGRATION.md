# Lite 2.1.0 双源更新与旧版迁移

## 给玩家

本次合并输入延迟调整与 Yuzu 界面分支，并包含 2.0.5 至 2.0.8 的既有修改。沿用 testing 通道和 AVX2 基线。

- 2.0.4 至 2.0.8 能访问 GitHub 时，在原启动器中更新一次即可。旧更新脚本先校验并替换外壳、界面和运行时，新界面首次启动时安装内嵌更新脚本，并切换为 Gitee 优先、GitHub 备用。
- GitHub 无法访问时，从 [Gitee 发行版](https://gitee.com/vitas233/OpenSmash-Lite/releases) 下载 `OpenSmash-Migrate-2.1.0.exe`，关闭游戏和启动器，把它放在原安装目录中，与 `OpenSmash.exe` 同级，然后双击。它先迁移更新器和外壳，再从国内源完成同一次升级。单独下载该工具即可，无需下载完整游戏包。
- 工具必须从项目的正式发行页获取。旧客户端首次接收桥接版时仍依赖原有 GitHub HTTPS 与散列校验，首次手动运行迁移工具也依赖下载来源的可信性。新更新器对之后的清单强制验证项目公钥签名。
- 保留原目录和存档。不要把更新 ZIP 当作完整安装包，也不要手动覆盖 `portable-manifest.json`。存在待应用更新时，先让原外壳完成更新。受管文件被本地修改时会拒绝覆盖，错误记录在 `portable/bootstrap-error.log` 或 `build/launcher_update.log`。
- 迁移工具自身无需 GitHub，后续下载仍需要至少一个发布源可访问。更新失败时保留旧文件或回滚。原始 2.0.4 完整安装已删除，兼容性通过历史更新器源码、公开历史资产与重建安装目录验证。

## 替换启动器时出现 WinError 5

当前源码中 `Restart OpenSmash.exe to finish the Lite update.` 仅在界面没有收到 `OPENSMASH_PORTABLE=1` 时显示，更新仅完成暂存。若通过迁移工具仍显示该提示，需要对照实际分发的界面二进制和日志，不能仅凭截图认定用户打开错了文件。2.1.0 迁移工具依赖安装中的旧界面实现 `--lite-update`。新工具直接运行内嵌更新器暂存和应用更新，不启动旧界面，避免依赖旧二进制的参数处理。另对直接启动的新版界面增加外壳转交，保留命令行参数。

若日志在 `os.replace(...OpenSmash.Launcher.exe.new, ...OpenSmash.Launcher.exe)` 报拒绝访问，说明已经进入本地安装阶段。优先关闭游戏及该目录的所有 OpenSmash 程序后重试。重复启动、尚未退出的界面进程、文件只读、目录权限或安全软件占用都可能产生该错误。截图不能单独判定具体占用者。不要删除存档、整个安装目录或手动修改本地清单。

2.1.1 更新器增加 Windows 写入预检、短暂占用重试和中文错误信息。预检失败时尚未修改安装文件。替换期间遇到占用则回滚，保留 `pending.json` 和已下载 ZIP 供重试。外壳按安装目录互斥，重复启动不会再次应用更新。迁移工具会先尝试恢复 `failed.json` 中尚未完成的升级，恢复过程沿用清单、签名和 ZIP 校验，再迁移更新器。既有 2.1.0 下载附件不原地替换，修复工具应作为独立新文件发布。

这次修复不会解除 ACL、清除只读属性或关闭安全软件。若完全退出后仍报错，应收集 `portable/bootstrap-error.log`、`portable/bootstrap.log` 和 `build/launcher_update.log`，检查具体路径权限及安全软件记录。

## 更新规则

默认源为 `gitee/vitas233/OpenSmash-Lite`，备用为 `github/v1Ta44/OpenSmash-Lite`。Gitee API 使用降序发行列表，允许缺少 GitHub 的 draft 字段。下载保存稳定发行附件地址，允许跳转至 `foruda.gitee.com`，不保存有时效的签名直链。网络失败可切换来源，附件切换要求清单内容完全相同。签名、散列、文件白名单或 ISA 校验失败直接停止。

清单仍使用 schema 2，旧更新器可以理解。ZIP 组、文件成员白名单和本地受管文件集合不扩大。`portable/update.py` 与 `portable/update.json` 通过已校验启动器内嵌资源进行独立事务迁移。迁移更新本地散列，但不冒充完成版本升级。单独迁移日志与备份位于 `portable/updates/migration`。新版外壳与界面均包含更新脚本，脚本版本用于防止旧界面回写新版脚本。

新更新器先验证 RSA-3072 / SHA-256 分离签名，再验证 ZIP 散列和成员散列。暂存保存原始签名清单，应用时离线重新验证，禁止替换 pending 元数据。算法实现使用既有 PyCryptodome。旧包已有 pycryptodomex 依赖。

## 发布者操作

在 `codex/release-2.1.0` 开发，GitHub 保留完整源码。Gitee 初期作为公开发行镜像，源码对应 GitHub 清单中的 commit。Gitee 未配置 Git 命令行凭据时，可用已登录网页维护镜像说明和发行附件。

先提交源码并完成测试，再构建和导出。

```powershell
dotnet publish OpenSmash.Launcher -c Release -o build/lite-launcher-2.1.0 -p:Version=2.1.0
python -m tools.packager split --jobs 8
python -m tools.packager release --version 2.1.0 --channel testing --bootstrap --sign --migration --launcher build/lite-launcher-2.1.0/OpenSmash.exe
python -m tools.packager audit dist/releases/2.1.0
python -m tools.packager.signing verify --manifest dist/releases/2.1.0/opensmash-lite-release.json
```

仅发布通过审计的该目录文件，两个站点使用完全相同的字节。先上传 ZIP、迁移工具、签名和 SHA256SUMS，最后上传清单，避免客户端发现未完成的发行版。发布后以匿名 API 请求校验附件列表，再实际下载并校验清单、签名和附件。Gitee 标签只标记镜像说明版本，实际源码身份始终以签名清单的 commit 为准。

Gitee 普通项目当前单附件 100 MB、仓库附件总额 1 GB。启动器 ZIP 约 68 MB，可整包上传。每次发布前重新核对服务限制与实际体积。保留 2.1.0 桥接入口及最新可用发行版，清理历史附件前确认不会影响存量客户端。源码自动打包链接可能返回网页，应使用人工上传的发行附件。

发布签名密钥保存在开发者 Windows 用户目录的 `.codex/credentials/opensmash-lite-release.dpapi`，使用 CurrentUser DPAPI 保护，禁止上传或放入仓库。该文件依赖当前 Windows 用户的 DPAPI 主密钥，单独复制该文件到其他机器不足以恢复。当前尚未建立可跨机器恢复的加密备份，重装系统前必须安排备份与恢复演练。遗失密钥会使现有客户端无法接受新签名，需要另行发布可信迁移工具轮换公钥。

公钥 DER 的 SHA-256 指纹为 `becb51a19877dfc7e2a68ff0cdf348211a9fe53c25ee6590729513efa601115d`。

下一版修改更新器时同步递增 `UPDATER_VERSION`。不要重复初始化或覆盖当前密钥。新增受管路径、改变 ISA、更新游戏库或插件二进制需要单独的基线方案。
