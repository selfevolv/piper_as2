# AS2 × PiPER 仿真与复现

在 Windows 仓库根目录执行。依赖已有工作台环境，首次准备方式见 [Windows 安装](../../README.md) 和 [模型说明](piper-model.md)。仿真不创建 DDS 设备客户端或 CAN 会话。

```powershell
python scripts/setup/setup_as2.py sim
$env:PYTHONPATH="web"
.venvs/sim/Scripts/python.exe scripts/setup/setup-as2-sim.py --fetch
.venvs/sim/Scripts/python.exe -m simulation.piper_model
Remove-Item Env:PYTHONPATH
.\scripts\launch\start-as2.ps1
```

打开 [物理实验](http://127.0.0.1:8765/simulation?mode=mujoco)，选择「全身协同」。工作台默认运行四足版。固定视角下可对照地面轨迹观察位移，四个足端标签显示 MuJoCo 接触状态。点击「跟随机身」切换视角。完成后机器人站立，重置再开始可重演。跨工位实验使用下文的 WSL 入口。

- 拖动橙球改变世界坐标 XY，按住 Shift 调整高度。固定底盘将底盘指令锁为零。姿态按 ZYX 输入 RPY 角度，未勾选时仅控制位置。可试 (0.49, 0.07, 0.50) 和 (0.48, −0.68, 0.52) 米。桌板会阻挡底盘，目标不可达时可重新指定目标。
- 从重置初态选择「自动搬放」，确认物块中心和绿色落点后开始。若已暂停，点击「运行」。此模式读取仿真真值，支持顶抓。状态依次显示接近、下降、夹紧、抬升、搬运、放置、释放和撤回。结束控制会取消任务并保持当前开口。停止关闭实例。暂停冻结仿真时钟，重置清空任务与急停锁。
- 「底盘接管」按住移动，松手停。此功能只适用于本地物理实验，注意桌面与伸臂扫掠空间。手动指令 150 ms 过期。手动控制未经过 Nav2 规划。线框来自 MuJoCo 几何，臂展球为上界，无法表示所有姿态的可达性。速度贡献是各自雅可比与实测关节速度乘积的模长，方向可能不同。

## 离线检查

```powershell
python scripts/verification/verify-offline.py
.venvs/sim/Scripts/python.exe -X utf8 -m unittest discover -s tests/simulation -p test_whole_body.py -v
.venvs/sim/Scripts/python.exe -X utf8 -m unittest discover -s tests/simulation -p test_manipulation.py -v
```
