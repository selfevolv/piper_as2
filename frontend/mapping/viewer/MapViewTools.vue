<script setup>
import Button from '../../shared/ui/Button.vue'
defineProps({space:Boolean,follow:Boolean,layers:Boolean,disable3d:Boolean,
  disableFollow:Boolean,wide:Boolean})
defineEmits(['update:space','toggle-follow','toggle-layers'])
</script>

<template>
  <div role="group" class="mapToolbar" aria-label="地图工具">
    <Button variant="ghost" size="sm" id="flat" :aria-pressed="!space" @click="$emit('update:space',false)" title="二维地图" aria-label="二维地图">{{wide?'二维地图':'2D'}}</Button>
    <Button variant="ghost" size="sm" id="space" :aria-pressed="space" @click="$emit('update:space',true)" :disabled="disable3d" title="三维场景" aria-label="三维场景">{{wide?'三维场景':'3D'}}</Button>
    <slot name="lens">
      <Button variant="ghost" size="sm" id="followMap" :aria-pressed="follow" :disabled="disableFollow" title="跟随机器人位置，平移取消跟随" @click="$emit('toggle-follow')">
        <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3"/></svg>跟随
      </Button>
    </slot>
    <slot name="pan"/>
    <Button variant="outline" size="sm" id="layers" :aria-expanded="layers" @click="$emit('toggle-layers')">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m2 7 10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5"/></svg>图层
    </Button>
    <slot/>
  </div>
</template>
