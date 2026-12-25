<script setup>
import Button from '../ui/Button.vue'

import {inject} from 'vue'
import {SvgIcon} from '../../app/workspace'
const bench = inject('bench')
</script>

<template>
  <div class="ws-switch envSwitch" aria-label="运行环境" role="group">
    <Button variant="ghost" size="sm" v-for="(label,key) in {real:'真机',sim:'仿真'}" :key="key" :data-env="key" type="button"
      :aria-pressed="bench.env===key" :disabled="bench.env!==key && !!bench.blocked"
      :title="bench.env===key?'当前环境':bench.blocked || '切换到'+label+(bench.page==='patrol'?'自主导航':'')" @click="bench.switchTo(key)">
      <SvgIcon :name="key==='real'?'dog':'lab'" :size="16"/>{{ label }}
    </Button>
  </div>
  <div v-if="bench.simulator" id="simSceneChoice"></div>
</template>
