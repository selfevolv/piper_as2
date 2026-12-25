# PiPER 模型与离线设备边界

在仓库根目录使用已有仿真环境。首次下载需要访问 GitHub，随后离线校验 SHA-256。若仿真环境尚未安装，请先按 [离线验证](../development/testing.md) 配置。

```powershell
$env:PYTHONPATH="web"
.venvs/sim/Scripts/python.exe scripts/setup/setup-as2-sim.py --fetch
.venvs/sim/Scripts/python.exe -m simulation.piper_model
.venvs/sim/Scripts/python.exe -m unittest discover -s tests/simulation -p test_whole_body.py -v
.venvs/sim/Scripts/python.exe -m unittest discover -s tests/simulation -p test_manipulation.py -v
```

## 模型与坐标

- [Unitree AS2](https://github.com/unitreerobotics/unitree_ros/tree/42af0795621533717003885bdcbe1c88266a1ce4/robots/as2_description) 沿用项目模型与许可证。[AgileX PiPER ROS](https://github.com/agilexrobotics/piper_ros/tree/ac41fcbcdda598f01b51cf6175ed9a24d0dacadc/src/piper_description) 使用 MIT 许可。缓存含原始 LICENSE、piper_description.urdf 与 10 个 STL，版本和摘要见 workstation/simulation/scenes/piper-model.json。两套资产均有 base_link.STL，加载时须区分路径。
- attach 读取 URDF 的质量、惯性张量、关节原点、轴、限位和力度上限。URDF 的 base_link 映射为 piper_base_link。joint1 至 joint6 以弧度计。两指以米表示正向半开度，URDF joint8 需取反。end_effector 在 gripper_base 的 +Z 方向 125.8 mm 处，指尖再伸出 10 mm，夹持沿 Y 轴。两指各使用三块分段碰撞体近似网格。其余机械臂碰撞使用 STL 凸包。
- **待标定** ∙ 在 AS2 base_link 下，机械臂安装原点暂设 (105, 0, 115) mm，雷达和相机代理暂设 (−170, 0, 140) 和 (295, 0, 20) mm，均与机身同向。代理只提供碰撞几何，未加入额外质量。需要实测传感器光轴、支架、负载和 TCP 外参。仿真使用理想重力补偿、位置伺服、指面摩擦系数 1.3，未校准电机响应或指垫材料。
- 回归通过 MuJoCo 原生 URDF 解析器独立核对 10 组随机关节姿态下 8 个连杆的位姿。固定基座接触测试仅固定 AS2，立方体自由运动，双指以位置伺服夹起 50 g 方块、抬升超过 50 mm 并松开。此测试使用已知初态。独立模型测试不发布 TF。运行中 TF 的发布和回查见[跨工位验证](ros2-offline.md)。

## 设备迁移前逐项核验

1. [AS2 SportClient](https://github.com/unitreerobotics/unitree_sdk2_python/blob/814556d15970dd2ecf1c9984e845ca02ab07e206/unitree_sdk2py/as2/sport/sport_client.py) 使用 BSD-3-Clause。核实 Move 的机身速度与偏航符号、StopMove 回执、GetState 和实际里程计。沿用项目速度包络和 SDK 返回值检查。现有遥控间隔 100 ms 仅为项目配置。
2. [PiPER SDK V2](https://github.com/agilexrobotics/piper_sdk/blob/b847e5393a7ce6ff8508d713eca7bdd3a42421b4/piper_sdk/interface/piper_interface_v2.py) 使用 MIT。网关必须核对固件、MOVE J 模式、使能状态、夹爪零点与方向。JointCtrl 单位为 0.001°，GripperCtrl 接收全开度 μm 和力矩 mN·m。GetArmJointMsgs 与 GetArmGripperMsgs 返回独立时间戳。发出调用无法确认物理动作完成。
3. 真实部署前须由已有设备会话统一管理控制权，核对 SDK 限位与实际机械限位的交集，测量各路时间戳时基、同步误差、反馈频率、延迟分位数、速度及制动距离。实现独立看门狗、状态过期停机和携物断联保护，并在隔离测试架复核失效处理。
4. 对齐现有 map、odom、base_footprint、base_link 和传感器 TF，核对静态与动态发布者唯一性。验证多姿态实测 TCP、遮挡与动态占用范围、足端接触及带载稳定性。当前平面底盘模型无法证明四足真机稳定。
