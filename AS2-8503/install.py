from pathlib import Path
import sys

source = Path(__file__).resolve().parent
root = Path(sys.argv[1]).resolve() / 'frontend/src'
changes = {}


def replace(file, old, new, count=1):
    path = root / file
    text = changes.get(path, path.read_text(encoding='utf8'))
    if text.count(old) != count:
        raise SystemExit(f'版本不匹配或已经安装，请核对 {file}，未写入文件')
    changes[path] = text.replace(old, new)


target = root / 'features/hardware/As2DevicePanel.vue'
if target.exists():
    raise SystemExit('As2DevicePanel.vue 已存在，请核对现有版本')
changes[target] = (source / target.name).read_text(encoding='utf8')
replace('features/workspace/types.ts', "BeforeTab = 'arm-status'", "BeforeTab = 'as2' | 'arm-status'")
replace('features/workspace/useRoutes.ts', "before: { 'arm-status':", "before: { as2: '/before/as2', 'arm-status':")
replace('App.vue', "['arm-status', 'arm-test', 'camera']", "['arm-status', 'arm-test', 'camera', 'as2']", 2)
view = 'views/BeforeView.vue'
replace(view, "import ArmStatusPanel", "import As2DevicePanel from '../features/hardware/As2DevicePanel.vue';\nimport ArmStatusPanel")
replace(view, "{ id: 'camera', label: '相机测试' }", "{ id: 'camera', label: '相机测试' }, { id: 'as2', label: '机械狗测试' }")
replace(view, "computed(() => beforeTab.value === 'arm-status'", "computed(() => beforeTab.value === 'as2' ? 'as2' : beforeTab.value === 'arm-status'")
replace(view, "tab: 'status' | 'python' | 'camera') {", "tab: 'status' | 'python' | 'camera' | 'as2') {\n    if (tab === 'as2') { selectBefore.value('as2'); return; }")
replace(view, "beforeTab === 'camera'"+chr(34)+" :tabs=", "beforeTab === 'camera' || beforeTab === 'as2'"+chr(34)+" :tabs=")
replace(view, '<PythonArmTestView v-if=', '''<As2DevicePanel v-if="beforeTab === 'as2'" />
  <PythonArmTestView v-if=''')
replace('features/help/hints.ts', 'export const hintDefinitions = {', '''export const hintDefinitions = {
  'hardware.as2_pose': { group: '机械狗测试', label: 'AS2 姿态与位置', text: '动作状态来自控制服务。横滚、俯仰、偏航来自机身 IMU。位置为机载估计值，地图坐标尚待标定。时间戳全零时无法用该字段同步雷达。动作快捷键仅在动作面板内获得焦点时生效。' },''')
for path, content in changes.items():
    path.write_text(content, encoding='utf8')
    print(path.relative_to(root))
