<script setup>
import {Wifi, Cable, ChevronDown, KeyRound, ChevronRight, RefreshCw} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import Input from '../../shared/ui/Input.vue'
import {computed, inject, ref, onBeforeUnmount} from 'vue'
import {useDevice} from './device'
import DialogHeading from '../../shared/components/DialogHeading.vue'
import SshSetup from './SshSetup.vue'

const props = defineProps({locked:Boolean})
const emit = defineEmits(['changed'])
const device = useDevice()
const config = inject('config')
const {wiredIp} = config
const saved = ref(config.pairedIp)
const savedSource = ref(config.source||'')
const {form, panel} = device
const modal = ref(), sshSetup = ref()
const connected = computed(() => device.connected)
const busy = computed(() => !!panel.pending)
const wirelessModes = {'STA-L':'局域网', AP:'设备热点', 'STA-T':'远程连接'}
const modes = {...wirelessModes, WIRED:'有线连接'}
const lastWireless = ref('STA-L')
const wired = computed(() => form.mode === 'WIRED')
const useWiredKey = computed(() => wired.value && wiredIp && device.target === wiredIp)
const remote = computed(() => form.mode === 'STA-T')
const results = ref([]), finding = ref(false), discoveryMessage = ref('')
let discovery
async function saveAddress(){
  if(busy.value||connected.value)return
  panel.pending='save'
  try{
    const source=form.source.trim()
    const response=await fetch('/api/lan-address',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({previous:saved.value,address:device.target,source})})
    const data=await response.json()
    if(!response.ok)throw Error(data.error||'保存失败，请重启工作台后重试')
    saved.value=data.ip
    savedSource.value=source
    panel.feedback='默认地址已保存，连接时可留空密钥'
  }catch(error){panel.feedback=error.message}
  finally{panel.pending=''}
}
function stopDiscovery(){
  discovery?.abort()
  discovery = null
  finding.value = false
  results.value = []
  form.wired = ''
}
async function findWired(){
  stopDiscovery()
  form.key = panel.feedback = discoveryMessage.value = ''
  discovery = new AbortController()
  const {signal} = discovery
  finding.value = true
  try {
    const response = await fetch('/api/wired-discovery', {method:'POST', signal})
    if(response.status === 404)throw Error('请重启工作台服务以启用有线发现')
    const data = await response.json()
    if(signal.aborted)return
    if(!response.ok)throw Error(data.detail || data.error || '无法发现有线设备')
    results.value = data.devices
    discoveryMessage.value = data.message || (data.devices.length ? '' : '未发现宇树机器狗，请检查网线和网卡地址')
  } catch(error){
    if(!signal.aborted)discoveryMessage.value = error instanceof TypeError ? '无法访问本机工作台' : error.message
  } finally {
    if(!signal.aborted)finding.value = false
  }
}
function switchLink(mode) {
  if (busy.value || mode === form.mode) return
  if(wired.value)stopDiscovery()
  else lastWireless.value = form.mode
  form.mode = mode
  if(wired.value)findWired()
  if(remote.value)device.readCloud()
  form.key = form.password = panel.feedback = ''
}

function open() {
  modal.value.showModal()
  sshSetup.value.refresh()
  if(wired.value && !connected.value)findWired()
  if(remote.value)device.readCloud()
}
function openWireless(){
  if(wired.value)switchLink(lastWireless.value)
  if(!modal.value.open)open()
}
defineExpose({openWireless})
function clear() {
  if(discovery)stopDiscovery()
  form.key = form.password = panel.feedback = ''
  device.cancelRemote()
}
onBeforeUnmount(clear)
async function operate(action) {
  if ((props.locked && connected.value) || !await device.operate(action) || action === 'check') return
  modal.value?.close()
  emit('changed')
}
</script>

<template>
  <slot :open="open" :busy="busy">
  <Button id="device-link" type="button" :class="{online:connected}" :disabled="(locked&&connected)||busy"
    :title="locked&&connected?'请先锁定控制并结束正在使用连接的任务':connected?'管理 AS2 连接':'连接 AS2'"
    aria-haspopup="dialog" @click="open">
    <span id="link-state" role="status">{{ busy?'处理中…':connected?'AS2 已连接':'连接 AS2' }}</span>
    <span v-if="connected&&panel.identity" class="link-detail">{{ modes[form.mode] }} · {{ panel.identity }}</span>
    <ChevronDown/>
  </Button>
  </slot>
  <Teleport to="body">
    <dialog ref="modal" id="device-dialog" class="ws-modal" aria-label="设备连接" @close="clear" @keydown.stop
      @cancel="busy&&!remote&&$event.preventDefault()">
      <DialogHeading title="设备连接" close-label="关闭设备连接窗口" :busy="busy&&!remote" @close="modal.close()"/>
      <form id="live-form" @submit.prevent="panel.devices ? device.selectDevice() : !connected && operate('connect')" autocomplete="off" :hidden="connected">
        <div class="ws-switch link-kind" role="group" aria-label="连接类型">
          <Button variant="ghost" size="sm" type="button" :disabled="busy" :aria-pressed="!wired" @click="wired && switchLink(lastWireless)"><Wifi/>无线连接</Button>
          <Button variant="ghost" size="sm" type="button" title="WIRED" :disabled="busy" :aria-pressed="wired" @click="switchLink('WIRED')"><Cable/>有线连接</Button>
        </div>
        <div v-if="wired" class="wired-heading">
          <strong>有线设备{{ results.length ? ' · '+results.length : '' }}</strong>
          <Button type="button" variant="outline" :disabled="busy || finding" @click="findWired"><RefreshCw/>重新发现</Button>
        </div>
        <div v-else class="ws-switch" role="group" id="link-modes" aria-label="无线连接方式">
          <Button variant="ghost" size="sm" v-for="(name, mode) in wirelessModes" :key="mode" type="button" :title="mode" :disabled="busy"
            :aria-pressed="form.mode === mode" @click="switchLink(mode)">{{ name }}</Button>
        </div>
        <div class="link-fields" :class="{wired}">
          <template v-if="remote">
            <label v-if="panel.devices">已绑定的 AS2
              <select v-model="form.serial" required id="cloud-device">
                <option value="" disabled>选择设备</option>
                <option v-for="device in panel.devices" :key="device.sn" :value="device.sn">
                  {{ device.name }} · {{ device.sn }}{{ device.online == null ? '' : device.online ? ' · 在线' : ' · 离线' }}
                </option>
              </select>
            </label>
            <p v-else-if="panel.cloud===null">正在读取本机账号…</p>
            <template v-else-if="panel.cloud.configured&&!panel.temporary">
              <div class="account-info">
                <span>账号区域</span><strong>{{panel.cloud.region==='cn'?'中国大陆':'国际'}}</strong>
                <span>本机账号</span><strong>{{panel.cloud.email}}</strong>
              </div>
              <Button variant="outline" type="button" :disabled="busy" @click="panel.temporary=true">临时使用其他账号</Button>
            </template>
            <template v-else>
              <Button variant="outline" v-if="panel.cloud?.configured" type="button" :disabled="busy" @click="form.password='';panel.temporary=false">使用本机配置</Button>
              <label>宇树账号区域<select v-model="form.region" :disabled="busy" id="cloud-region">
                <option value="cn">中国大陆</option><option value="global">国际</option>
              </select></label>
              <label>账号邮箱<Input id="cloud-email" type="email" v-model="form.email" :disabled="busy" required maxlength="254"/></label>
              <label>密码<Input id="cloud-password" v-model="form.password" type="password" :disabled="busy" required maxlength="512"/></label>
            </template>
          </template>
          <template v-else>
            <div v-if="wired" class="wired-results" role="group" aria-label="发现的有线设备" :aria-busy="finding">
              <p v-if="finding || discoveryMessage" role="status">{{ finding ? '正在通过有线网卡发现机器狗…' : discoveryMessage }}</p>
              <label v-for="item in results" :key="item.ip" class="wired-device" :class="{selected:form.wired===item.ip}">
                <input v-model="form.wired" type="radio" name="wired" :value="item.ip" :disabled="busy" @change="form.key=panel.feedback=''">
                <span>宇树机器狗</span><span>{{item.ip}}</span>
              </label>
            </div>
            <label v-else-if="form.mode === 'AP'">热点 IP<Input id="ap-target" v-model="form.ap" :disabled="busy" required maxlength="15"/></label>
            <label v-else>IP / 序列号<Input id="target" v-model="form.target" @input="panel.feedback = ''" :disabled="busy" maxlength="64" spellcheck="false" placeholder="留空使用本机配置"/></label>
            <label :key="form.mode">AES 密钥<Input id="key" v-model="form.key" @input="$event.target.setCustomValidity('')" @invalid="$event.target.setCustomValidity('请输入 32 位十六进制密钥')" type="password" pattern="[a-fA-F0-9]{32}" autocomplete="off" :disabled="busy || (wired && !form.wired)" :placeholder="form.mode === 'AP' ? '请先连接 AS2 热点' : wired ? (useWiredKey ? '留空使用本机配置的密钥' : '填写该设备的 AES 密钥') : ''"/></label>
            <details v-if="!wired" id="device-network" :hidden="connected"><summary>网卡设置</summary>
              <label>本机 IPv4<Input id="device-source" v-model="form.source" :disabled="busy"/></label>
            </details>
          </template>
        </div>
        <div class="device-actions">
          <Button v-if="form.mode==='STA-L'&&saved&&!form.key&&device.target&&(device.target!==saved||form.source.trim()!==savedSource)"
            variant="outline" type="button" :disabled="busy" title="沿用本机当前配对的密钥" @click="saveAddress">保存为默认地址</Button>
          <Button variant="outline" v-if="!remote && !wired" id="check" @click="operate('check')" type="button" :hidden="connected" :disabled="busy||!device.target">{{ panel.pending === 'check' ? '检测中…' : '检测地址' }}</Button>
          <Button variant="outline" v-else-if="remote && panel.pending" type="button" @click="device.cancelRemote">取消</Button>
          <Button type="submit" id="connect" :hidden="connected" :disabled="panel.devices ? !form.serial : busy || (remote && panel.cloud===null) || (wired && !device.target)">
            {{ panel.pending === 'connect' ? '连接中…' : panel.pending === 'login' ? '登录中…' : remote && !panel.devices ? (panel.cloud?.configured&&!panel.temporary?'连接设备':'登录并获取设备') : '连接 AS2' }}
          </Button>
        </div>
      </form>
      <div v-if="connected" class="connected-device">
        <b>AS2 · {{ modes[form.mode] }}</b>
        <span id="robot-address">{{ panel.identity }}</span>
        <Button variant="outline" id="disconnect" :disabled="locked||busy" @click="operate('disconnect')">{{ busy?'断开中…':'断开连接' }}</Button>
      </div>
      <p v-if="!connected || panel.feedback" class="link-feedback" role="status">{{ panel.feedback }}</p>
      <div class="ssh-section">
        <SshSetup ref="sshSetup" @connect="openWireless" class="ssh-link" :disabled="busy" v-slot="{status}">
          <KeyRound/>
          机载 SSH 设置
          <span>{{status}}</span>
          <ChevronRight/>
        </SshSetup>
      </div>
    </dialog>
  </Teleport>
</template>

<style>
.platform #device-link, #driver #drive-top #device-link {
  display:inline-flex; align-items:center; gap:7px; padding:0 12px; min-height:34px;
  background:var(--brand,#245ace); color:white; border:1px solid transparent;
  font-size:13px; font-weight:500; border-radius:7px; white-space:nowrap;
}
.platform #device-link.online, #driver #drive-top #device-link.online {
  color:#146449; background:#eef9f4; border-color:#c8e8d9;
}
#device-link #link-state{display:inline-flex;align-items:center;gap:7px;color:inherit;font:inherit}
#device-link #link-state::before{display:none}
#device-link.online #link-state::before{content:"";display:block;width:7px;height:7px;border-radius:50%;background:#12956c}
#device-link .link-detail{color:#43675f;max-width:230px;overflow:hidden;text-overflow:ellipsis}
@media(max-width:1250px){#device-link .link-detail{display:none}}
#device-dialog{width:444px;box-sizing:border-box;font-size:14px}
#device-dialog .link-kind{padding:4px}
#device-dialog .link-kind button{height:34px}
#device-dialog #link-modes{border-radius:0;background:none;padding:0 0 12px;border-bottom:1px solid var(--edge)}
#device-dialog #link-modes button[aria-pressed=true]{background:var(--tint);color:var(--accent);box-shadow:none}
#device-dialog .ssh-section{margin:16px 0 -8px;border-top:1px solid var(--edge);padding-top:8px}
#device-dialog .ssh-link{display:flex;align-items:center;gap:8px;width:100%;min-height:36px;padding:0 6px;border:0;border-radius:7px;background:transparent;color:var(--ink);font:inherit;font-size:13px;cursor:pointer}
#device-dialog .ssh-link span{margin-left:auto}
#device-dialog .ssh-link :is(span,svg){color:var(--muted)}
#device-dialog .ssh-link:enabled:hover{background:var(--tint)}
#device-dialog .ssh-link:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
#device-dialog #live-form:not([hidden]),#device-dialog .connected-device{display:grid;grid-template-columns:minmax(0,1fr);gap:16px;margin:0;padding:0;border:0}
#device-dialog #live-form[hidden]{display:none}
#device-dialog #live-form>*{grid-column:1;grid-row:auto;min-width:0;justify-self:stretch}
#device-dialog .link-fields{display:grid;grid-template-columns:minmax(0,1fr);align-content:start;gap:14px}
#device-dialog .account-info{grid-template-columns:7em minmax(0,1fr);align-items:center}
#device-dialog .account-info{display:grid;gap:12px 6px;font-size:13px;color:var(--muted);margin-bottom:10px}
#device-dialog .account-info strong{color:var(--ink);font:inherit;font-weight:500;overflow-wrap:anywhere}
#device-dialog .link-fields p{margin:0;overflow-wrap:anywhere}
#device-dialog .link-feedback:empty{display:none}
#device-dialog .link-feedback{margin:8px 0 0;line-height:1.5;overflow-wrap:anywhere}
#device-dialog .link-feedback:not(:empty)+.ssh-section{margin-top:8px}
#device-dialog #live-form label{display:grid;gap:6px;font-size:13px;color:var(--ink)}
#device-dialog :is(input,select){width:100%;height:36px;box-sizing:border-box;border:1px solid var(--edge);border-radius:7px;background:var(--field,#fff);color:var(--ink);font:inherit;padding:0 10px}
#device-dialog details{padding:0;margin:0}
#device-dialog summary{cursor:pointer;color:var(--muted);font-size:13px}
#device-dialog details label{margin-top:8px}
#device-dialog .device-actions{display:flex;gap:8px}
#device-dialog :is(.connected-device,.device-actions) button{flex:1;padding:0 8px;min-height:36px;font:inherit}
#device-dialog .ws-switch button{flex:1;min-width:0;padding:0 4px;line-height:1.4}
#device-dialog .wired-heading{height:34px;display:flex;align-items:center;justify-content:space-between}
#device-dialog .wired-heading strong{font:500 14px var(--ui-font)}
#device-dialog .link-fields.wired{grid-template-rows:minmax(0,1fr) auto;gap:12px}
#device-dialog .wired-results{max-height:176px;overflow:auto}
#device-dialog .wired-results p{font-size:13px;color:var(--muted);padding:12px 0}
#device-dialog #live-form .wired-results .wired-device{grid-template-columns:16px 1fr auto;gap:10px;padding:10px;border-radius:7px;cursor:pointer}
#device-dialog .wired-device:hover,#device-dialog .wired-device.selected{background:var(--tint)}
#device-dialog .wired-device span:last-child{color:var(--muted)}
#device-dialog .wired-device input{width:16px;height:16px;padding:0;margin:0;accent-color:var(--brand)}
#device-dialog button#disconnect{color:var(--danger)}
#device-dialog button[hidden]{display:none}
#device-dialog button:disabled{opacity:.55;cursor:default}
</style>
