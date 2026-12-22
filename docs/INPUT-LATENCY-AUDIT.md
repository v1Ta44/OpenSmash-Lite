# 输入延迟审计与第一轮实测

基点 `ab3ed484`，Windows x64 AVX2。第一轮只改运行时接收输入、安排唤醒及呈现的方式。游戏逻辑仍为 60 Hz，`SSBU_FRAME_INDEX` 仍为 1。现有配置中明确指定的队列深度继续生效。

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

第二轮先在运行时按 guest 地址、槽和提交序号记录写入代次，分段计时 VI 等待、渲染锁、资源复用 fence、acquire 和 Present。验证队首目标是否已拥有所需代次，再试验锁外等指定写入、在生产者提交末尾用独立只读副本或双版本纹理交给合成器。为副本记录完成信号与回收代次，超预算继续显示上一张已完成画面。禁止直接跳过 ready 检查、全设备等闲、提前释放仍被读取的槽或多发 vsync。单独验证回滚 load 后代次失效、连续重跑、菜单切换、实机帧率及 [ADR 0001](adr/0001-visual-features-never-change-the-fight.md) 的回放与联机门槛。本轮未实现这些实验。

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
