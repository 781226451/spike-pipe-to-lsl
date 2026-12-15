# Spike Pipe to LSL

独立的 spike 计数采集工具。它读取 NeuralinsightCLI 或 motorbci 的 Named Pipe，在 PySide6 的 Qt Quick 界面中显示滚动热图，并可将计数和时间信息通过 LSL 转发。

## 启动

Windows 用户安装 uv 后，可双击 [`run_viewer.vbs`](run_viewer.vbs) 打开界面，无命令行窗口。启动脚本会切换到项目目录，并按 `uv.lock` 准备缺少的依赖。首次准备环境可能需要联网。若启动失败，可运行 [`run_viewer.bat`](run_viewer.bat) 查看详细输出。

也可进入项目目录后运行以下命令。项目使用 Python 3.11，默认包索引为清华 PyPI 镜像。

```powershell
uv sync --locked
uv run --locked spike-pipe-to-lsl
```

在 Windows 上，默认管道是 `\\.\pipe\AIT.NeuralinsightCLI.Spikes`。先启动上游程序，核对管道名和 CLI 统计窗口，再点击 **连接**。自定义 CLI 管道可在界面中明确选择 `NeuralinsightCLI`，CLI 窗口长度需与上游配置一致。Linux 使用 FIFO，默认路径为 `/tmp/pipe_process_decoder`。两端均支持用 `CURSORTASKS_PIPE_NAME` 覆盖默认路径。

点击 **模拟管道** 可在没有设备时测试。模拟发送端创建独立的本地管道，使用和真实上游相同的读管道、拆帧和绘图流程。也可直接启动模拟界面：

```powershell
uv run --locked spike-pipe-to-lsl gui --simulate
```

热图显示最近约 5 秒的计数，纵轴使用 LSL 通道号。未收到样本的位置与零计数使用同一浅灰白色，计数越高颜色越深。将鼠标移到图上可查看通道、相对时间和原始计数。颜色刻度会随数据调整，转发使用原始计数。每次重连或通道映射变化后，热图从新的通道和时间窗口重新开始。

## LSL 转发与诊断

在 **LSL 转发** 区域，**仅同一子网自动发现** 默认勾选，对应 `ResolveScope = link`。本机和同一子网内的接收端可自动发现计数流和元数据流。取消勾选会切换到站点范围。设置保存到启动目录的 [lsl_api.cfg](lsl_api.cfg)，重启查看器后生效。如果 `LSLAPICFG` 指向另一份配置，请在该文件中调整发现范围。若还要阻止其他网段直接查询或订阅，请在发布端防火墙中将 LSL 入站访问限制到实际使用的子网。[liblsl 配置文档](https://labstreaminglayer.readthedocs.io/projects/liblsl/guide/configuration.html)

在 LSL 区域填写 **LSL Name** 和 **Source ID**，再勾选 **启用 LSL 转发**。默认计数流名为 `spike_counts`，元数据流名在其后加 `_metadata`。同名流被占用时会分配不同的流名，实际发布名显示在开关下方。

填写的 **Source ID** 是计数流发布到 LSL 的实际标识，重连后仍使用该值。元数据流的 Source ID 在其后加 `_metadata`。留空时自动生成。若任一标识已被其他流占用，界面会提示冲突。关闭转发后可修改这两项，窗口仍可继续采集和绘图。

| 流类型 | 样本 |
| --- | --- |
| `SpikeCounts` | `double64` 类型，每个样本按通道顺序保存一组计数，保留 uint32 范围。 |
| `SpikeCountMetadata` | `window_index`、`start_timestamp`、`end_timestamp`、`raw_total_count`。CLI 流末尾附加 `device_timestamp_100us`。 |

两个样本共享同一 LSL 时间戳。可通过计数流描述中的 `metadata_source_id` 选择正确的元数据流，再按时间戳配对。发生重连或通道配置变化时会重新创建 Outlet，外部订阅端需要重新发现对应的流。

勾选 **保存 JSONL 诊断记录** 后，记录存入当前目录的 `recordings/namedpipe/`，包括原始 payload、解码后的计数和接收时钟。

## 无界面命令

```powershell
uv run --locked spike-pipe-to-lsl relay --protocol cli --cli-bin-ms 20
uv run --locked spike-pipe-to-lsl relay --help
uv run --locked spike-pipe-to-lsl simulate --protocol cli
```

`relay` 默认开启 JSONL，可用 `--capture-file` 指定路径或传入空字符串关闭。它会打印实际发布的流名，按 Ctrl+C 停止。独立运行 `simulate` 时，把打印出的管道名传给另外一个终端中的 `relay --pipe-name`。

## 项目边界

- `transport.py` 和 `acquisition.py` 负责管道读取和断线重连。采集会话选定一个 `ProtocolStrategy`，由策略提供连接权限、帧长度上限、Protobuf 解码以及转发时的协议专用元数据。
- `protocols.py` 注册了 `NeuralinsightCliStrategy` 和 `MotorBciStrategy`。两种策略输出同一种计数批次，图形界面和无界面命令使用同一份协议列表。
- `lsl_output.py` 在线程内管理两条 Outlet。发布队列有容量上限，积压溢出会报错并停止转发，界面采集仍可继续。
- `history.py` 和 `session.py` 管理显示历史与采集会话。`qml/` 定义 Qt Quick 界面，`ui.py` 将会话状态、热图图像和界面操作连接到 QML。无界面命令也使用同一套采集与发布逻辑。

协议定义随项目保存，可参阅 [CLI Protobuf 定义](src/namedpipe_lsl/schemas/implant_decoder.proto) 和 [motorbci 描述符来源](src/namedpipe_lsl/schemas/motor_schema_v1.md)。

```powershell
uv run --locked python -m pytest
```

如需验证真实 Named Pipe 和本机 LSL 发现，可启用网络回环用例。测试使用自带的模拟发送端，检查独立订阅端收到的计数、时间戳和元数据。

```powershell
$env:NAMEDPIPE_LSL_TEST_NETWORK = '1'
uv run --locked python -m pytest
```
