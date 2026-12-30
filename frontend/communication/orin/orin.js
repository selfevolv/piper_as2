import {defineStore} from 'pinia'
import {ref, shallowRef} from 'vue'
import {useDevice} from '../device/device'

export const links = {wired:'有线 SSH', wireless:'无线 SSH'}
export const date = value => value ? new Date(value).toLocaleString() : '未知'
const states = {active:'运行中',inactive:'未运行',failed:'失败',activating:'启动中',deactivating:'停止中',unknown:'未知'}
export const hasDifferences = m => m.versioned && (m.match===false || m.active_match===false)
export const serviceState = m => m.unit ? states[m.state]||m.state||'未知' : '按需执行'

export const useOrin = defineStore('orin', () => {
  const device = useDevice()
  const report = shallowRef(null)
  const error = ref(''), busy = ref(false)
  const history = shallowRef(), view = ref(''), selected = ref('')
  let socket, timer

  function close(){
    clearTimeout(timer)
    const current = socket
    socket = null
    busy.value = false
    current?.close()
  }

  function reset(){
    close()
    report.value = history.value = null
    error.value = ''
    selected.value = view.value = ''
  }

  function fail(message){
    reset()
    error.value = message
  }

  function accept(data, mode, offset){
    clearTimeout(timer)
    busy.value = false
    if(!data.reachable){
      fail(data.error || '无线 SSH 不可达')
      if(data.modules?.length && mode==='status')report.value = data
      return
    }
    if(mode==='status'){
      report.value = data
      return
    }
    const previous = report.value
    if(previous?.host!==data.host || previous.target!==data.target || previous.profile!==data.profile)return fail('机载主机发生变化，请刷新状态')
    // A detail read does not refresh the timestamp or versions of other rows.
    const modules = previous.modules.map(row=>{
      const detail = data.modules.find(item=>item.id===row.id)
      if(!detail)return row
      if(mode==='logs')return {...row,logs:detail.logs,error:detail.error||row.error}
      return detail
    })
    report.value = {...previous,modules,task:data.task,release:data.release,error:data.error}
    if(mode==='history')history.value = {items:data.history||[],offset,more:data.more,at:data.at}
  }

  function query(mode='status', id='', offset=0){
    if(!device.connected || busy.value)return
    busy.value = true
    selected.value = id
    view.value = mode
    error.value = ''
    if(mode!=='task')history.value = null
    const payload = {transport:'wireless',view:mode}
    if(mode==='history')payload.offset = offset
    else if(mode==='task')payload.task = id
    else if(id)payload.module = id
    const ws = socket ||= new WebSocket(new URL('/api/orin',location.href).href.replace(/^http/,'ws'))
    timer = setTimeout(()=>fail('查询超时，Orin 状态未确认'), 60000)
    ws.onclose = ()=>{
      if(ws!==socket)return
      if(busy.value)fail('无线查询连接已断开，请刷新')
      else close()
    }
    ws.onmessage = event=>{
      if(ws===socket)accept(JSON.parse(event.data),mode,offset)
    }
    const send = ()=>{if(ws===socket)ws.send(JSON.stringify(payload))}
    if(ws.readyState===WebSocket.OPEN)send()
    else ws.onopen = send
  }
  return {report,error,busy,history,view,selected,query,reset}
})
