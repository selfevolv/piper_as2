<script setup>
import Button from '../../shared/ui/Button.vue'
import {ref} from 'vue'
import {Cpu, Plug} from '@lucide/vue'
import DeviceLink from '../device/DeviceLink.vue'
const link=ref()
defineExpose({openWireless:()=>link.value.openWireless()})
</script>

<template>
  <div class="offline">
    <div class="processor"><Cpu :size="32" :stroke-width="1.6"/></div>
    <h2 role="status">机载电脑未连接</h2>
    <DeviceLink ref="link" v-slot="{open,busy}">
      <Button type="button" aria-haspopup="dialog" :disabled="busy" @click="open"><Plug/>连接 AS2</Button>
    </DeviceLink>
  </div>
</template>

<style scoped>
.offline{margin:auto;display:grid;justify-items:center;gap:14px;color:var(--muted)}
.offline h2{margin:0;font-size:17px;letter-spacing:-.2px;font-weight:600;color:var(--ink)}
.processor{display:grid;place-items:center;border-radius:18px;width:68px;height:68px;color:var(--accent);background:var(--tint)}
.offline button{margin-top:4px;min-width:136px}
</style>
