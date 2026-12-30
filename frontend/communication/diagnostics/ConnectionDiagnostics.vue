<script setup>
import Button from '../../shared/ui/Button.vue'
import Input from '../../shared/ui/Input.vue'
import {ref, computed, reactive, onMounted, onUnmounted, useTemplateRef, inject} from 'vue'
import {useDiagnosticRtc, useRtc} from '../webrtc/rtc'
import {Camera, RefreshCw, Unplug, Network, Activity, ScanSearch} from '@lucide/vue'
import DeviceLayout from '../../shared/components/DeviceLayout.vue'

const config = inject('config')
const standalone = config.entry === 'diagnostics'
const rtc = standalone ? useRtc() : useDiagnosticRtc()
const prefix = standalone ? '' : '/diagnostics'
const form=reactive({target:config.sn,source:config.discoveryIp ?? config.source,key:''})
const state=ref({}), action=ref(''), time=ref('—'), stamp=ref('')
const checked=ref(''), message=ref(''), badge=ref('正在检查连接')
const connected=computed(()=>Boolean(state.value.connected))
const busy=computed(()=>Boolean(action.value))
const locked=computed(()=>busy.value||connected.value)
const photo=useTemplateRef('photo')
const clear=()=>{checked.value=message.value=''}
const lifetime=new AbortController()
function update(data){
  state.value=data
  badge.value=connected.value?'已连接':'未连接'
  time.value=connected.value?new Date().toLocaleTimeString():'—'
  message.value=data.warning||''
  if(!connected.value)clearPhoto()
}
function clearPhoto(){
  stamp.value=''
  if(photo.value)photo.value.width=0
}
async function snapshot(response){
  const image=await createImageBitmap(await response.blob())
  try{
    const canvas=photo.value
    if(!canvas)return
    canvas.width=image.width
    canvas.height=image.height
    canvas.getContext('2d').drawImage(image,0,0)
    stamp.value='相机快照 · '+new Date().toLocaleTimeString()
  }finally{image.close()}
}
async function request(op){
  if(busy.value)return
  action.value=op
  clear()
  if(op==='snapshot')clearPhoto()
  if(op==='check')checked.value='等待握手响应…'
  try{
    const {target,source,key}=form
    if(op==='connect'){
      form.key=''
      badge.value='正在连接…'
      update(await rtc.connect({target,source,key}))
      op='status'
    }
    const response=await fetch(op==='check' ? '/check' : prefix+'/'+op,{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(op==='check'?{target,source}:{}),
      signal:AbortSignal.any([lifetime.signal,AbortSignal.timeout(35000)])
    })
    if(!response.ok)throw Error((await response.json()).error||'请求失败，请刷新状态。')
    if(op==='snapshot')return await snapshot(response)
    if(op==='disconnect')rtc.close()
    const data=await response.json()
    if(op==='check'){
      checked.value=data.ip+' 已响应，尚未认证'
      form.target=data.ip
    }else update(data)
  }catch(error){
    checked.value=''
    if(op!=='snapshot'&&op!=='check'){
      update({})
      badge.value='状态待确认'
    }
    message.value=error.name==='TimeoutError'?'请求超时，请刷新状态':error instanceof TypeError?'服务不可用，请检查本机服务并刷新状态':error.message
  }finally{action.value=''}
}
function prefill(){
  if(locked.value||form.key)return
  const ip=new URLSearchParams(location.hash.slice(1)).get('ip')
  if(!ip||!/^(?:10\.|172\.(?:1[6-9]|2\d|3[01])\.|192\.168\.)/.test(ip))return
  const parts=ip.split('.')
  if(parts.length!==4||parts.some(n=>!/^(?:0|[1-9]\d{0,2})$/.test(n)||Number(n)>255))return
  form.target=ip
  clear()
}
onMounted(()=>{
  window.addEventListener('hashchange',prefill,{signal:lifetime.signal})
  prefill()
  request('status')
})
onUnmounted(()=>lifetime.abort())
</script>

<template>
<component :is="standalone ? DeviceLayout : 'div'" :diagnostic="standalone || undefined">
<div id="diagnostics">
  <section class="control-card" aria-labelledby="connection-title">
    <div class="section-head">
      <h2 id="connection-title"><Network :size="18"/>局域网连接</h2>
      <span class="pill" id="connection" role="status" :data-state="connected?'online':''">{{ badge }}</span>
    </div>
    <p id="hint">仅读取姿态和相机快照。使用真机控制前请先断开诊断连接。</p>
    <form id="connect-form" @submit.prevent="request('connect')" autocomplete="off">
      <label>设备 IP 或序列号
        <Input id="target" :disabled="locked" v-model="form.target" @input="clear" required
               maxlength="64" spellcheck="false" placeholder="同一局域网内的 AS2"/>
      </label>
      <label>AES 密钥
        <Input id="key" :disabled="locked" v-model="form.key" type="password" autocomplete="off"
               pattern="[0-9a-fA-F]{32}" placeholder="留空使用本机配置" title="32 位十六进制密钥"/>
      </label>
      <details id="interface-field">
        <summary>网卡设置</summary>
        <label>按序列号查找时使用的本机 IPv4
          <Input id="source" :disabled="locked" v-model="form.source" @input="clear" maxlength="15" placeholder="留空使用默认路由"/>
        </label>
      </details>
      <div class="diagnosticActions">
        <Button variant="outline" type="button" id="check" :disabled="locked||!form.target?.trim()" @click="request('check')">
          <ScanSearch/>{{ action==='check'?'检测中…':'检测地址' }}
        </Button>
        <Button type="submit" id="connect" :disabled="locked">{{ action==='connect'?'连接中…':'连接 AS2' }}</Button>
      </div>
    </form>
    <p id="checked" v-text="checked" role="status"></p>
    <p role="alert" id="message" v-text="message"></p>
    <details class="help">
      <summary>地址与密钥</summary>
      <p>在路由器的在线设备中查找 AS2 的 IPv4 地址，或输入机身序列号。检测地址无需密钥。连接时优先使用输入的密钥，留空时读取本机 .env 中与 IP 匹配的密钥。</p>
      <p>如需查询密钥，在项目目录的 PowerShell 中运行下方命令，替换邮箱和序列号。第三方 SDK 将登录宇树云并查询绑定设备。国际账号将 cn 改为 global。</p>
    <code>.\.venvs\webrtc\Scripts\unitree-fetch-aes-key.exe --device-type As2 --region cn --email "绑定邮箱" --sn "设备序列号" --quiet</code>
    </details>
  </section>
  <section class="control-card" aria-labelledby="state-title">
    <div class="section-head">
      <h2 id="state-title"><Activity :size="18"/>设备状态</h2>
      <div class="control-header-actions">
        <Button variant="outline" id="refresh" :disabled="busy" @click="request('status')"><RefreshCw/>{{ action==='status'?'刷新中…':'刷新状态' }}</Button>
        <Button variant="outline" id="disconnect" :disabled="busy || !connected" @click="request('disconnect')"><Unplug/>{{ action==='disconnect'?'断开中…':'断开连接' }}</Button>
      </div>
    </div>
    <dl class="device-status">
      <div><dt>设备 IP</dt><dd id="ip">{{ state.ip || '—' }}</dd></div>
      <div><dt>运动状态</dt><dd id="mode">{{ state.mode ? state.mode + ' · FSM ' + state.fsm : '—' }}</dd></div>
      <div><dt>上次查询</dt><dd id="time">{{time}}</dd></div>
    </dl>
    <div class="section-head">
      <h2>前置相机</h2>
      <Button :variant="connected?'default':'outline'" id="snapshot" :disabled="busy || !connected" @click="request('snapshot')">
        <Camera/>{{ action==='snapshot'?'获取中…':'获取快照' }}
      </Button>
    </div>
    <div class="diagnostic-preview">
      <div v-if="!stamp" role="status">
        <Camera :size="36" :stroke-width="1.5"/>
        {{ action==='snapshot'?'正在获取快照':connected?'尚未获取快照':'连接后可获取快照' }}
      </div>
      <canvas id="photo" ref="photo" :hidden="!stamp" aria-label="前置相机快照"></canvas>
      <span id="stamp" :hidden="!stamp" v-text="stamp"></span>
    </div>
  </section>
</div>
</component>
</template>

<style scoped>
#diagnostics .control-card{background:var(--panel,#fff);border-radius:14px;gap:0}
#diagnostics .section-head h2{display:flex;align-items:center;gap:9px;margin:0}
#diagnostics #hint{font-size:12px}
#diagnostics .device-status{gap:0;border:1px solid var(--edge);border-radius:10px;background:var(--surface);padding:12px 0;margin:16px 0}
#diagnostics .device-status>div{padding:0 14px;overflow-wrap:anywhere}
#diagnostics .device-status>div+div{border-left:1px solid var(--edge)}
#diagnostics .diagnostic-preview{background:radial-gradient(ellipse at top,#223451,#101928 80%);border-radius:12px}
#diagnostics .diagnostic-preview>div{color:#b5c7e2}
#diagnostics .control-header-actions{display:flex;flex-wrap:wrap;gap:8px}
</style>
