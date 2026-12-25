<script setup>
import {ref} from 'vue'
import Button from '../../shared/ui/Button.vue'
const props=defineProps({initial:Number})
const angle=ref(props.initial??0)
defineEmits(['apply','cancel'])
</script>

<template>
  <form class="patrolNaming" @submit.prevent="$emit('apply',angle)">
    <strong>统一朝向（°）</strong>
    <input type="number" required autofocus min="-180" max="180" step="any" v-model.number="angle" aria-label="朝向角度"/>
    <div>
      <Button class="navPrimary" size="sm" type="submit">应用</Button>
      <Button size="sm" type="button" variant="outline" @click="$emit('apply',null)">自由朝向</Button>
      <Button size="sm" type="button" variant="ghost" @click="$emit('cancel')">取消</Button>
    </div>
  </form>
</template>

<style scoped>
input{background:var(--field);color:var(--ink);padding:8px 10px;border-radius:7px;border:1px solid var(--edge);font-size:16px}
</style>
