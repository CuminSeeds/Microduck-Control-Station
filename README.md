# Microduck Control Station (MCS)

在 Windows 上通过三维视图观察 Microduck 的姿态，用键盘控制行走、转向、踢腿和表情，也可以录制和回放遥测。无需真机即可使用本地模拟器。

- [模拟器](microduck_sim/README.md) 使用 MuJoCo、原始背隙模型、BAM M6 电机模型和 v11 ONNX 控制策略。物理步长为 5 ms，控制周期为 20 ms。
- [上位机](microduck_studio/README.md) 使用 FastAPI、React 和 Three.js。真实机器人通过 SSH 转发连接到板端的 robotd，协议版本为 79。当前验证范围为本地模拟器，真机尚未联调。

## Windows 快速启动

安装 64 位 Python 3.12 和 Node.js 22 LTS（含 npm），获取完整仓库后双击 `start_microduck.cmd`，或从项目根目录运行以下命令。首次运行会联网安装缺失的依赖并构建前端。推荐先创建虚拟环境，启动器会自动使用它。

```powershell
py -3.12 -m venv .venv
.\start_microduck.ps1
```

浏览器打开 [本地上位机](http://127.0.0.1:8765/)。选择「本地模拟器」，点击「连接」，再点击「解锁操控」。按住 WASD 移动，Q/E 转向，空格停止，按 1 切换坐站。首次解锁会初始化并使能。操控窗口失焦时清空输入，网关超过 150 ms 未收到运动心跳时发送零速度，关闭操控窗口会停车并锁定。

连接后可在操控页按「语音指令」，说出「站起来」「坐下」「向前走」「向左转」「前滚翻」「啄取」「左踢」「右踢」「鸣叫」等短指令，再按「结束并识别」。匹配支持常见说法（如「向前」「往前走」「前进」）和简短礼貌词，但否定句、复合句和开放式要求会安全拒绝。「啄取」的常见误识别「卓取」「劫取」也会映射到啄取。走路和转向采用 700 毫秒短脉冲，并受安全挡位限速。Windows 上位机使用本机离线中文模型，录音不上传云端。移动和普通动作仍需解锁，语音「停止」锁定时也可用。首次启动会尝试下载并校验约 21 MB 的模型文件，权重不放入 Git。网络不可用时，上位机和模拟器仍会启动，语音模块会提示未就绪。详细限制见[语音说明](microduck_studio/README.md#voice-control)。

运行结束后先断开连接，再双击 `stop_microduck.cmd` 或运行 `.\stop_microduck.ps1`。日志在 `.runtime/logs/`。已成功构建后可使用 `-NoBuild` 加快启动。自定义端口示例如下。

```powershell
.\start_microduck.ps1 -SimulatorPort 19877 -GatewayPort 18765 -NoBrowser
```

## 连接真机

先确认 Windows OpenSSH 可通过密钥登录目标设备，板端 robotd 正在监听 `/run/robotd.sock`。在启动前按实际设备设置 `$env:MCS_ROBOT_HOST` 和 `$env:MCS_ROBOT_USER`，默认值分别为 `microduck.local` 和 `radxa`。本机 9876 端口用于 SSH 隧道。连接后先在只读状态核对遥测。解锁会向真机发送初始化和使能指令。软件停车依赖通信链路。

当前板端语音事件的上位机接收路径已预留，麦克风识别和 robotd 事件发布尚未集成。协议见[板端语音接入契约](assets/voice/board-protocol.md)。

## 验证

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q
# 以下动作测试会重置并驱动本地模拟器，请在独立测试实例上运行
.\.venv\Scripts\python.exe tools\verify_offline_stack.py --port 9877
```

模型、动作、音效与策略权重的来源见 [第三方说明](THIRD_PARTY.md)。三维模型采用 CC BY-NC-SA 4.0，使用与分发需遵守对应条款。

## 踢腿和鸣叫

连接本地模拟器并解锁操控后，按 `3` 左踢、`4` 右踢、`G` 鸣叫，也可以点击对应的快捷动作。移动中踢腿会先站稳，收腿后才恢复当前的移动输入。等收腿结束再踢下一脚，连点不会排队。按空格可取消模拟器里的踢腿。

默认 MuJoCo 模拟器运行 v11 左右脚策略，每次出脚执行 25 个控制周期。仿真端对起脚姿态和落地时的髋关节目标做了补偿，关节运动和足部接触由 MuJoCo 计算。动作完成后，快捷动作旁会短暂显示对应脚的最高离地高度。坐姿时请先站起，点击「休息」后还需先「使能」。

本地模拟器鸣叫时会张嘴再合上，站立或行走时还会轻轻抬头。鸭嘴的目标角度沿用 `microduck/autod/src/brain.rs` 中 0.45 秒的开合曲线，三维模型和录制回放都使用实测关节角度。按住 `M` 可单独张嘴，松开后恢复自动控制。暂停仿真或未使能时，鸣叫只播放声音。

音效 `microduck_studio/frontend/public/assets/sounds/chirp.wav` 由上游仓库的 `microduck/sounds` 的 `voices::chirp` 生成，种子为 42，变体为 3。文件起始留出 160 毫秒静音，配合仿真舵机张嘴。连接真机时，鸣叫按钮只发送 `robot.sound`，模型跟随真机回传的关节角度。

## 表情与姿态

打开右侧「表情」页签即可使用点头、快速点头、摇头、好奇、疑惑、大笑、兴奋、调皮、不服气、不耐烦、生气、难过和沮丧坐下。模拟器按 `microduck/robotd/emotions/` 中的原始关键帧控制头、身体和鸭嘴。配套 WAV 由网关从同一目录提供，只有发起动作的页面播放声音。连接真机时由板端的 `robot.do` 处理表情，实际支持的动作以板端版本为准。

表情播放期间运动指令暂时归零。播放结束后会恢复当前输入。「沮丧坐下」结束后保持坐姿，按 `1` 站起。姿态滑块可以调整颈部、头部、身体侧倾、身体俯仰和鸭嘴。坐着仍可转头。方向键 `↑` 抬头、`↓` 低头，`C` 让头部回中。

按 `2` 啄取时，模拟器使用 v11 的 `alpha_ground_pick.onnx` 完成下探和起身，在下探时张嘴、回升前合嘴。默认场景里没有可抓取的物体。按 `5` 前滚翻时，`roulade.onnx` 驱动模型翻滚一圈，随后由站立策略恢复平衡。只有执行翻滚的 1 秒内允许倒置，恢复阶段照常检测跌倒。坐站转换仍采用受约束的姿态插值。
