<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import InfoHint from '../../components/InfoHint.vue';
import AntButton from '../../components/AntButton.vue';

const views = [
  { path: '/overview', label: '监测总览' },
  { path: '/', label: '动作控制' },
  { path: '/pointcloud', label: '点云与状态' },
  { path: '/camera', label: '前置相机' },
];
const selected = ref(views[0]);
const frame = ref<HTMLIFrameElement>();
const retry = ref(0);
const origin = 'http://127.0.0.1:8765';
const source = computed(() => origin + selected.value.path);
const status = ref('正在连接');
let timer: number;

function connect() {
  window.clearTimeout(timer);
  status.value = '正在连接';
  timer = window.setTimeout(() => {
    status.value = '未收到响应，请检查本机 8765 服务和浏览器本地网络权限';
  }, 6000);
}
function ready(event: MessageEvent) {
  if (event.origin !== origin || event.source !== frame.value?.contentWindow ||
      event.data?.type !== 'as2-ready') return;
  window.clearTimeout(timer);
  status.value = event.data.preview ? '离线演示 · 模拟数据' : '设备模式';
}
onMounted(() => {
  window.addEventListener('message', ready);
  connect();
});
watch([source, retry], connect);
onUnmounted(() => {
  window.clearTimeout(timer);
  window.removeEventListener('message', ready);
});
</script>

<template>
  <section class="card as2-panel" id="arm-test-panel-as2" role="tabpanel" aria-labelledby="arm-test-tab-as2">
    <div class="as2-row">
      <h2>AS2 机械狗 <InfoHint hint="hardware.as2_pose" /></h2>
      <span role="status">{{ status }}</span>
      <AntButton @click="retry++">重新连接</AntButton>
    </div>
    <div class="as2-row" role="group" aria-label="机械狗测试项目">
      <button v-for="view in views" :key="view.path" type="button"
        :aria-pressed="selected.path === view.path" @click="selected = view">{{ view.label }}</button>
    </div>
    <iframe ref="frame" :key="source + retry" :src="source" :title="selected.label"
      referrerpolicy="origin" allow="fullscreen" />
  </section>
</template>

<style scoped>
.as2-row { display:flex; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:16px; }
.as2-row h2 { margin:0 auto 0 0; }
.as2-row span { color:#52657c; font-size:14px; }
.as2-row button[aria-pressed] { border:1px solid #dce5ef; border-radius:6px; padding:7px 14px; cursor:pointer; background:white; color:#243a55; }
.as2-row button[aria-pressed=true] { background:#1677ff; color:white; border-color:#1677ff; }
iframe { display:block; width:100%; height:max(680px,75vh); border:0; }
@media(max-width:900px) { iframe { height:850px; } }
</style>
