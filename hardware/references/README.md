# AS2 与标准版 PiPER 原厂资料

首件布局优先查阅 [AS2 导轨原图](as2/rail-original.png) 和 [PiPER 用户手册第 35 页](piper/manual-zh.pdf#page=35)。下表均使用毫米。两个设备使用各自的局部坐标系，尚未确定彼此的安装位姿。

## AS2 背部导轨

[宇树中文使用手册 V1.4](https://marketing.unitree.com/article/zh/As2/User_Manual.html) 以逐页图片发布。[本地 PDF](as2/manual-zh-v1.4.pdf) 按网页原顺序合并 31 页，保留原页码及水印。手册印刷页 4、5、8 对应 PDF 第 5、6、9 页。

| 原厂依据 | 读图结果 |
| --- | --- |
| [部件图](as2/manual-zh-v1.4.pdf#page=5) | 机身背部为两根纵向导轨。站立外廓标注长 720、宽 378、高 457。 |
| [俯视图及截面原件](https://doc-cdn.unitree.com/static/2026/11/12/7937242508ec4349bfc2230c056b428b_2481x3509.png) | 两轨中心距 152，单轨长 140，每轨三个标注点。自一端起尺寸链为 10 + 60 + 60 + 10。 |
| [截面图](as2/rail-original.png) | 单轨宽 20，开口宽 6，槽内宽 10，顶部唇厚 2，槽深 7。斜底两侧高度 18 和 12。截面未给出完整圆角、公差和配套滑块规格。 |
| [EDU 扩展口](as2/manual-zh-v1.4.pdf#page=9) | 使用背部接口需拆盖。布板时给 BAT、SBUS 与 RJ45 留出插拔、弯线和拆盖空间。 |

### 局部坐标与使用边界

定义 `rail_mid` 原点在两轨纵向中点的连线中点，+X 朝狗头，+Y 朝机器狗左侧。俯视原图中狗头向左。按图推算两轨中心线 Y = ±76，每轨三个标注点 X = +60、0、−60。轨端 X = ±70。两轨外缘跨度 172、内缘净距 132，均按图示对称截面推算。

**这些是导轨上的已有固定点。** 图纸未说明是否允许拆卸或直接用于外载，也未给螺纹和可旋入深度。槽口宽 6 不能用来推定螺纹规格。优先向宇树核对原厂配套滑块或夹具、装入方式、锁紧要求、顶面共面度、允许载荷及力矩。若考虑共用固定点，须另核实用途、螺纹、有效深度和紧固要求。原图没有给出导轨相对 URDF `base_link` 的完整位姿。

## PiPER 标准版底座

[松灵文档中心](https://www.agilex.ai/pages/agilex-robotics-document-center) 发布的 [V2.0.0 中文手册原件](https://www.agilex.ai/raw/product-documents/1784301279535-192488761.pdf) 版本记录为 2026-05-08。[本地手册](piper/manual-zh.pdf) 第 7、9 页给出规格与安装说明，第 32–34 页为机械臂尺寸，第 35 页上半页为底座，下半页起为末端接口。另存[系列折页](piper/series.pdf)，[来源](https://www.agilex.ai/raw/files/page-manage_690abe7b5e78cfa260412c92_1772707176694-162637989.pdf)。本页不适用于 X、L、H 版。

- **图纸标注**　底板宽 80、长 95，四孔间距 70 × 70。按第 35 页图面从左下角向右、向上量，孔列为 5 和 75，孔行为 10 和 80。上边距 15 由总长推算。孔组相对矩形中心向图面下方偏 2.5。
- **网格复核**　在标准版 `base_link.STL` 的 Z = 2 处截取底板，四个约 Ø5.4 的轮廓中心为 X = −40、+30 与 Y = ±35 的组合。URDF 中第一关节轴线经过 X = Y = 0，孔组中心为 (−5, 0)。两者相差 5，不能以关节轴心直接对称布孔。此坐标与上面的图面坐标使用不同原点和轴向。
- **待核实**　[第 9 页](piper/manual-zh.pdf#page=9) 称四孔为 M5 螺纹通孔，[第 35 页](piper/manual-zh.pdf#page=35) 标 Ø5.4 贯穿。网格与图示直径相符，无法判定实际螺纹。加工前按实机版本确认通孔或攻丝、紧固方向、螺母或背板螺纹及螺钉长度。

[坐标表](interface-points.csv) 仅供布局。导轨点来自尺寸链，机械臂点来自网格截面。两个坐标系之间没有默认变换。单看横向尺寸，PiPER 底板无法跨接两轨，需桥接结构。

## 三维模型与授权

模型与本仓库仿真环境锁定的版本一致。原文件逐项核对上游 Git blob，保留原相对路径和许可证。两套网格均按米解释，导入毫米制 CAD 时缩放 1000 倍。STL 不自带单位。未取得厂商实体 STEP 或原生装配源文件。

| 设备 | 本地入口 | 官方版本 |
| --- | --- | --- |
| As2 足式 | [URDF](as2/robots/as2_description/urdf/as2.urdf) · [MuJoCo XML](as2/robots/as2_description/as2.xml) · [机身](as2/robots/as2_description/meshes/base_link.STL) · 17 个 STL | [unitree_ros 42af079](https://github.com/unitreerobotics/unitree_ros/tree/42af0795621533717003885bdcbe1c88266a1ce4/robots/as2_description) · [BSD-3-Clause](as2/LICENSE) |
| PiPER 标准版 | [URDF](piper/src/piper_description/urdf/piper_description.urdf) · [底座](piper/src/piper_description/meshes/base_link.STL) · 10 个 STL | [piper_ros ac41fcb](https://github.com/agilexrobotics/piper_ros/tree/ac41fcbcdda598f01b51cf6175ed9a24d0dacadc/src/piper_description) · [MIT](piper/LICENSE) |

PiPER 的 `package://piper_description/` 映射至 [piper/src/piper_description/](piper/src/piper_description/)，这里只归档模型所需文件。原厂手册、图片和折页仅作内部参考，公开分发前另核授权，不能直接套用代码仓库许可。[原件校验清单](SHA256SUMS) 包括模型、许可证与归档资料。
