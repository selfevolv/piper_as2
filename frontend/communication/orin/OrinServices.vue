<script setup>
import Button from '../../shared/ui/Button.vue'
import Switch from '../../shared/ui/Switch.vue'
import {computed,nextTick,ref,watch} from 'vue'
import {SvgIcon} from '../../app/workspace'
import {hasDifferences,serviceState} from './orin'

const props=defineProps({modules:Array,current:String,busy:Boolean,unavailable:Boolean})
const emit=defineEmits(['select'])
const icons={nav:'trail',slam:'map',cbf:'cam',install:'layers',ssh:'wifi',storage:'data',bridge:'loop',inspect:'pulse',rtab:'scan'}
const filter=ref('all'), differences=ref(false)
const table=ref(null)
const rows=computed(()=>props.modules.filter(m=>{
  if(differences.value&&!hasDifferences(m))return false
  if(filter.value==='active')return m.unit&&m.state==='active'
  if(filter.value==='other')return m.unit&&m.state!=='active'
  if(filter.value==='script')return !m.unit
  return true
}))
watch([filter,differences],()=>{
  if(!rows.value.some(m=>m.id===props.current))emit('select','')
})
watch(()=>props.current,async id=>{
  if(!id)return
  await nextTick()
  table.value?.querySelector('.selected')?.scrollIntoView({block:'nearest',inline:'nearest'})
})
</script>

<template>
  <div class="tools">
    <h2>服务 <small>{{rows.length}}</small></h2>
    <select v-model="filter" aria-label="筛选服务">
      <option value="all">全部服务</option>
      <option value="active">运行中</option>
      <option value="other">未运行及其他</option>
      <option value="script">按需执行</option>
    </select>
    <label><Switch v-model="differences"/>仅看差异</label>
  </div>
  <div ref="table" class="versions" :aria-busy="busy">
    <table aria-label="服务与版本">
      <colgroup><col style="width:28%"><col style="width:20%"><col><col style="width:46px"></colgroup>
      <thead><tr><th>服务名称</th><th>状态</th><th>版本提示</th><th aria-label="详情"></th></tr></thead>
      <tbody>
        <tr v-for="m in rows" :key="m.id" :class="{selected:m.id===current}" @click="emit('select',m.id)">
          <th scope="row">
            <Button variant="ghost" size="sm" class="name" :aria-expanded="m.id===current" :title="m.unit||m.label" @click.stop="emit('select',m.id)">
              <SvgIcon :name="icons[m.id]||'chip'"/>{{m.label}}
              <SvgIcon v-if="m.error" name="warning" class="warning" :size="14"/>
            </Button>
          </th>
          <td><span class="service-state" :class="m.unit&&m.state">{{serviceState(m)}}</span></td>
          <td class="notes">
            <div v-if="m.versioned">
              <span v-if="m.active_match===false" class="warning">运行版本与机载不同</span>
              <span v-else-if="m.unit&&m.state==='active'&&m.active_match==null">运行版本待确认</span>
              <Button variant="ghost" size="sm" v-if="m.match===false" class="action" :disabled="unavailable" :aria-label="m.label+'差异'"
                @click.stop="emit('select',m.id,'diff')">本地有差异</Button>
              <span v-else-if="m.match==null">{{m.installed?'本地版本待核对':'机载版本待确认'}}</span>
            </div>
          </td>
          <td class="next"><SvgIcon name="next" :size="15"/></td>
        </tr>
      </tbody>
    </table>
    <p v-if="!rows.length" role="status">{{busy?'正在读取服务…':modules.length?'没有符合筛选条件的服务':'暂无服务数据'}}</p>
  </div>
</template>

<style scoped>
.tools,.tools label,.name,.action{display:flex;align-items:center;gap:8px}
.tools{flex-wrap:wrap;gap:10px 16px;margin:22px 0 10px}
.tools select{margin-left:auto}
.tools label{cursor:pointer}
.tools small{color:var(--muted);font-size:13px;font-weight:500}
.versions button{padding:0;border:0;background:none;color:inherit;min-height:32px}
.versions button:hover:enabled{color:var(--link)}
select{padding:4px 10px;max-width:140px}
.versions{overflow:auto;border:1px solid var(--edge);border-radius:12px;background:var(--panel)}
tbody tr:last-child :is(th,td){border:0}
table{border-collapse:collapse;width:100%;min-width:440px;text-align:left;table-layout:fixed;font-size:13px}
th,td{background:none;border:0;border-bottom:1px solid var(--edge);padding:6px 14px;height:50px;white-space:nowrap;text-overflow:ellipsis;overflow:hidden;color:inherit}
thead th{background:var(--field);color:var(--muted);font-size:12px;font-weight:500;height:36px}
tbody tr{cursor:pointer}
tbody tr:hover{background:color-mix(in srgb,var(--tint) 46%,transparent)}
tbody tr.selected{background:var(--tint)}
.name{font-weight:550;gap:7px}
.notes div{display:flex;align-items:center;flex-wrap:wrap;gap:0 14px}
.versions .action{color:var(--link);text-align:left;min-height:0}
.action:hover:enabled{text-decoration:underline}
.notes,.notes button{white-space:normal;line-height:1.6}
.notes,.next,p{color:var(--muted)}
.next{text-align:right}
.warning{color:var(--amber)}
p{text-align:center;padding:20px}
@container (max-width:720px){
  th,td{padding-inline:10px}
}
@container (max-width:560px){
  .name svg:first-child{display:none}
}
</style>
