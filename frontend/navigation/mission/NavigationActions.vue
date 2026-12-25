<script setup>
import Button from '../../shared/ui/Button.vue'
import {Pause,Play,Square} from '@lucide/vue'
// The environment owns permissions, acknowledgements and command transport.
defineProps({label:String,disabled:Boolean,pausing:Boolean,stopLabel:String,stopDisabled:Boolean,icons:Boolean})
const emit=defineEmits(['submit','stop'])
</script>

<template>
  <div class="navCommands" role="group" aria-label="任务操作">
    <slot name="preview"/>
    <Button size="sm" id="go" :data-pause="pausing" :class="{primary:!disabled}" :disabled="disabled"
            @click="emit('submit')"><template v-if="icons"><Pause v-if="pausing"/><Play v-else/></template>{{label}}</Button>
    <Button size="sm" variant="outline" v-if="stopLabel" id="cancel" :disabled="stopDisabled" @click="emit('stop')"><Square v-if="icons" fill="currentColor"/>{{stopLabel}}</Button>
    <slot/>
  </div>
</template>
