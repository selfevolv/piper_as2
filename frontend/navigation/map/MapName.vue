<script setup>
import {computed} from 'vue'

const props=defineProps({name:{type:String,required:true}})
// Keep the revision suffix visible even when adjacent maps share a long prefix.
const parts=computed(()=>{
  const chars=Array.from(props.name)
  const tail=Math.min(6,Math.floor(chars.length/2))
  return [chars.slice(0,chars.length-tail).join(''),chars.slice(chars.length-tail).join('')]
})
</script>

<template>
  <span class="mapLabel" :title="name"><span>{{parts[0]}}</span><span>{{parts[1]}}</span></span>
</template>

<style scoped>
.mapLabel{display:flex;min-width:0;white-space:pre}
.mapLabel span{overflow:hidden;text-overflow:ellipsis}
.mapLabel span:last-child{flex-shrink:0;max-width:65%}
</style>
