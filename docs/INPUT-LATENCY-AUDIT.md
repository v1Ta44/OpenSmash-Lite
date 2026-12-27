# 输入延迟审计与两轮实测

**2.2.0 后续审计**见[从手柄到画面和声音](INPUT-FEEL-2.2.0.md)。第 6 节记录 Gate 推出时的行为。新版默认依旧自动切换，另可在启动器的高级显示设置中让训练和联机共用一档。

第一轮基点 `ab3ed484`，第二轮基点 `51465171`，Windows x64 AVX2。游戏逻辑仍为 60 Hz，`SSBU_FRAME_INDEX` 默认仍为 1。现有配置中明确指定的队列深度继续生效。第二轮的实测交接顺序和限制见第 5 节。

**当前 Windows 默认值见第 6 节。** 第 1 至 5 节保留当时构建的默认值和测量条件。用新运行时在线下复现前两轮的优化组合时，请显式设 `SSBU_ONLINE_LATENCY_GATE=1`，并核对既有的队列深度配置。

## 1. 各层结论和证据

下列外部链接固定到实际查阅的版本。仅比较机制，未引入第三方实现、插件或二进制补丁。

| 环节 | 参考行为 | Lite 的差异及处理 |
| --- | --- | --- |
| Atmosphère | [libstratosphere hid_api.cpp](https://github.com/Atmosphere-NX/Atmosphere/blob/5a18bc2f00f87a53d229c65d8060e29eeff40b17/libraries/libstratosphere/source/hid/hid_api.cpp#L46-L86) 设置 Npad ID 和样式，按 ID 取一条 SystemExt 状态，检查已连接标志，再合并按键。 | 这是 HID 的调用端，无法从它推出零售系统的 Npad 服务周期、GC 线速、校准曲线或 VI 驱动时序。Lite 的 [hle_hid.c](../runtime/hle_hid.c) 按游戏请求和玩家样式返回当前状态，不合并各玩家。 |
| Eden 0.2.0 的更新与历史 | [resource_manager.cpp](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/hid_core/resource_manager.cpp#L44-L51) 把 Npad 事件排为 1 ms，注释称硬件为 4 ms。[共享内存](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/hid_core/resources/shared_memory_format.h#L22) 每个 LIFO 有 17 个槽，[ring_lifo.h](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/hid_core/resources/ring_lifo.h#L38-L54) 有效计数最多 16。[npad.cpp](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/hid_core/resources/npad/npad.cpp#L594-L625) 按写入递增各自的采样号，GC 同时写 FullKey 与模拟扳机。 | Lite 后台更新快照，普通读取沿用全局递增号。插件另有计数和读取路径。回滚由 [rb_pad / rb_pad_sampling](../runtime/hle_rb_core.c) 按输入带、逻辑帧以及暂停补偿取样，离线高帧率有独立分支。以真实时间重写采样号会令重跑同一帧的结果依赖线程调度，故保留原契约。 |
| GC 适配器 | Eden [gc_adapter.cpp](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/input_common/drivers/gc_adapter.cpp#L98-L126) 用 libusb 中断传输，16 ms 是超时。稳定读数校准原点，轴差先除以 100。 | [hle_padusb.c](../runtime/hle_padusb.c) 的 057e:0337 走 WinUSB 中断管道或重叠 HID，0x13 启动，0x21 报告含四个端口。100 ms 管道超时、50 ms 事件等待上限都不决定轮询频率，HID 超时后保留在途请求。两个读取线程层级均已为 ABOVE_NORMAL。保留超时和拷贝，在完整报告解锁后、震动 I/O 前通知汇总线程。实际 Hz 以每秒成功报告计数为准。 |
| Pro 与 GC 轴 | Eden [input_converter.cpp](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/hid_core/frontend/input_converter.cpp#L416-L440) 做径向死区、范围与限幅，[emulated_controller.cpp](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/hid_core/frontend/emulated_controller.cpp#L976-L1047) 摇杆和扳机按 0x7fff 换算。 | [hle_pad.c](../runtime/hle_pad.c) 的普通 Pro 默认内外圈 0/100，反转 Y、半径限幅并取整。普通 GC 回退 10/98，适配器默认 gc_switch 模式取稳定中心（32 个报告），主摇杆/C 杆半径 56/44，扳机扣静止量后按 150 计，保留显式覆盖。PC 模式受适配器截断只能估算。Switch 2 USB 使用设备校准，缺失才自校准。不调整上述数值。 |
| 扳机与边沿 | Eden [GC 映射](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/hid_core/resources/npad/npad.cpp#L456-L468) 单列模拟量并转换肩键，另有累计按键位的 press_state。 | Lite 的 GC 结构在 +36/+40 写 0…32767，游戏判定严格大于 0x27FF。默认 31 档原值透传，自定义档仅在阈值两边修正，数字 L/R 全压。保留游戏自行比较前后状态的行为，不把短按累计成另一帧的边沿。 |
| VI 与 BufferQueue | Eden [生产者](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/core/hle/service/nvnflinger/buffer_queue_producer.cpp#L475-L526) 可替换允许丢弃的队首。[core](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/core/hle/service/nvnflinger/buffer_queue_core.cpp#L68-L98) 默认上限 2，受预分配、覆盖及异步模式影响，64 是槽表容量。[合成器](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/core/hle/service/nvnflinger/hardware_composer.cpp#L190-L239) 按 swap interval 记释放帧，[Conductor](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/core/hle/service/vi/conductor.cpp#L70-L75) 先合成再发 vsync。 | [ipc_vi.c](../runtime/ipc_vi.c) 保持游戏三个窗口槽轮转，取最早 QUEUED，旧 ACQUIRED 可延至放行时释放。保持先释放缓冲、等待帧尾退出（上限 2 ms）、再发 vsync 的顺序。调 PC 驱动队列不改变槽位次序，也不主动丢游戏帧。 |
| 呈现和索引 | Eden [vk_swapchain.cpp](https://github.com/yungcheeze/eden/blob/ee188168c12188340961314e1dfc70a4f7ad4f7a/src/video_core/renderer_vulkan/vk_swapchain.cpp#L44-L86) 按设置和可用模式回退，交换链图像数还受 surface 限制。[ssbu-less-lag](https://github.com/The-Braxeo/ssbu-less-lag/blob/a05cad37b666dea6b920382748015b32834ccd3c/ultimate/ssbusync/ssbusync.toml) 归档公开配置与编译产物，配置禁用 vsync、保留 pacer、启用三缓冲且限定在线。[Ultelier sync-guest](https://github.com/project-ultelier/smash-ultelier/blob/9762f7736dc445495f872663cc3cc034a27d7744/crates/sync-guest/src/lib.rs#L225-L324) 将 vsync、pacer 和索引分开，暴露 0/1/2 策略。 | 归档没有可核对的 hook 源实现，guest 接口也无法证实驱动如何等待。Lite 的游戏纹理索引、VI 槽、Vulkan 帧资源和显示交换链是不同层。本轮只缩短后两层的排队机会，保留游戏侧时钟、索引与 frame hook。 |

## 2. 第一轮实现与复原

### CPU 和 GPU 余量

在原版 Vulkan 追踪里，刷新后约 1 ms 已有 I、约 2.5 ms 已有 Q，S 返回及 R 却在约 7 ms。未持有缓冲时，游戏可在 VI 解锁后立即 dequeue。等到 R 才开始计时会把 Q 配到上一拍，使 64 帧最大耗时长期过大。自适应路径在旧槽真正可用时起表，持有时在释放处起表。固定余量保留旧起点。读取 CPU 环时使用队列锁，统计 GPU 时不持有该锁。

- 周期取当前刷新倍率。保留最近 64 次 release→queue 最大值、近一秒 CPU 绘制提交完成最大值及默认保留 10 秒的 rollback 追帧耗时，取三者最大值，再留 GPU 余量。余下不足 0.5 ms 时不延后。
- 每 8 个符合条件的刷新读一次 120 帧异步统计。基本余量为 `0.9 + 0.10 × min(work95, 周期/2) + 0.5 × (work95 − work50)` ms。有校准数据时还取 `1.5 + 0.5 × (tail95 − tail50)` 和 `1 + max(after95, tail95) − 0.70 × 周期` 的较大值，最高为一周期。D3D11 查询会包括两次提交间的空闲，Vulkan 的 submit→end 与 tick→end 重叠，三者不能直接相加。
- 不足 32 个样本或无新样本时使用 4 ms。余量每次最多缩小 0.25 ms，放宽立即生效。前次延后后若无画面、未画完、队列等待超过 1 ms 或本次呈现跨过一周期，立即取消本次延后，退避 60 次刷新并至少恢复 4 ms 余量。VRR、变速与回滚重跑继续绕开延后。

### 输入与呈现

Windows 自动复位事件与 1 ms 高分辨率定时器任一到达就轮询。VI 在即将放行缓冲时通知。首次读键通常在放行约 1 ms 后，立即采集后再等一整毫秒容易错过。因此仅把紧接这次放行的一个定时间隔设为 0.35 ms，之后恢复 1 ms。WinUSB、HID 与 Switch 2 BLE 在释放设备锁后通知，重复通知可合并，设备报告本身不要求额外补采。SDL3/XInput 调用仍归输入线程，游戏、渲染和设备线程都不等待轮询完成。游戏本地单次读取的连接、样式、轴和按钮共用一个发布快照。键盘焦点、后台开关、脚本、插件和远端样式保持各自路径。事件降低相位等待，无法让设备提前发送报告。

| 变量 | 默认及 A/B 方法 |
| --- | --- |
| `SSBU_LOW_LATENCY_ADAPTIVE` | Windows 有时间戳时默认 1，0 还原固定 4 ms。非 Windows 需主动启用。 |
| `SSBU_LOW_LATENCY_MARGIN` | 0…60000 的固定毫秒值优先，4 还原旧计时。关闭时间戳也回退固定值。原有 `SSBU_LOW_LATENCY=0` 可完全关掉延后。 |
| `SSBU_LATENCY` | 覆盖 ini，范围 1…3。Windows 新配置或缺键为 1，已有 `latency=3` 会保留，需显式给 1 才能比较。其他平台默认仍为 3。D3D11 使用设备上限 1，Vulkan 请求 1 实际分配两套帧资源。用 3 还原。 |
| `SSBU_DXGI_WAITABLE` | 默认 0。1 创建带等待对象的翻转链，用 IDXGISwapChain2 设置上限，合成前在渲染锁外最多等 1 ms，创建失败重试普通链。短测未体现稳定优势。 |
| `SSBU_FAST_PRESENT` | Windows 自动档在已知 Hz ≥ 2 × 配置帧率时优先 Vulkan IMMEDIATE 或 DXGI sync 0 + ALLOW_TEARING，须驱动支持。0 还原旧选择，1 主动请求。显示同步失败而靠 Present 节拍时仍用 FIFO / sync 1。VRR 和变速保留既有优先级。 |
| `SSBU_VK_TEARFREE` | 正常速度、非 VRR、60 fps 时显式 1 优先 MAILBOX，缺失时用 FIFO。2 保留强制 FIFO 回退选项。默认 60 Hz 有 MAILBOX 就用，否则可用 IMMEDIATE。高刷新率允许撕裂。DXGI 选择 `SSBU_FAST_PRESENT=0` 并关闭 VRR 可撤销主动撕裂请求。 |
| `SSBU_INPUT_ALIGN` | Windows 默认 1。0 恢复定时器与原多次读取路径。无事件支持时也回退。 |

一次还原实验可在新进程中设置 `SSBU_LOW_LATENCY_MARGIN=4 SSBU_LATENCY=3 SSBU_FAST_PRESENT=0 SSBU_DXGI_WAITABLE=0 SSBU_INPUT_ALIGN=0`，清除额外的强制呈现设置。只比较一项时仅切换对应变量。启动日志显示实际后端、队列、呈现、余量模式和输入唤醒状态。

## 3. 第二轮预研 · 游戏纹理索引 0

**已复现的是整圈旧画面。** 用原版 D3D11、相同存档及脚本，把索引单独改为 0，1100 个战斗 Q 的 `(draw_entry − slot) mod 3` 全为 0，1100 个战斗 S 的 `now − picture` 全为 3。索引 1 的原版 D3D11 对照中，3400 个战斗 Q 的偏移全为 1。按分析工具的战斗范围过滤后，索引 0 得到 1096 张画面，年龄中位数 48.3 ms、p90 49.0 ms，15 次按键中位数 64.9 ms，2 个间隔超过 25 ms。历史 [hle_latency.c](../runtime/hle_latency.c) 记录 108 ms，本次未复现那个绝对值。仅凭它不能把全部延迟归给某个锁。

1. [hle_latency.c](../runtime/hle_latency.c) 的既有包装只在选择窗口纹理期间临时偏移计数。原函数读 `(count + 2) % 3`，实际偏移为配置的 0、1 或 2，与交换链 IMMEDIATE 模式互相独立。
2. [ipc_vi.c](../runtime/ipc_vi.c) 的 QUEUE_BUFFER 先记 `gpu_mark`。真正写入目标的任务可能在 Q **之后**才提交。`vi_ready_submit` 给上个排队槽记后续提交的完成号，缺失时下一次 Q 补记。`vi_ready_skip` 检查最老槽，默认轮询 12 ms、已排队 50 ms 时放行。随后 `take_oldest_held` 转交槽，`show_held` 在队列锁外等待 Q 之前的 mark。[gpu_queue.c](../runtime/gpu_queue.c) 的 done 仅代表 CPU 已执行提交，不能证明显存里的纹理版本正确或 GPU 已结束。
3. [gpu_present.c](../runtime/gpu_present.c) 解析 nvmap 地址加 offset。[gpu.c](../runtime/gpu.c) 把目标地址映射到最近一次 draw/clear 的任务逻辑帧。示例 Q 的逻辑帧 2118、槽 2、环项 2；显示槽 2 时 S 的当前帧已是 2119，目标最后写入标记却为 2116，仍有 1 槽排队。该标记代表提交意图，无法单独证明像素内容。卡住的第一项证据是生产和取用的版本关系。
4. [gpu_vk.c](../runtime/gpu_vk.c) 的 `vk_present_` 在渲染临界区中经 `outside → cmd` 复用命令资源，只有该帧槽上次已提交且尚未回收才等 `f->done`。然后 acquire、按地址找颜色目标、`compose` 做全局屏障及采样/复制，提交等待 acquired 信号，Present 等 swap_ready。常规呈现不逐帧等截图 fence。把 nframes 改成 1 会使下一帧录制串行等前帧，历史 RTX 2070 SUPER 仅 17–43 fps。保留最少两套资源。
5. [gpu_d3d11.c](../runtime/gpu_d3d11.c) 的 `d3d11_present` 在 `enter/leave` 之间按 guest 找 surface，读 SRV 绘到 final，再绘到 back buffer，调用 Present。此时同一上下文的后续写入不能穿过临界区。驱动可在资源冲突或队列限深时阻塞。常规路径没有专门等待该纹理的 CPU fence。GPU 时间戳 DONOTFLUSH 读取不强制排空。**不可持渲染锁等待尚需该锁的绘制任务。**

第二轮先在运行时按 guest 地址、槽和提交序号记录写入代次，分段计时 VI 等待、渲染锁、资源复用 fence、acquire 和 Present。验证队首目标是否已拥有所需代次，再试验锁外等指定写入、在生产者提交末尾用独立只读副本或双版本纹理交给合成器。为副本记录完成信号与回收代次，超预算继续显示上一张已完成画面。禁止直接跳过 ready 检查、全设备等闲、提前释放仍被读取的槽或多发 vsync。单独验证回滚 load 后代次失效、连续重跑、菜单切换、实机帧率及 [ADR 0001](adr/0001-visual-features-never-change-the-fight.md) 的回放与联机门槛。第一轮未实现这些实验。第二轮实现与结果见第 5 节。

## 4. 复测方法与验收口径

Windows，RTX 4060 Laptop GPU，驱动 610.62，显示器报告 240 Hz。隔离目录 `build/checks/latency-r1` 内用 `runtime_compile_check.py --tree ... --game-dll` 分别生成原版与改版运行时。只取 exe 和运行时依赖，在单独目录与 Lite-2.0.4 原 DLL 的逐字节副本同放，不把编译检查的小型测试 DLL 当成游戏。每次复制同一份存档，禁用插件，两个后端各预热一次，共用隔离的着色器缓存。原版计时在修改源码之前完成。

### 驱动同一场景

- `SSBU_HEADLESS=1`，离屏窗口 640×360，render scale 1，clock pacing，60 fps，`SSBU_VOLUME=0`，`SSBU_SKIP_MOVIES=1`，`SSBU_RB=0`。分别指定 `SSBU_RENDERER=vulkan` 和 `direct3d11`。正式测试不设变速、不做像素回读。显示文件只写 `window = windowed` 和 `pacing = clock`，使缺键时的默认值实际生效。
- `SSBU_FIXED_SEED=1`、`SSBU_DETERMINISTIC=1`、`SSBU_DEBUG_END=3400`。设置独立的 `SSBU_DATA_ROOT`、`SSBU_DISPLAY`、`SSBU_SHADER_CACHE`、`SSBU_LAT_TRACE` 及 `SSBU_FIGHT_HASH` 路径。用下面的 PowerShell 设置场景，启动隔离 exe 并传入隔离的 dump/modules 路径。使用同一存档，其他存档可能需要调整菜单步骤。

```powershell
$env:SSBU_DEBUG_MATCH = 'p1=mario,p2=donkey,p2=human,stage=end,form=normal,stock=9,items=off,hazards=off'
$env:SSBU_SEQ = '@movie 60 @until:2500-9000/30:A/120 60:SUP/30 20:SLEFT/18 30:A 90:PLUS 100:A @untilmark:module:lua2cpp_donkey:A+PLUS/40/6 @fight 520 ' + ('48:A/4 ' * 90)
python tools/latency_trace.py --json $env:SSBU_LAT_TRACE
```

### 如何读数

- [latency_trace.py](../tools/latency_trace.py) 以战斗 Q 的逻辑帧范围过滤。画面年龄是 I 到对应 S 起点，S 包围整个 `present_frame`。落后量取 S 写出时的当前逻辑帧减目标最后写入帧，可能受呈现期间游戏继续执行影响。帧换算按 16.667 ms。按键时间以 P 从无到有、随后首个 C、再到对应画面的 S 起点计算，固定对手不动，避免混入受击等无关变化。该指标不含手柄传输、面板扫描或像素响应。脚本绕过 P1 的物理手柄。
- 日志中第一次分钟汇总包括启动和菜单。平均延后是有计划延后的刷新中，计划延后时长的均值，数值越大表示离下一刷新越近。不能将 R 的两个时间戳之差直接当作计划延后，因为其中也有 Present 等待。GPU 分位数来自该时刻最近 120 个异步样本。新 R 在原两列时间后追加计划延后、余量（均为 ms）和累计保护触发次数，旧分析器仍可读取。
- “晚帧”计数包括队列或未绘制保护，改版还捕捉跨周期的 Present。“长间隔”是已知战斗画面的相邻 S 起点间隔超过 25 ms。游戏丢刷新取日志中第 300 到第 3600 个战斗逻辑帧的累计值之差。三种计数的范围和含义不同。确定性模式抑制额外逻辑步进，正常玩家对战仍需独立验证。

### 基线与最终运行时

以下每场运行到 `SSBU_DEBUG_END` 指定的 3400 个战斗帧。每个后端先列原版，再列最终二进制的首次完整运行与相同参数复测，每场 59 次可配对按键。年龄、落后及按键均为中位数 / p90。年龄按 60 Hz 换算，落后量直接取逻辑帧号差。

| 后端与运行 | 有效画面 | 年龄（ms） | 年龄（帧） | 落后（逻辑帧） | 按键到画面（ms） | 读键到呈现函数返回（ms） |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Vulkan 原版 vb | 3397 | 15.65 / 15.84 | 0.94 / 0.95 | 2 / 2 | 32.32 / 32.47 | 20.44 / 23.06 |
| Vulkan 改版 vfinal | 3398 | 6.60 / 11.27 | 0.40 / 0.68 | 1 / 1 | 23.14 / 24.95 | 10.63 / 15.52 |
| Vulkan 复测 vrep | 3398 | 6.40 / 10.40 | 0.38 / 0.62 | 1 / 1 | 22.98 / 24.62 | 10.22 / 13.89 |
| D3D11 原版 db | 3399 | 14.78 / 15.67 | 0.89 / 0.94 | 1 / 1 | 31.25 / 32.27 | 14.98 / 15.87 |
| D3D11 改版 dfinal | 3398 | 12.19 / 15.59 | 0.73 / 0.94 | 1 / 1 | 28.70 / 32.24 | 12.36 / 15.77 |
| D3D11 复测 drep | 3398 | 11.95 / 15.64 | 0.72 / 0.94 | 1 / 1 | 28.68 / 32.31 | 12.12 / 15.80 |

| 运行 | GPU p50 / p95（ms） | 首分钟计划延后次数 × 平均 ms | 晚帧 / 其中未画好 | 战斗间隔 >25 ms | 最长间隔（ms） | 游戏丢刷新增量 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| vb | 5.29 / 5.85 | 163 × 5.1 | 1 / 0 | 0 | 24.14 | 0 |
| vfinal | 2.27 / 3.37 | 2389 × 7.1 | 11 / 9 | 1 | 43.79 | 1 |
| vrep | 2.90 / 3.97 | 2641 × 7.7 | 9 / 5 | 0 | 22.86 | 0 |
| db | 16.21 / 17.36 | 990 × 2.8 | 5 / 3 | 4 | 35.93 | 2 |
| dfinal | 15.41 / 16.94 | 2029 × 3.3 | 6 / 5 | 2 | 33.34 | 1 |
| drep | 13.86 / 15.16 | 1914 × 3.5 | 7 / 6 | 1 | 25.33 | 0 |

- Vulkan 首测按键中位数下降约 9.18 ms。校准的提交到 GPU 完成从 6.52 / 8.53 ms 变为 2.85 / 3.98 ms，刷新到 GPU 完成从 6.74 / 8.62 ms 变为 2.93 / 4.07 ms。两组均为 p50 / p95。日志确认 2 套帧资源，交换链仍有 3 张图像，选择 IMMEDIATE。此前未补采的另一场试验中 GPU p95 达 7.05 ms，高于原版。单个 120 帧窗口不能代表整场 GPU 尾部。
- vfinal 的第 278 到 279 个战斗 S 间隔为 43.79 ms。前一次呈现用时 4.45 ms，计划延后 9.00 ms，余量 1.66 ms。R 到逻辑帧 1834 首次 I 已用 18.99 ms，到下一次 Q 又用 7.23 ms。保护计数从 9 增到 10，余量恢复到 4 ms。记录能确定中断发生在两次呈现之间，无法单凭追踪区分 CPU 抢占、游戏线程等待和资源加载。此场未达到零丢刷新。
- D3D11 首测按键中位数下降约 2.56 ms，p90 变化很小。日志确认设备上限 1 设置成功、等待对象关闭、sync 0 并允许撕裂。两次长间隔分别为 28.36 和 33.34 ms。D3D11 与 Vulkan GPU 时间戳起止点不同，只做同后端前后比较。
- 另取战斗第一到最后一次 Q 之间的新 R，vfinal 与 dfinal 各有 3399 个。计划延后生效 3153 / 2860 次，计入零值的平均延后为 8.00 / 3.25 ms，余量中位数为 1.98 / 2.67 ms，保护计数分别增加 4 / 5。旧版 R 缺少这些字段。

两次运行都缩短了按键中位数，D3D11 的 p90 仍在基线附近。Vulkan 复测没有长间隔，D3D11 复测在与首测相同的早期位置仍有一个 25.33 ms 间隔。两次复测的丢刷新增量均为 0。首测的丢刷新及保护次数增加仍需纳入实机评估。

本机隔离目录 `build/checks/latency-r1` 中，各表行的运行名对应子目录，内有 `trace.txt`、`log.txt`、`fight.txt`。汇总见 `summary.csv`、`latency_trace_report.txt` 和 `measurements.txt`。这些构建产物未加入版本控制。仓库本机 `config/display.ini` 写入了 3，Lite-2.0.4 便携包的同名配置写入了 1，故盲测应显式设置 `SSBU_LATENCY`。表格比较的是缺键时的默认值。

### 分项试验

| 试验 | 观察与决定 |
| --- | --- |
| 原版 Vulkan 仅设 latency=2 | 1500 战斗帧，年龄 15.6 ms、按键 32.2 ms，长间隔 0。缩减帧资源本身未消除 VI 计时偏差。保留双槽底线，不尝试单槽串行。 |
| 原版 D3D11 仅设 latency=1 | 1500 战斗帧，年龄 14.9 ms、按键 31.5 ms，长间隔 2。第 300 至 1500 帧丢刷新增量 0。驱动上限本身没有明显改善。 |
| D3D11 等待对象试验 | 调优版短测 1500 战斗帧，等待对象创建成功，年龄 13.1 ms、按键 29.4 ms，长间隔 2，丢刷新增量 1。等待对象默认关。 |
| Vulkan 固定参数回退 | 820 战斗帧，日志确认三套资源、MAILBOX、4 ms 固定余量和仅定时轮询，年龄 15.67 ms、按键 32.32 ms，长间隔 0。 |
| 调整校准余量 | 首次 Vulkan 试验中 S 调用持续 19.04 ms 后产生 25.43 ms 间隔。提高校准尾部抖动预留，并在延后后呈现跨周期时退避。 |

### 输入线程的对照

在 Windows 上用临时测试程序包含 `tools/dev/padtest.c`，保留真实轮询、映射和发布线程。用模拟 XInput 的左摇杆值携带采样序号，以 QPC 记录每次取样，调用 `pad_get` 时反查读到的那一条。取补采前两后端战斗追踪中有计划延后的 R 到首次 I 的间隔，限定 0…3 ms 内，用固定随机种子 123 抽取 600 个间隔（中位数 1.010 ms）。两档重放同一组间隔，模拟 VI 放行，检查首次读键所见的样本。

| 模式 | 样本年龄中位数 / p90（ms） | 读到放行后新样本 |
| --- | --- | --- |
| 仅 1 ms 定时器 | 0.947 / 1.399 | 453 / 600 |
| 放行唤醒并缩短一次间隔 | 0.500 / 0.917 | 600 / 600 |

仅在放行时立即唤醒的早期试验中，中位数从 0.918 到 0.922 ms，未见收益，因此加入一次 0.35 ms 的补采。以上测的是软件快照年龄，计时器到期不保证线程立即运行。没有真实 GC/Pro 的总线传输和设备扫描，也不能将这里的降幅直接加到脚本的按键收益上。

### 编译与确定性

普通及分离模式均用 `tools/dev/runtime_compile_check.py` 的隔离树编译。真实 DLL 通过 `--game-library`，interface 1，480 个运行时函数，0 个 hook 槽，98 个 NRO。原包与测试副本 SHA-256 均为 `E8D8063410A1E48900648CBA941C894DA06541FCCC73CFC27F5AAE7033791057`。未重编真实游戏模块。测试树内的小型占位 DLL 自有一个测试 hook，与真实 DLL 无关。

按 [ADR 0001](adr/0001-visual-features-never-change-the-fight.md) 对比存档中的同一条回放。去掉场景覆盖、固定种子与确定性模式，常速 D3D11，保留哈希记录。此存档的回放入口脚本为 `@movie @draws:430-520/15 30:A @draws:700-1200/40 80:RIGHT 45:A 150:RIGHT 45:A 150:A 180:A 80:A 100:A 100000`。用 `tools/dev/fight_hash_diff.py` 逐帧、逐角色比较到胜利动作之前。脚本对局的首个按键在两个原版运行中就会落到相邻帧，导致第 575 帧出现状态差异，故脚本只用于时延统计。

原版和最终运行时截至第 7711 帧共 15422 条角色记录全部相同。第 7712 帧进入赛后，首个角色的 x 跳到 1100，首次差异在该帧第二个角色的胜利动作 `mot`，符合 ADR 0001 对战判定边界。

自动化结果为 93 项通过，另有 13 个子测试通过，无跳过。覆盖 `test_latency_trace`、`test_latency_policy`、`test_vk_tearfree`、`test_hid_gc_layout`、`test_hid_plugin`、`test_frame_hooks`、`test_launcher_defaults`、`test_gpu_hotpaths`、`test_gpu_wait_budget`、`test_native_arena`、`test_yuzu_client`、`test_renderer_option`、`test_settings`（含 padtest）与 `test_test_runs`。启动器默认表未定义 latency，未改动启动器。

没有改动 NARENA01、YW_LDN、回滚带、游戏状态、帧钩子或消息格式。自动化传输测试和离线哈希不覆盖两台真机的调度与网络。双机需互换房主，分别检查 Native Arena、普通 LDN 及带回滚的对局，核查双方哈希、重连和观战切换。显示端需在 60/120/144/165/240 Hz、VRR、跨显卡笔记本、无 MAILBOX 驱动上测试撕裂及帧间距。输入端需实测 GC 适配器频率、Pro 有线和蓝牙、热拔插、轻压盾和连续点按。

## 5. 第二轮 · 按实际窗口写入交接

**Windows 默认仍为 1。** 显式设置 `SSBU_FRAME_INDEX=0` 开启实验路径，`SSBU_FRAME_INDEX_SYNC=0` 单独撤销交接、重现旧索引 0。稳定回退用 `SSBU_FRAME_INDEX=1`，游戏原始偏移用 2。非 Windows 保持原呈现路径。启动日志打印索引和交接模式。所有试验只重建运行时，沿用 `710386b0c0` 的包装。

### 从提交定位到画面

在旧路径给提交和颜色目标加临时探针。以 D3D11 的一段实测为例，原点取旧 S 的起点，单位为 ms。

| 相对时间 | 观察 |
| ---: | --- |
| 0.000 | S 取槽 2，游戏逻辑帧 1600，地址 `607a650000` 的上次写入仍是 1597。 |
| 2.943 | R 放行。 |
| 2.983 | 提交 3219，携带逻辑帧号 1600。 |
| 3.882 | 首次读键 I 1600。 |
| 5.379 | Q 1601，槽 1。 |
| 11.347 | 提交 3219 才记录对槽 2 的写入。 |

在旧 S 处等待槽 2 的这次写入，会挡住产生该写入所需的放行。单靠 Q 后首个提交的 done 标记只能判断队列进度。在这组稳定战斗中，索引 0 的窗口写入通常在原槽 Q 时的提交号 **加 3**，实际代码不依赖这个固定差值。历史 108 ms 仍不能归结为单次纹理锁等待。

### 运行时顺序和资源所有权

1. [gpu_present.c](../runtime/gpu_present.c) 用同一函数从 GraphicBuffer 解析 nvmap 和偏移。[ipc_vi.c](../runtime/ipc_vi.c) 每次 Q 将槽、guest 地址、单调递增的排队代次和提交下界交给 [gpu.c](../runtime/gpu.c)。内联提交模式以当前开始的批次为下界。
2. Vulkan 与 D3D11 在后端确实记录 draw、clear、blit 之后给目标 Surface 加批次号。提交结束并完成 `gfx_stream_end` 后才发布命中窗口地址的写入、唤醒等待者。跳过的隐藏绘制不产生发布。批次发布表示命令记录完整，GPU 上的依赖仍由同一队列的有序提交和资源屏障保证。
3. VI 保留原有 `vi_ready_skip`，选择最老槽并标为 ACQUIRED，只归还上一槽。它唤醒输入线程，沿用帧尾退出检查的 2 ms 上限，每拍只发一次 vsync。索引 0 将原先的放行前延后改成放行后尽早呈现，R 中计划延后为 0。原有 `SSBU_VI_DEQUEUE_WAIT_MS` 在此路径默认 1，设 0 还原忙重试。索引 1/2 仍使用第一轮时序。
4. 放行后只等指定代次的实际写入，等待不持 VI 队列锁或渲染锁。60 fps 下目标预算 16 ms，CPU 提交队列仍忙才扩至合计 24 ms，120/240 fps 按刷新倍率缩短。条件变量按 1 ms 等待，调度可使实际唤醒略晚。超时、代次被撤销、地址或 Surface 批次不符时保持原显示内容，不拿三帧前的纹理充数。超时并不等于无掉帧，故另计 S 间隔和保留画面次数。
5. 渲染锁内再次核验地址、代次与 Surface 批次。利用后端现有的独立合成目标，D3D11 先读入 `final_tex` 再输出，Vulkan 在同一图形队列内用屏障衔接绘制和合成，经过 `win_image` 或原有直接 blit 到交换链。下一轮取槽前该读操作已排入同一命令流，后续写入受同队列顺序约束。未新增 CPU 回读、整设备等闲、额外窗口纹理池或游戏持有槽。已有交换链重建与截图的等待留在其原有路径，未用于代次交接。此机制防止版本错配，高刷允许撕裂的显示策略依然单独受第一轮开关控制。
6. `vi_rb_load`、重新注册缓冲和断开清空待交接记录并唤醒等待者，代次计数不回退。旧存档中的历史 mark 无法重新授权呈现。保留 `rb_fast` 隐藏追帧、末帧 keep 与原槽位重放，必须由新的 Q 和有效写入重建交接。D3D11 尺寸改变时，当前验证通过的源在复制后再退役。Vulkan 与原先一样在本次提交后退役变化的目标。

### 读数和复现

复用第 4 节场景，增加 `SSBU_FRAME_INDEX=0`。新追踪行格式为 `V ms slot guest_hex serial queue_mark write_mark producer_tick presented`。成功的 V 应有递增代次、写入号大于队列下界，槽及生产帧应和对应 S 一致。V 的 0 表示没有提交新画面，不产生成功 S。战斗按 3400 次成功显示结束，期间实际 Q 数可略多。丢刷新仍用战斗逻辑帧 300 到 3600 的差。复测只切换运行目录，避免改变配置和存档。GPU 分位取首分钟最近 120 次查询。D3D11 查询覆盖的空闲时间随呈现顺序变化，数值下降不能全部解释为绘制加速。

**计时边界。** 同一提交帧号的 J 可能先于 I，且 C 是下一次角色状态变化。保留第一轮工具及其 S 起点定义，避免人为移动帧标签。此处的年龄是时间差指标，不能证明该次取样已经改变这张图的像素。按键到画面也不含显示扫描。把按键到 C 的耗时与 C 之后的呈现部分分开，有助于判断本轮能省多少时间。

### 三方实测

原版与第一轮沿用第 4 节保存的追踪，第二轮另在 `build/checks/latency-r2` 创建隔离目录。相同电脑、驱动、240 Hz 显示环境、离屏 640×360、60 fps、预热缓存、同一存档及脚本。每个后端各两场正式测试，依次串行执行 v1、d1、v2、d2。这里的编号是运行名。年龄和按键为中位数 / p90，落后为逻辑帧差中位数。各场 59 次可配对按键，d1 为 58 次。

| 后端与运行 | 画面年龄 ms | 落后 | 按键到画面 ms | GPU p50 / p95 ms | >25 ms | 最长 ms | 丢刷新 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Vulkan 原版 vb | 15.65 / 15.84 | 2 | 32.32 / 32.47 | 5.29 / 5.85 | 0 | 24.14 | 0 |
| Vulkan 第一轮 vfinal | 6.60 / 11.27 | 1 | 23.14 / 24.95 | 2.27 / 3.37 | 1 | 43.79 | 1 |
| Vulkan 第一轮 vrep | 6.40 / 10.40 | 1 | 22.98 / 24.62 | 2.90 / 3.97 | 0 | 22.86 | 0 |
| Vulkan 第二轮 v1 | 3.32 / 3.95 | 1 | 19.87 / 20.49 | 2.47 / 3.74 | 2 | 46.42 | 0 |
| Vulkan 第二轮 v2 | 3.25 / 3.86 | 1 | 19.80 / 20.51 | 5.27 / 5.98 | 8 | 58.45 | 0 |
| D3D11 原版 db | 14.78 / 15.67 | 1 | 31.25 / 32.27 | 16.21 / 17.36 | 4 | 35.93 | 2 |
| D3D11 第一轮 dfinal | 12.19 / 15.59 | 1 | 28.70 / 32.24 | 15.41 / 16.94 | 2 | 33.34 | 1 |
| D3D11 第一轮 drep | 11.95 / 15.64 | 1 | 28.68 / 32.31 | 13.86 / 15.16 | 1 | 25.33 | 0 |
| D3D11 第二轮 d1 | 7.31 / 8.55 | 1 | 23.90 / 25.20 | 8.99 / 10.64 | 9 | 48.06 | 0 |
| D3D11 第二轮 d2 | 7.23 / 8.72 | 1 | 23.86 / 25.54 | 9.12 / 11.65 | 4 | 31.95 | 0 |

四场逐张检查共 13600 个战斗 S，13595 个落后 1，5 个为 0，无落后 3 帧、重复或倒退的生产帧号。以第一至最后一次战斗 Q 为界，成功 V 全部命中三个窗口地址之一，写入号均为该槽下界加 3。同一地址的写入号和排队代次严格递增，成功 V 的槽与帧号和 S 一一匹配。v1、v2、d1、d2 分别有 1、1、2、0 个未呈现的战斗 V，保留上次显示，与相邻画面生产帧号跳过次数相符。战斗逻辑帧范围过滤后用于年龄统计的样本分别为 3399、3399、3399、3398。

按键到 C 中位数依次为 17.08、17.13、16.97、17.02 ms，235 次按键中有 234 次到下一逻辑帧才发生变化。把第一轮的 23.0 / 28.7 ms 各减去 16.7 ms，将要求画面在这组脚本的典型状态变化之前出现。当前交接降低的是剩余呈现延迟，未改写逻辑步进、输入带或 `latency_trace.py` 的目标帧定义。四场读键到呈现函数**返回**的中位数为 6.80、7.31、7.49、7.40 ms，包含呈现调用本身。

**保留实验开关的原因。** 较第一轮按键中位数分别再降约 3.2 和 4.8 ms，未省下一整帧。游戏计数窗口内的丢刷新增量均为 0，画面间隔却有恶化。例如 v2 最长间隔 58.45 ms，前一次呈现调用占 36.53 ms。d2 在战斗前段出现 31.95 ms 间隔，两张连续生产帧从刷新到呈现起点分别花了 8.27 和 23.55 ms。原型只等 12 ms 曾连续超时，改为 16 ms 的中间版本 v0 / d0 也有 4 / 7 次长间隔。最终的条件延长解决了一部分超时，无法吸收所有提交与驱动抖动。没有将不利样本剔除。

### 菜单、加载与回退

用上表同一批日志，从第 300 个 Q 的时刻起，统计到第一个战斗 Q 之前。包含选人和加载，场景时长随机器调度变化。每格为各次运行的中位年龄（ms）、落后帧数中位数、超过 25 ms 的间隔次数。两次运行按表中顺序排列。

| 后端 | 原版 | 第一轮 | 第二轮 |
| --- | --- | --- | --- |
| Vulkan | 15.53 / 2 / 9 | 11.84 / 1 / 5，10.97 / 1 / 8 | 2.04 / 1 / 16，1.76 / 1 / 14 |
| D3D11 | 14.39 / 1 / 8 | 14.71 / 1 / 6，15.36 / 1 / 6 | 5.16 / 1 / 12，5.22 / 1 / 14 |

第二轮四场在该区间分别保留上次画面 12、11、8、10 次，最长间隔 168.6、170.4、137.7、149.9 ms。原版、第一轮这段最长均约 133.3 ms。第二轮成功呈现的帧没有落后 3 帧或更多。加载抖动仍在，不能把降低画面年龄等同于消除卡顿。

- 双后端用 `SSBU_FAST_PRESENT=0`、`SSBU_VK_TEARFREE=1` 跑带截图的独立场景。初测各完成 770 帧，D3D11 战斗 Q 区间有 36 次保留，Vulkan 为 0。复测 `screen2d`、`screen2v` 都有 1 次保留。两次改变离屏客户区后，窗口截图实测先为 884×541，后为 1024×611。能看到暂停菜单、恢复后倒计时继续、再暂停以及放弃对局确认框。另两场 `screen3d`、`screen3v` 确认退出对局后均有 `fight off` 及赛后画面。`screen4d`、`screen4v` 继续操作，截图确认双端从结算返回选关菜单。Vulkan 采集进程停在第 51 张写入中，检查时只用了前 50 张完整图片。截图脚本达到张数上限或收齐退场画面会主动结束测试进程，截图有 GPU 读回开销，均不作计时样本。
- 逃生开关独立验证。D3D11 省略索引、显式 2、显式 0 且 `SSBU_FRAME_INDEX_SYNC=0` 分别跑完 770、420、420 帧，启动打印索引 1、2、0，均关闭交接，落后量中位数为 1、2、3。关闭交接重现整圈错位，正常回退首选索引 1。Vulkan 索引 0 加 `SSBU_GPU_THREAD=0` 跑完 500 帧，落后量中位数 1，读键到 S 中位数为 −1.02 ms。内联模式的提交帧号可先于同号读键，不能将负值当成输入延迟。
- D3D11 额外用 `SSBU_PRESENT_HASH` 比较有输入和无输入的首拳。首组索引 0 画面在按键前就有很大差异（噪声 214），无法校准。重测 `pix2` 在 P+3 首次出现可辨变化，P+4 亮度网格最大差 51。索引 1 的 `pixold` 在 P+3 差 12，恰等于噪声 10 加 2 的阈值，P+4 差 51。另一组 `pixold2` 缺 P+3 配对，P+4 差 51。仅凭工具输出的 3 与 4 无法认定省掉整帧。保留第一轮计时工具默认值，实际出招像素与手柄到屏幕延迟需另测。

### 回滚、回放和二进制验证

- 离线回滚用 `SSBU_RB=1 SSBU_RB_NET=off SSBU_RB_RING=400,45,3,6 SSBU_RB_RING_HIDE=1 SSBU_RB_RING_ROTATE=1`。第二轮 D3D11、Vulkan 在首次读档附近退出，末个落盘 S 的战斗帧分别为 443、442。第一轮原始 exe 的 D3D11、Vulkan 也退出，末帧分别为 444、445。D3D11、Vulkan 原版基线同样失败，末帧均为 444。退出码均为 `0xC0000409`。关闭等待和 keep-hold、取消确定性选项也没有解决。故本机实际连续读档与追帧**未通过**。
- 对本次测试子进程记录到异常参数 13，即 Windows SDK 的 `FAST_FAIL_INVALID_SET_OF_CONTEXT`。另一次 D3D11 `SSBU_RB_VERIFY=415,5,2` 输出到 `threads to their scratch stacks` 后退出，未到 [hle_rb_state.c](../runtime/hle_rb_state.c) 中的 `display buffer queue`。未修改栈恢复实现、系统安全设置或回滚协议。该问题会阻止验证真实的跨线程读档时序。
- [test_frame_index_sync.py](../tests/test_frame_index_sync.py) 在 Windows 直接编译生产 C 的代次跟踪器、`vi_rb_load`、取槽及追帧相关分支，测试读档撤销已发布代次、过期 mark、隐藏帧释放、最后一帧 keep、重新占有显示槽、同地址重排和重建后首次有效写入。通过隔离测试仍需验证完整回滚。
- 按第 4 节对比真实存档，D3D11 第二轮 `re` 分别与原版 `re1` 和第一轮 `re3` 比较。到胜利动作前的 7711 帧，两名角色共 15422 条记录 **100% 相同**。回放不执行上述 Windows 线程栈读档。
- `runtime_compile_check.py` 普通和 `--game-dll` 构建均通过。分离构建的测试 DLL 有 1 个模拟 hook 槽。将同一个新 exe 放入隔离目录后，用 Lite-2.0.4 的真实 DLL 副本直接运行，接口版本 1，绑定 480 个运行时函数、0 个 hook 槽、98 个 NRO。原件与副本 SHA-256 均为 `E8D8063410A1E48900648CBA941C894DA06541FCCC73CFC27F5AAE7033791057`，exe 与分离构建一致，SHA-256 为 `0F282142B0920C2BBAF04D5CC5041586113F4CB7257280851D8CAB7D5DE4CEB8`。

### 自动化检查

最终复跑 215 项通过，1249 个子测试通过，5 项跳过，见 `tests-r2.log`。4 项依赖外部大厅服务，1 项仅在 Linux 或 macOS 上运行 sanitizer。包含索引交接与回滚、输入、双后端呈现、Native Arena、Yuzu、TrainingModpack 预设等相关测试。早期复跑曾遇到临时目录重命名被拒和独立 clang 未找到标准头文件。最终使用第二轮目录下的 tmp，并给编译器显式提供仓库内 MSVC 和 Windows SDK 的头文件、库路径，未修改预设安装逻辑。

[切房测试](../tests/test_yuzu_client.py) 原先将旧房间数据放进测试线程队列就立刻切换，模拟房间调用 ENet 发送时旧连接可能已经断开。现在由测试线程发送完成并刷新 ENet 后才通知用例切换，仍检查旧数据不会送入新房间。相同用例连续 8 次通过（`live-repeat.log`）。没有修改客户端、协议或房间服务。

### 本机产物与盲测

隔离目录 `build/checks/latency-r2` 不入库。三方汇总见 `three-way.csv`。计时见 `comparison.txt`、`summary.csv`、`versions.txt`、`gaps.txt`、`menus.txt`，其中 v0、d0 是中间版本。画面读回见 `calibration.txt`。回滚见 `ringd`、`ringv`、`ringprev`、`ringprevv`、`verifyd` 及 `diag.log`。构建、绑定和回放分别见 `normal.log`、`split.log`、`abi.log`、`hash.txt`、`re/compare.txt`、`re/compare-r1.txt`。

盲测可从仓库根目录执行 `python build/checks/latency-r2/blind.py vulkan` 或将末项改成 `direct3d11`。使用 `game/build/ssbu.exe`，A、B 各复制同一份玩家存档，禁用回滚，固定 60 fps 和 clock，随机安排同一 exe 的索引 0、1，各退出一次后揭晓。只测离线，避免带入上述读档失败。现有实测在 240 Hz 桌面离屏运行，未改变系统刷新率。物理 60 Hz、高刷可见窗口、VRR、实际撕裂与手柄到像素延迟尚待盲测。双机联机、真机适配器和实际加载 TrainingModpack 仍需另验。

## 6. Windows 线上延迟 Gate

基于 `50a19912`。目标是让单机的呈现策略和 VI 余量回到第一轮之前的设置，同时保留输入优化与索引 1。下表假设无单项覆盖、启用 low_latency、可用 GPU 时间戳、正常速度、60 fps 游戏时钟。Vulkan 一列写的是在途帧资源数，与交换链图像数量分开计算。

| 启动条件和当前状态 | VI 余量 | D3D11 队列上限 / 高刷快速呈现 | Vulkan 在途帧 / 高刷快速呈现 |
|---|---|---|---|
| auto，离线启动 | 固定 4 ms | 3 / 关 | 3 / 关 |
| auto，联机启动，未入房或已离开 | 固定 4 ms | 3 / 关 | 2 / 自动 |
| auto，联机启动，实际房间或对局 | 自适应 | 1 / 自动 | 2 / 自动 |
| 1，任意场景 | 自适应 | 1 / 自动 | 2 / 自动 |
| 0，任意场景 | 固定 4 ms | 3 / 关 | 3 / 关 |

- **始终独立。** Windows 输入线程继续默认开启 `SSBU_INPUT_ALIGN=1`，保留 VI 唤醒、0.35 ms 补采、USB/HID/BLE 即时唤醒和单快照读取。`SSBU_FRAME_INDEX` 缺省 1，显式 0 才走第二轮 Immediate，原有 `SSBU_FRAME_INDEX_SYNC=0` 逃生开关和索引 2 保留。Gate 不改变游戏帧钟、输入延迟帧数设置或回滚状态。
- **实际房间。** [host.c](../runtime/host.c) 在 guest 线程启动前读取一次 `net_configured()`。仅 auto 且已配置才在既有帧尾回调中采样。回滚采用 `rb_net_fight_now()` 或 `rb_online_match_now()>0`。其他路径要求有效的本机虚拟 IP。LDN 通过共享锁内的 `ldn_in_network(me)` 确认已建房或已加入且包含本机节点，房主独自在房内也算。Online 路径读取 [hle_online_delay.c](../runtime/hle_online_delay.c) 的 gathering 状态 2（含 Native Arena），或游戏原生网络对战状态、战斗进行中和模式 14 / 20 三者同时成立。仅连上 Yuzu、Host/Join、LAN 或扫描 LDN 不触发。帧尾沿用既有 hook，未用带 15 秒对端历史的 `net_match_on()` 决定 Gate。
- **热切。** 原子发布当前是否激活。VI 在下一次计算余量时重置初始值和更新计数，原有回滚保护、VRR、变速、低延迟总设置和索引 0 交接规则继续适用。D3D11 在呈现时只对变化的上限调用 `SetMaximumFrameLatency`，沿用设备或 waitable 交换链。仅在支持撕裂且无需同步等待时，快速呈现才增加 `ALLOW_TEARING`。普通日志只在启动和实际状态变化时报告 Gate，同一房间进入对局不重复输出。
- **会话初始化。** Vulkan 联机启动请求 1，沿用至少两帧的限制。高刷自动条件为显示器 Hz ≥ 配置的 `frame_rate` × 2。Vulkan 的 `wanted_mode()` 不读动态位，进退房不触发重建。联机启动后回主菜单仍保留会话策略，可能撕裂。需要关闭时可单设 `SSBU_FAST_PRESENT=0`。窗口尺寸、显示器、同步条件或用户设置改变仍可正常重建。开启 `SSBU_LAT_TRACE` 时，尺寸和模式相同的成功创建也逐次记录，便于核对。
- **原版 Vulkan 路径。** 未强制快速呈现或抗撕裂时，离线默认优先 mailbox。无 mailbox 时按原有非整倍刷新率、窗口模式和屏幕刷新率选择 FIFO 或 immediate。VRR、变速和强制同步继续优先适用其原有规则。

### 优先级与复现

| 项目 | 按优先级从高到低 |
|---|---|
| VI | 合法 `SSBU_LOW_LATENCY_MARGIN` 固定毫秒数 → `SSBU_LOW_LATENCY_ADAPTIVE=0/1` → 热切默认值。关闭时间戳时无法自适应。 |
| 队列 | `SSBU_LATENCY=1/2/3` → `display.ini` 的数字 → Gate。环境变量设 `auto` 可临时忽略文件数字。文件缺键或 `latency = auto` 都跟随 Gate。菜单可保存 auto，Vulkan 改深度需重启。 |
| 快速呈现 | 显式 `SSBU_FAST_PRESENT=0/1/auto` → Gate。显式 auto 在各模式按刷新率判断，缺省时由 Gate 决定是否启用这个判断。 |
| Vulkan | 在常规呈现路径中，显式 `SSBU_VK_TEARFREE=1/2` 优先于快速呈现，优先 mailbox，60 fps 无 mailbox 时用 FIFO。0 允许 immediate，仍遵守同步与设备能力限制。 |
| 总开关 | `SSBU_ONLINE_LATENCY_GATE=auto`（缺省）、`1`（全模式）、`0`（原版呈现和余量默认值）。各项显式配置优先，输入和索引独立。 |

历史自动生成的数字与手写数字无法区分。本机 `config/display.ini` 已写 3，Lite-2.0.4 便携包写 1，两者均未修改。只需将文件中该项改为 auto 或设环境变量 `SSBU_LATENCY=auto` 即可跟随上表，其他项目不受固定队列影响。启动日志的 `configured`、`live`、`Vulkan session` 分别表示联机配置、动态默认值和初始化策略，具体生效值看 VI、DXGI 和 Vulkan 日志。

本机隔离构建在 `build/checks/latency-gate/game/build/ssbu.exe`。从仓库根目录运行 `python build/checks/latency-gate/blind_gate.py vulkan`，固定索引 1 随机对比总开关 0/1。使用同目录的 `blind.py` 则强制总开关 1 和队列 1，对比索引 0/1。两者均可把后端换成 `direct3d11`。脚本使用隔离存档、clock、60 fps、RB=0，结束两局后揭晓。脚本和二进制保留在本机忽略目录。

### Gate 验证

Windows x64 AVX2，RTX 4060 Laptop，桌面报告 240 Hz，离屏窗口、clock、隔离存档。真实 DLL 加载后使用游戏菜单进入本地联机，回环 Host 绑定 `127.0.0.1`，关闭 LAN 公告、UPnP、直连与回滚。每个后端各执行两次建房和解散，按呈现样本数停止进程。下表记录状态切换，未重新测量战斗延迟。

| 隔离目录中的运行名 | 观察结果 |
|---|---|
| `roomD`，3434 个 S | Gate 依次开、关、开、关，固定 4 ms 与自适应对应切换。DXGI 深度 3→1→3→1→3，五次结果均为 0。ALLOW_TEARING 为 0→1→0→1→0。扫描和返回主菜单没有额外激活。 |
| `roomV`，3436 个 S | Gate 与 VI 切换相同。2 帧在途，含同参数重建在内仅创建一次 immediate 交换链。 |
| `offlineD`、`offlineV`、`deferredV` | 离线固定 4 ms，D3D11 上限 3 且快速呈现关闭，Vulkan 为 3 帧、mailbox。Yuzu 延后连接启动为 2 帧、immediate，动态位保持关闭。 |
| `allD`、`disabledV`、`overrideD` | 线下强开得到自适应和 DXGI 1。联机启动强关得到固定 4 ms 和 Vulkan 3 帧、mailbox。强关下显式队列 1 覆盖 ini 的 2，快速呈现和索引 0 交接仍生效。 |

8 组启动均记录 `SSBU_INPUT_ALIGN=1`，除显式指定 0 的一组外，索引均为 1。日志断言见本机 `verify.py` 和 `verify.log`。指定的 launcher defaults、VK tearfree、latency policy、frame index sync、Native Arena、Yuzu client 与 [Gate 测试](../tests/test_online_latency_gate.py) 共 65 项通过，无跳过。其中 Gate 测试编译实际 C 策略，模拟 LDN 双角色、gathering、Quickplay、Arena、回滚、断线、训练与菜单状态，并检查优先级和刷新率阈值。扩展套件 119 项及 13 个子测试通过，缺少外部大厅服务器跳过 4 项。首次扩展运行中 TrainingModpack 测试的临时目录重命名遇到 WinError 5，未改代码重跑通过。见 `required.log` 和 `extra-final.log`。

`runtime_compile_check.py` 普通与 `--game-dll` 均通过。分离构建自带的模拟 DLL 只用于编译检查。另以 Lite-2.0.4 的真实 DLL 副本执行 `--game-library`，接口 1，绑定 480 个运行时函数，0 个 hook 槽，98 个 NRO。原件和副本 SHA-256 均为 `E8D8063410A1E48900648CBA941C894DA06541FCCC73CFC27F5AAE7033791057`。无新增 game hook。见 `normal.log`、`split.log`、`abi.log`、`hash.txt`。

仍需实机确认可见窗口下的 60 Hz、高刷、VRR、撕裂及黑屏观感，以及双机 Yuzu、Native Arena、Quickplay、回滚对局和实际加载 TrainingModpack。第 5 节的回滚读档限制没有在本次解决。
