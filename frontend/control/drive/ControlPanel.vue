<script setup>
import Button from '../../shared/ui/Button.vue'
import {Keyboard as KeyboardIcon,Square} from '@lucide/vue'
import {inject} from 'vue'
import ControlTools from './ControlTools.vue'
import ControlStatus from './ControlStatus.vue'
import DriveGroups from './DriveGroups.vue'
import Keyboard from '../input/Keyboard.vue'
defineProps({page:String})
const {control, area, focusout, keyButton, click} = inject('controls')
const stop = keyButton('Space')
</script>

<template>
<section v-show="!page||page==='body'" class="control-card actions-panel" :class="{onboard:!control.live}" :aria-label="control.live?'动作控制':undefined" :aria-labelledby="control.live?undefined:'control-heading'">
  <div v-if="!control.live" class="section-head">
    <h2 id="control-heading"><KeyboardIcon :size="20"/>Python 动作控制</h2>
    <ControlTools/>
  </div>
  <ControlStatus v-if="!control.live"/>
  <div class="device-controls" id="device-controls" ref="area" @focusout="focusout" :data-mode="control.poseMode ? 'pose' : 'walk'" tabindex="0" role="group" aria-label="AS2 键盘控制">
    <DriveGroups v-if="control.live" :body="page==='body'"/>
    <div v-if="!control.live" class="keyboard-toolbar" :hidden="control.grouped">
      <div class="keyboard-legend" aria-label="按键分类">
        <span class="translation">移动与转向</span>
        <span class="rotation">机身调节</span>
        <span class="workflow">姿态与步态</span>
        <span class="gripper">停止与阻尼</span>
      </div>
      <Button variant="outline" size="sm" class="stop-button" type="button" data-command="stop" :disabled="stop.disabled" @click="click(stop, $event)"><Square/>停止移动</Button>
    </div>
    <Keyboard v-if="!control.live"/>
  </div>
</section>
<p class="notice" id="notice" aria-live="polite">{{ control.notice }}</p>
</template>

<style scoped>
.onboard.actions-panel{background:var(--panel);padding:0;overflow:visible}
.onboard .section-head{padding:16px 20px}
.onboard h2,.onboard .keyboard-legend span{display:flex;align-items:center;gap:8px}
.onboard :deep(.device-status){padding:9px 20px;background:var(--surface);margin:0;border-block:1px solid var(--edge)}
.onboard #device-controls{padding:16px 20px;margin:0;border:0}
.onboard .keyboard-legend span{font-weight:500}
.onboard .keyboard-legend span:before{content:'';width:7px;height:7px;background:currentColor;border-radius:50%}
.onboard .stop-button:enabled{color:var(--danger);border-color:color-mix(in srgb,var(--danger) 35%,var(--edge))}
</style>
