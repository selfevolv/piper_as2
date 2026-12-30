<script setup>
import {inject} from 'vue'
import {Activity} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
const bench=inject('bench')
</script>
<template>
 <Button class="diagnostic-trigger" variant="outline" size="sm" aria-haspopup="dialog"
   :aria-expanded="!!bench.diagnosticTab" @click="bench.diagnosticTab=bench.diagnosticTab?'':'overview'"><Activity/>机载诊断</Button>
</template>
<style scoped>
.platform-head .diagnostic-trigger{background:var(--view-tool);color:var(--view-ink);border-color:var(--view-edge)}
.platform-head .diagnostic-trigger:hover{background:var(--view-hover)}
.platform-head .diagnostic-trigger[aria-expanded=true]{background:var(--view-selected);color:var(--view-blue);border-color:var(--view-blue)}
</style>
