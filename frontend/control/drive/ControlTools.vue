<script setup>
import Button from '../../shared/ui/Button.vue'
import {LayoutGrid,Keyboard,RefreshCw} from '@lucide/vue'
import {inject} from 'vue'
const {control, layoutLocked, walking, refreshState, handleEscape, escape, escapeSdk, keyButton} = inject('controls')
function selectLayout(layout) {
  control.vr = layout==='vr' && !control.vr
  if (layout!=='vr') control.grouped = layout==='group'
}
</script>

<template>
<div class="control-header-actions">
  <div class="layout-switch ws-switch" id="layout-switch" role="group" aria-label="控制布局" v-if="control.live">
  <Button size="sm" variant="ghost" type="button" id="group-view" :aria-pressed="control.grouped && !control.vr" :disabled="layoutLocked" @click="selectLayout('group')">
    <LayoutGrid aria-hidden="true"/>
    分组
  </Button>
  <Button size="sm" variant="ghost" type="button" id="keyboard-view" :aria-pressed="!control.grouped && !control.vr" :disabled="layoutLocked" @click="selectLayout('keyboard')">
    <Keyboard aria-hidden="true"/>
    键盘
  </Button>
  <Button size="sm" variant="ghost" type="button" id="vr-view" aria-label="VR 控制" title="VR 控制 · 连接 Quest 3"
          :aria-pressed="control.vr" :disabled="layoutLocked || control.poseMode" @click="selectLayout('vr')">VR<span>控制</span></Button>
</div>
  <Button size="sm" variant="ghost" type="button" id="refresh" :disabled="!!(control.busy || walking() || control.stopping)" @click="refreshState" aria-label="刷新状态" title="刷新状态">
    <RefreshCw aria-hidden="true"/>
    <span>刷新状态</span>
  </Button>
  <button type="button" id="emergency-stop" @click="handleEscape" :aria-busy="control.stopping"
    :title="escapeSdk" :data-kind="escape.kind" :disabled="keyButton('Escape').disabled"  class="emergency-stop" aria-keyshortcuts="Escape"><span id="escape-label">{{ control.live ? escape.label : '即停' }}</span><kbd>Esc</kbd></button>
</div>
</template>
