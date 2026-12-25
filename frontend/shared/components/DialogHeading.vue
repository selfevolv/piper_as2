<script setup>
import Button from '../ui/Button.vue'

import {X} from '@lucide/vue'

defineProps({title:{type:String,required:true},closeLabel:{type:String,default:'关闭'},busy:Boolean})
defineEmits(['close'])
</script>

<template>
  <div class="ws-heading">
    <h2>{{ title }}</h2>
    <slot/>
    <Button variant="ghost" size="icon-sm" type="button" class="ws-tool" :title="closeLabel" :aria-label="closeLabel" :disabled="busy"
            @click="$emit('close')"><X/></Button>
  </div>
</template>
