<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed, inject, ref, shallowRef} from 'vue'
import {useIntervalFn} from '@vueuse/core'
import DialogHeading from '../../shared/components/DialogHeading.vue'
import {sensorRequest, SvgIcon} from '../../app/workspace.js'

const layout = inject('layout')
const bench = inject('bench',null)
const standalone = inject('config').entry === 'sensors'
const prefix = standalone ? '' : '/sensors'
const dialog = ref()
const status = shallowRef({})
const error = ref('')
const cancelling = ref(null)
const mapping = computed(() => ['running','stopping','ready','error'].includes(status.value.phase))
const label = computed(() => {
  const s = status.value
  const parts = []
  if (mapping.value) {
    const stage = s.mode==='survey'?'原厂点云建图':s.stage==='verify'?'校验同次录包':'生成导航栅格'
    parts.push({running:stage,
      stopping:'结束建图中',ready:'地图待保存',error:'建图中断'}[s.phase])
  }
  if (s.recording) parts.push('电脑录制中')
  if (s.dropped) parts.push('丢弃 '+s.dropped+' 条')
  if (!parts.length && s.error) return s.error
  return parts.join(' · ') || {live:'电脑采集中',connecting:'等待采集',waiting:'等待采集'}[s.capture]
})
const pending = job => ['处理中','等待'].includes(job.phase)
let polling = false
async function refresh() {
  if (polling || document.hidden) return
  polling = true
  try {
    const result = await sensorRequest(standalone ? '/resources/tasks' : '/api/archive', undefined, 2500)
    const jobs = standalone ? result : result.tasks
    if (result.path) layout.storage = result.path
    if (Array.isArray(jobs)) {
      if (jobs.some(job => !pending(job) && layout.tasks.some(old => old.id === job.id && pending(old))))
        layout.tasksVersion++
      layout.tasks = jobs.map(job => job.download ? {...job,download:prefix + job.download} : job)
    }
    error.value = ''
  } catch { error.value = '无法读取后台任务' }
  try { status.value = await sensorRequest(prefix+'/task-status', undefined, 2500) }
  catch { if (label.value) status.value = {error:'任务状态未知'} }
  polling = false
}
async function cancel(id) {
  if (cancelling.value) return
  cancelling.value=id
  try {
    await sensorRequest(prefix+'/resources',{op:'cancel',id})
    await refresh()
  } catch (e) { error.value = e.message }
  finally { cancelling.value=null }
}
layout.showTasks = () => {
  if (bench?.blocked) return
  dialog.value.showModal()
  refresh()
}
useIntervalFn(refresh, 1800, {immediateCallback:true})
</script>

<template>
  <RouterLink v-if="label" class="task-indicator" :class="{warning:status.error || status.dropped}"
    :title="status.error || label" :to="prefix+'/' + (mapping&&status.mode==='survey'&&status.parent ? '?replay=latest#map/'+status.parent : '')">
    <span>{{ bench?.env==='sim'?'真机 · ':'' }}{{ label }}</span>
  </RouterLink>
  <Button variant="ghost" size="icon-sm" v-if="layout.tasks.length" class="ws-tool" :title="bench?.blocked||'后台任务'" aria-label="后台任务" :disabled="!!bench?.blocked"
    :class="{working:layout.tasks.some(pending)}" @click="layout.showTasks"><SvgIcon name="tasks"/></Button>
  <Teleport to="body">
    <dialog ref="dialog" class="ws-modal taskDialog" aria-label="后台任务">
      <DialogHeading title="后台任务" @close="dialog.close()"/>
      <p v-if="error" role="alert">{{ error }}</p>
      <div class="taskList">
        <div v-for="job in layout.tasks" :key="job.id" class="taskRow">
          <div>
            <b>{{ job.title }}</b>
            <span :class="{failed:job.error}">{{ job.error || job.phase }}
              <template v-if="pending(job)&&Number.isFinite(job.progress)"> · {{ Math.round(job.progress) }}%</template>
            </span>
            <progress v-if="pending(job)" :aria-label="job.title" :value="job.progress" max="100"/>
          </div>
          <Button variant="outline" size="sm" v-if="pending(job)" class="ws-action" :disabled="!!cancelling" @click="cancel(job.id)">
            {{ cancelling===job.id?'取消中…':'取消' }}
          </Button>
          <a v-else-if="job.download" class="ws-action" :href="job.download" download><SvgIcon name="download"/>下载</a>
        </div>
        <p v-if="!layout.tasks.length&&!error">暂无后台任务</p>
      </div>
    </dialog>
  </Teleport>
</template>

<style scoped>
.taskDialog .ws-heading{margin-bottom:0}
.taskRow{display:flex;align-items:center;gap:24px;padding:14px 0}
.taskRow+.taskRow{border-top:1px solid var(--edge)}
.taskRow:last-child{padding-bottom:0}
.taskRow>div{display:grid;flex:1;gap:4px;min-width:0;overflow-wrap:anywhere}
.taskRow b{font-size:14px;font-weight:550}
.taskRow span,.taskDialog p{color:var(--muted);font-size:13px}
.taskDialog :is(.failed,[role=alert]){color:var(--danger)}
.taskRow progress{margin-top:4px;width:100%;height:8px}
</style>
