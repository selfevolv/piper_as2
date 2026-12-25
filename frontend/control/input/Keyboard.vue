<script setup>
import {inject} from 'vue'
import ControlKey from './ControlKey.vue'
const {keyRows, control, slot} = inject('controls')
</script>

<template>
<div class="keyboard-scroll" :hidden="control.grouped" tabindex="0" role="region" aria-label="QWERTY 键盘布局与实时按键状态">
  <div class="keyboard">
    <div class="keyboard-main" id="keyboard-main">
      <div v-for="row in keyRows" :key="row[0]" class="keyboard-row" :class="{'space-row':row[0] === 'Space'}">
        <div v-for="code in row" :key="code" class="keyboard-slot" :data-code="code"
          :data-alias="!slot(code) ? code.slice(3) : null">
          <ControlKey :code="slot(code)"/>
        </div>
      </div>
    </div>
  </div>
</div>
</template>

<style scoped>
.keyboard-scroll .keyboard{border:0;border-radius:12px;background:var(--surface);padding:10px}
.keyboard-scroll .keyboard-row{gap:7px}
.keyboard-scroll .keyboard-slot :deep(.keyboard-key){border-radius:8px;border-width:1px}
.keyboard-scroll .keyboard-slot :deep(button.keyboard-key:not(.pressed)){
  border-color:color-mix(in srgb,var(--key-color,var(--ink)) 15%,var(--edge));
  box-shadow:0 2px 0 var(--edge)
}
.keyboard-scroll .keyboard-slot :deep(span.keyboard-key){background:transparent;border-color:transparent;color:var(--muted)}
.keyboard-scroll .keyboard-slot :deep(.keyboard-key.pressed){transform:translateY(2px);padding-top:5px}
.keyboard-scroll .keyboard-slot :deep(kbd){font:600 14px/1.2 var(--ui-font)}
.keyboard-scroll .keyboard-slot :deep(.keyboard-key svg){width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:2;flex:none}
</style>
