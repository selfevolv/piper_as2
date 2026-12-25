# AS2 × D2 底座估模

## PiPER 试装

在 `hardware/` 下运行 `uv run --locked python cad/d2_piper.py`，打开 `build/as2_d2_piper.html`。点击“网口”查看机身和 Orin 的网口。点击“安装面”并隐藏机械臂可查看底板孔位。取消“保留 Orin 与 35 mm 垫块”可看空背贴轨布局。同名 GLB 和 URDF 仅导出垫高方案。`build/d2_piper_plate.step` 是适配底板，`build/d2_piper.step` 是新增件，均不含原厂机身与臂网格。

沿用下述估模外形、导轨孔和镂空。为避开机背扩展口，将底板水平旋转 180°，V 形缺口朝前。PiPER 仍朝前，70 × 70 mm 孔组中心在轨心后 42 mm，无 D2 法兰。孔径沿用估值。此方案中 Orin 底面中心为 `rail_mid` 下 (−41, 0, 10) mm，较初版后移 64 mm。两侧垫高 35 mm 后板底与 Orin 间距约 5 mm。低位收纳方案另有后座板，不共用此位姿。

[AS2 手册印刷页 8](../../references/as2/manual-zh-v1.4.pdf#page=9)要求取下背部盖板。按俯视图中 140 mm 导轨比例估算，扩展口中心在轨心前约 100 mm，③ RJ45 在机身左侧，插头从上方插入。图中网线接用户电脑。模型仅示意接口位置和高度。未验证卡扣操作、实际弯曲半径、供电插头共存、紧固、承载或运动干涉。

## 原始 D2 参考件

在 `hardware/` 执行 `uv run --locked python cad/d2_adapter.py`。打开 `build/as2_d2_estimate.html` 旋转查看，浅灰为底板，蓝灰为 D2 侧法兰参考体。同名 STEP 保留两个实体，`build/as2_d2_plate_estimate.step` 仅含底板。该模型独立于 PiPER 装配，仅供布局研究。

依据 [Futurology 套件图](https://futurology.tech/cdn/shop/files/D2-plus-As2extensionpackage.jpg?v=1792163769) 和 [QUADRUPED 单臂小底板图](https://www.quadruped.de/media/image/product/2163/lg/unitree-adapter-base-kit.jpg)，两图视角相同。假设近侧三孔对应[导轨标注点](../../references/README.md)，按平行投影估算。在 1500 像素方图中，近侧孔心约为 (570,977)、(669,1040)、(768,1103)，对侧末孔约为 (996,929)。以像素向右、向下为正，沿轨 60 mm 对应 (99,63)，跨轨 152 mm 对应 (228,−174)。法兰相邻孔心差约 (148,94) 和 (132,−102)，折算约 90 × 90 mm。原点取双轨顶面中心，+X 朝图中夹爪，装车朝向未核实。

背面按对称补形，遮挡区保留实心。法兰中心偏移、板厚、孔径、沉孔、圆角及层间结构均为估计。图中无法确认固定方式、Orin 净空和载荷，不能用作加工图或直接安装依据。
