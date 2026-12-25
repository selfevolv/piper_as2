# AS2 移动作业机器人

当前以 **AS2 EDU、无顶轨 Orin、标准版 PiPER 和机头双目** 的低位收纳方案为整理对象。它用于静态空间检查，尚无可加工图纸、额定载荷或整机防护验证。控制软件和运动仿真见[工作台主目录](../README.md)。

## 设计资料

| 目录 | 内容 |
| --- | --- |
| [01 概念草图](design/01-concepts/) | 整机造型、展开与收纳姿态草图 |
| [02 整机三视图](design/02-views/README.md) | 俯视、侧视、正视及剖面，已整理装配基准 |
| [03 内部布局](design/03-layout/README.md) | 高低位方案、设备空间、重心、供电与防护 |
| [04 结构爆炸图](design/04-exploded/README.md) | 子系统拆分、部件来源与装配关系 |
| [05 零件设计](design/05-parts/d2-adapter.md) | D2 底座估模依据与 PiPER 试装 |

## 模型入口

在 `hardware/` 下使用 `uv run --locked python` 加表中的脚本和参数。生成文件位于 `build/`，不纳入版本管理。

| 用途 | 脚本 | 离线预览 | STEP 范围 |
| --- | --- | --- | --- |
| [开放三舱](design/03-layout/README.md#开放三舱装配) | [cad/open_bay.py](cad/open_bay.py) | `as2_open_bay.html` | `open_bay.step`，新增结构及设备 |
| 低位整机 | [cad/transport.py](cad/transport.py) | `as2_transport.html` | `transport.step`，新增件及计算单元，不含原厂整机网格 |
| 无顶轨计算单元 | [cad/orin.py](cad/orin.py) | `orin.html` | `orin.step`，[外形与面板估模](design/03-layout/README.md#无顶轨计算单元) |
| 空背桥接板对照 | [cad/assembly.py](cad/assembly.py) | `as2_piper.html` | 仅桥接板占位 |
| 高位背架双目对照 | [cad/expansion.py](cad/expansion.py) | `as2_piper_expansion.html` | `expansion.step`，含高侧舱占位 |
| 高位机头双目对照 | `cad/expansion.py --head-stereo` | `as2_piper_expansion_head.html` | `expansion_head.step`，含高侧舱占位 |
| D2 底座估模 | [cad/d2_adapter.py](cad/d2_adapter.py) | `as2_d2_estimate.html` | `as2_d2_plate_estimate.step`，仅底板 |
| PiPER 试装 | [cad/d2_piper.py](cad/d2_piper.py) | `as2_d2_piper.html` | `d2_piper.step`，新增件 |

整机同名 GLB 采用米制、Y 向上。URDF 保留原厂关节，以 AS2 的 `base_link` 为根，PiPER 名称加 `piper_` 前缀。读取时保留同目录 STL 和相邻的 `../references/`。URDF 不保存展示关节角。占位件只有显示几何，未定义惯量和碰撞体。

## 技术路线

采用 **Python 3.12、CadQuery 2.8.0 和 uv**。自制零件和装配位置以 Python 源文件为准。使用 FreeCAD 审查 STEP 和制作工程图，使用现有 MuJoCo 环境检查运动干涉。详细比较见[工具选型与实测依据](docs/cad-selection.md)。

在本目录执行以下命令，按锁文件建立独立环境并检查 CAD 内核。

```powershell
$env:UV_CACHE_DIR = Join-Path $PWD "../../.cache/uv-cad"
uv sync --locked
uv run --locked python -c "import cadquery as cq; print(cq.__version__, cq.Workplane().box(1,1,1).val().isValid())"
```

## 从接口到交付

| 位置 | 内容与约定 |
| --- | --- |
| `references/` | 记录设备型号、图纸版次、实测基准和来源。保留第三方许可信息。 |
| `cad/` | 定义接口、零件和装配体。长度用毫米，角度用度。相同接口由零件与装配共享。 |
| `drawings/` | 保存工程图源文件。几何修改回到建模代码完成，重新导入后复核尺寸标注。 |
| `build/` | 存放可重建的 STEP、预览和仿真网格。正式加工交付使用同一修订版的 STEP、PDF 工程图与物料清单。 |

向仿真传递位姿时写明父子坐标系、原点与轴向，按目标格式转换单位。仿真网格用于空间检查，安装孔和螺纹尺寸需追溯到设备图纸或实测记录。
