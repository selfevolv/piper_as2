<script setup>
import { Primitive } from 'reka-ui'
import { cn } from './cn'

const props=defineProps({class:String,as:{default:'span'}})
</script>

<template>
  <Primitive :as="as" data-slot="badge" :class="cn(
    'inline-flex w-fit shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-medium [&>svg]:size-3',
    props.class
  )"><slot/></Primitive>
</template>
