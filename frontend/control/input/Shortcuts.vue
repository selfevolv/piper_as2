<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed, inject, ref} from 'vue'
const live = inject('live')
const {choices, dialog, file, resultText, errorText, applying, operation, cancel, choose, submit} = inject('controls').shortcuts
const active=ref(0)
const draft = computed(() => operation.draft)
const colors = [['r', '红', 25], ['g', '绿', 118], ['b', '蓝', 255]]
</script>

<template>
<div class="extra" id="more-settings">
  <section class="control-card sdk-panel" id="sdk-panel" aria-label="组合键">
    <div class="ws-switch sdk-tabs" role="group" aria-label="组合键分类">
      <Button size="sm" variant="outline" v-for="(row,i) in choices" :key="row.tab" type="button" :aria-pressed="active===i"
              :title="row.title" @click="active=i">{{row.tab}}</Button>
    </div>
    <div id="sdk-rows">
      <div v-for="(row,i) in choices" :key="row.title" v-show="active===i" class="sdk-row" role="group" :aria-label="row.title">
        <div class="sdk-group">
          <button v-for="op in row.methods" :key="op.method" type="button" class="sdk-key" :disabled="op.disabled"
            :data-kind="op.kind" :data-sdk="op.method" :data-blocked="op.unsupported"
            :aria-keyshortcuts="'Shift+' + op.key" :aria-busy="op.busy" @click="choose(op.method)"
            :title="op.method + '()' + (op.unsupported ? ' · 设备未实现' : op.kind === 'flip' ? ' · WebRTC 支持待确认' : '')">
            <kbd>Shift + {{ op.key }}</kbd><span>{{ op.label }}</span>
          </button>
        </div>
      </div>
    </div>
    <div class="sdk-file" v-show="choices[active].methods.some(op=>op.method==='PlayStream')">
      <label for="sdk-file">本机音频</label>
      <input type="file" id="sdk-file" ref="file" accept="audio/*">
    </div>
    <output id="sdk-result" role="status">{{ resultText }}</output>
  </section>
</div>
<Teleport defer to="#driver">
  <dialog class="ws-modal" id="sdk-dialog" ref="dialog" :data-motion="draft?.moving" aria-labelledby="sdk-title" @cancel="cancel">
    <form v-if="draft" id="sdk-form" autocomplete="off" @submit.prevent="submit">
      <small id="sdk-method">Shift + {{ draft.key }} · {{ draft.method }}</small>
      <h2 id="sdk-title">{{ draft.label }}</h2>
      <p id="sdk-description">{{ draft.description }}</p>
      <div id="sdk-fields">
        <label v-if="draft.kind === 'volume'">音量<input required name="volume" type="number" min="0" max="100" step="1"></label>
        <template v-if="draft.kind === 'speech'">
          <label>朗读内容<input required name="text" maxlength="200"></label>
          <label>语言<select name="speaker" required><option value="0">中文</option><option value="1">英语</option></select></label>
        </template>
        <label v-if="draft.kind === 'wav'">机载 WAV 路径<input required name="path" maxlength="240"></label>
        <template v-if="draft.kind === 'led'">
          <label v-for="[name, title, value] in colors" :key="name">{{ title }} (0–255)
            <input required type="number" :name="name" min="0" max="255" :value="value">
          </label>
        </template>
        <label v-if="['toggle','switch'].includes(draft.kind)">目标状态
          <select required name="enabled"><option value="">请选择</option><option value="1">开启</option><option value="0">关闭</option></select>
        </label>
        <label v-if="draft.kind === 'vui'">语音模式
          <select required name="mode"><option value="">请选择</option><option value="1">唤醒词</option><option value="2">按键说话</option><option value="3">关闭</option></select>
        </label>
        <template v-if="draft.kind === 'wake'">
          <label>中文唤醒词<input name="cn" maxlength="40"></label>
          <label>英文唤醒词<input name="en" maxlength="40"></label>
        </template>
        <label v-if="draft.moving">我已确认现场条件，允许本次动作<input type="checkbox" name="safe" required></label>
      </div>
      <p id="sdk-error" role="alert">{{ errorText }}</p>
      <div class="sdk-actions">
        <button type="button" id="sdk-lock" v-if="live.panel.lease" @click="cancel();live.lock()">停止并锁定</button>
        <Button size="sm" variant="ghost" type="button" id="sdk-cancel" autofocus @click="cancel">取消</Button>
        <Button size="sm" type="submit" id="sdk-apply" :disabled="applying">{{ draft.moving ? '确认' + draft.label : '确认发送' }}</Button>
      </div>
    </form>
  </dialog>
</Teleport>
</template>
