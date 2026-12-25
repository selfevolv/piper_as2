# 机械设计工具选型

首期任务是把原厂机械接口、转接板和仿真安装位姿关联起来。选择 CadQuery 2.8.0 维护零件与装配。build123d 0.15.0 仅用于本次比较。两套库均可完成首件，选择依据是同类项目可复用的经验、装配方式和后续维护成本。

## 机器人项目中的实际做法

| 一手资料 | 核实到的做法 | 本项目采用的部分 |
| --- | --- | --- |
| [Go2-W + PiPER](https://github.com/grasp-lyrl/unitree_go2w_agent_sdk/tree/main/cad_parts) | 主板、侧支架和相机板分别提供 STEP 与 STL，配套装配预览及 BOM | 按零件交付，保留装配关系。未确认再分发许可，仅引用来源。 |
| [SO-ARM100 底座附件](https://github.com/TheRobotStudio/SO-ARM100/tree/141aea7bcac2744d92998e30268c413202a56f96/Optional/4040_Base_Mount) 与 [OpenARM](https://github.com/OpenArmRobot/OpenARM/tree/88dab104f9f0bb0ca58e254d1cb839b989d95cd5/OpenARM_01_DM/CAD) | 前者单独组织可选底座，后者区分整机 STEP 和零件 STL | 设备模型、适配件和制造文件分开。仅凭 STEP 无法判断原作者使用的建模软件。 |
| [robot-arm-moveit2](https://github.com/Danion1/robot-arm-moveit2/tree/4e108eab2581785ee3206630a137ac0a4699569b/cad) | `base.py` 用 CadQuery 建模并引入包围盒和体积检查，另有 URDF 生成和运动学核对脚本 | 复用几何与仿真相互校验的方法。该案例以仿真为主，不能证明实机承载能力。 |
| [YAPO](https://github.com/TonbiLX/yapo-robot/tree/4ca0d768ecf2f70f8c7c0bfc3413dcd48923cb15/hardware/cad/parcalar) | `robot_lib.py` 用 build123d 定义支架等零件，`assembly.py` 组合打印件与标准件 | 零件定义与装配分开，标准件也纳入间隙检查。 |

这些案例按接口相关性选取，不能据此推断行业占有率。

## 两套库的取舍

| 维度 | [CadQuery 2.8.0](https://github.com/CadQuery/cadquery/releases/tag/v2.8.0) | [build123d 0.15.0](https://github.com/build123d/build123d/releases/tag/v0.15.0) |
| --- | --- | --- |
| 零件 | 工作平面和批量布点适合按孔表加工。长链中需明确局部原点与选面。 | 代数模式可直接表达实体加减与位姿变换，也支持 Builder 模式。 |
| 装配 | [Assembly](https://cadquery.readthedocs.io/en/latest/assy.html) 支持显式位姿和几何约束求解，适合固定接口。 | [Joint](https://build123d.readthedocs.io/en/latest/tutorial_joints.html) 可表达固定、转动等连接，机械机构设计时很有吸引力。 |
| 本机依赖 | cadquery-ocp 7.9.3.1.1 | nanocct 8.0.2.2。上游预告 1.0 会清理已弃用接口。 |
| 维护 | [许可证](https://github.com/CadQuery/cadquery/blob/v2.8.0/LICENSE)为 Apache 2.0，近期有[投影修正](https://github.com/CadQuery/cadquery/pull/2137)等合并。 | [项目配置](https://github.com/build123d/build123d/blob/v0.15.0/pyproject.toml)声明 Apache 2.0，近期有[工程视图修正](https://github.com/build123d/build123d/pull/1645)等合并。 |

首件以固定连接和孔阵列为主，运动关节已有 MuJoCo 模型。CadQuery 能直接按孔表建模，并有从 CAD 到机器人描述再到运动学核对的可查实现。优先复用这条路径，避免同时维护两套几何源文件。若后续需在 CAD 内频繁设计可动机构，可用实际机构重新评估 Joint 的收益。

## AI 辅助设计

[BenchCAD](https://arxiv.org/abs/2605.10865) 提供 CadQuery 参数化任务，[CADGenBench](https://github.com/huggingface/cadgenbench) 按几何结果评价生成和修改任务。两者不能证明同一模型使用哪套库更准确。[build123d-mcp](https://github.com/pzfreo/build123d-mcp/blob/76ff47e1a9d7c72fb8bec49263625870284a2730/pyproject.toml) 提供测量和预览工具，但核查版本要求 build123d >=0.10、<0.14，与本次 0.15.0 不兼容。此限制只针对该版本插件。

AI 直接编辑 Python，运行本地模型并检查导出的实体。优先从独立的原厂图纸或测量记录取得预期孔心、安装面和紧固方向。检查程序若与建模代码共用同一条错误推导，仍可能给出通过结果。审查时同时检查尺寸变化和装配位置，保留未确认项。加工前还需复核公差、载荷与紧固方式。

## Windows 本机对照

Python 3.12.16 下使用两个独立环境。以 [Go2-W 主板 STEP](https://github.com/grasp-lyrl/unitree_go2w_agent_sdk/blob/main/cad_parts/parts/steps/mount_plate.STEP) 为导入样本，Git blob 为 `80b72e242083c1fdd42e04096a8e3f2c5b42d4d0`。

- 两套库都读到有效实体，体积约 102790.611 mm³。四个 Ø7 孔的 X 为 ±35 mm，Y 为 −37.5 和 32.5 mm。以板中心为基准，孔组中心沿 Y 偏移 −2.5 mm。两套检查均拒绝了居中假设。
- 独立构造 100 × 125 × 10 mm 简化板，仅保留四个 Ø7 通孔，配一个 80 × 80 × 4 mm 占位块。将孔组与占位块一起从 Y = −2.5 mm 移至 +4 mm。各库分别导出两个 STEP，两库分别读取全部四个文件，八次均通过实体有效性、数量、板体积、孔心和占位块中心检查。
- 两种布局的简化板体积均为 123460.620 mm³，故仅检查体积无法识别错位。占位块和第二组偏移仅用于比较，无实物设计含义。

此次只验证几何读写与改参。未验证 FreeCAD 工程图关联更新、STEP 约束保留、AI 首次生成成功率或实机性能。
