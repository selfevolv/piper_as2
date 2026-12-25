<script setup>
import Button from '../../shared/ui/Button.vue'
import {inject} from 'vue'
import BodyPose from './BodyPose.vue'
import MotionPad from '../input/MotionPad.vue'
import ControlKey from '../input/ControlKey.vue'
defineProps({body:Boolean})
const {control, modeLocked, resetOnExit, changeMode, speedLocked, pickPose} = inject('controls')
const {poses} = inject('config')
</script>

<template>
<div v-if="!body" class="drive-speed" id="drive-speed">
  <div class="mode-picker" title="切换移动与姿态（V）" aria-keyshortcuts="V" role="group" aria-label="WASD 控制模式">
    <strong>WASD</strong>
    <div class="speed-options ws-switch">
      <Button size="sm" variant="ghost" type="button" id="mode-walk" :disabled="modeLocked" :aria-pressed="!control.poseMode" @click="changeMode(false)">{{ resetOnExit ? '复位后切回移动' : '移动' }}</Button>
      <Button size="sm" variant="ghost" type="button" id="mode-pose" :disabled="modeLocked" :aria-pressed="control.poseMode" @click="changeMode(true)">姿态</Button>
    </div>
  </div>
  <div id="pose-picker" role="group" aria-label="姿态灵敏度" :hidden="!control.poseMode">
    <strong>灵敏度</strong>
    <div class="speed-options ws-switch">
      <Button size="sm" variant="ghost" v-for="(name, id) in {fine:'精细', normal:'标准', brisk:'灵敏'}" :key="id"
        type="button" :id="'pose-' + id" :disabled="speedLocked" :aria-pressed="control.pose === id"
        @click="pickPose(id)">{{ name }}</Button>
    </div>
    <span id="pose-limit" v-text="'每轴 ±' + (poses[control.pose].limit * 1.8 / Math.PI).toFixed(1) + '°'" aria-live="polite"></span>
  </div>
  <div id="pose-mapping" :hidden="!control.poseMode">
    <span><kbd>W</kbd> 抬头</span><span><kbd>S</kbd> 低头</span>
    <span><kbd>A</kbd> 左摆</span><span><kbd>D</kbd> 右摆</span>
  </div>
</div>
<div id="action-groups" data-layout="grouped">
  <MotionPad v-if="!body" docked/>
  <div v-if="!body" class="action-group stance-group" :hidden="!control.grouped" role="group" aria-labelledby="stance-title">
    <h3 id="stance-title">快捷动作</h3>
    <div class="action-grid paired">
      <ControlKey v-for="code in ('Digit1 Digit2 KeyN KeyM Digit3 Digit4').split(' ').filter(Boolean)" :key="code" :code="code" stance/>
    </div>
  </div>
  <div v-if="body" class="action-group body-actions">
    <div class="action-grid paired">
      <ControlKey v-for="code in ['KeyR','Digit5']" :key="code" :code="code" body-icon/>
    </div>
    <template v-if="!control.poseMode">
      <div v-for="[title,left,right] in [['机身高度','KeyZ','KeyC'],['俯仰','KeyJ','KeyL'],['左右摆动','KeyU','KeyO']]" :key="title" class="body-pair" role="group" :aria-label="title">
        <h3>{{title}}</h3>
        <div class="action-grid paired">
          <ControlKey v-for="code in [left,right]" :key="code" :code="code">
            <BodyPose :code="code"/>
          </ControlKey>
        </div>
      </div>
    </template>
  </div>
</div>
</template>
