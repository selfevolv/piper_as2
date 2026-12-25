<script setup>
import Button from '../../shared/ui/Button.vue'
import LiveScan from './LiveScan.vue'
import {SvgIcon} from '../../app/workspace.js'
import {inject,ref} from 'vue'
import ViewDeck from '../../shared/components/ViewDeck.vue'
import CameraPane from '../../shared/components/CameraPane.vue'
import {useDevice} from '../../communication/device'

defineProps(['live','message'])
defineEmits(['visibility-change'])
const scan=ref()
const device=useDevice()
const standalone=inject('config').entry==='sensors'
const views=[{id:'camera',label:'前置相机'},{id:'live',label:'实时点云'},{id:'cloud',label:'累计点云'}]
</script>

<template>
  <div v-if="standalone" id="captureStage" class="reconstruction">
    <slot :visible="true"/>
  </div>
  <ViewDeck v-else id="captureStage" storage-key="capture.v2" @visibility-change="$emit('visibility-change',$event)" :views="views" default-layout="main" toolbar="#pageActions">
    <template #camera="{visible}">
      <CameraPane bare :connected="device.connected&&visible"/>
    </template>
    <template #live-tools>
      <Button variant="ghost" size="icon-sm" type="button" title="恢复跟随视角" aria-label="恢复跟随视角" @click="scan?.reset()"><SvgIcon name="reset"/></Button>
    </template>
    <template #live="{visible}">
      <LiveScan ref="scan" :visible="visible" :connected="device.connected" :frame="live" :message="message"/>
    </template>
    <template #cloud-tools><div id="capture-cloud-tools"></div></template>
    <template #cloud="{visible}">
      <div class="reconstruction"><slot :visible="visible" toolbar="#capture-cloud-tools"/></div>
    </template>
  </ViewDeck>
</template>

<style scoped>
.reconstruction{position:relative;width:100%;height:100%;min-height:0;overflow:hidden;container-type:size}
#capture-cloud-tools{display:contents}
</style>
