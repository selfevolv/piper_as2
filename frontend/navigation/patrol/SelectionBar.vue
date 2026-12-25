<script setup>
import Button from '../../shared/ui/Button.vue'
defineProps({count:Number,total:Number,label:String,disabled:Boolean,dirty:Boolean})
defineEmits(['all','done'])
</script>

<template>
  <div class="selectionBar">
    <label><input type="checkbox" :aria-label="'全选'+label" :checked="count===total&&total>0"
      :indeterminate="count>0&&count<total" :disabled="disabled" @change="$emit('all',$event.target.checked)"/>全选</label>
    <span>{{count}} / {{total}}</span>
    <Button variant="ghost" size="sm" :disabled="disabled" @click="$emit('done')">{{dirty?'放弃修改':'完成'}}</Button>
  </div>
</template>

<style scoped>
.selectionBar,label{display:flex;align-items:center;gap:9px;font-size:14px}
input{accent-color:var(--accent);width:16px;height:16px;margin:0 2px 0 9px}
span{margin-right:auto;color:var(--muted);font-variant-numeric:tabular-nums}
</style>
