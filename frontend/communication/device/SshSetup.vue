<script setup>
import Button from '../../shared/ui/Button.vue'
import Input from '../../shared/ui/Input.vue'
import {computed, ref, watch} from 'vue'
import {SvgIcon} from '../../app/workspace.js'
import DialogHeading from '../../shared/components/DialogHeading.vue'
import {useDevice} from './device'

defineOptions({inheritAttrs:false})
const emit = defineEmits(['connect'])
function connect(){
  dialog.value.close()
  emit('connect')
}
const dialog = ref(), config = ref(), identity = ref(''), publicKey = ref('')
const busy = ref(''), error = ref(''), message = ref('')
const device = useDevice()
const login = ref({})
const checking = ref(false)
let pending
function clearLogin(){
  pending?.abort()
  pending = null
  checking.value = false
  login.value = {}
}
watch(()=>device.connected, clearLogin)
function postSetup(payload,signal){
  return fetch('/api/orin/ssh',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(payload),signal})
}
async function checkLogin(){
  clearLogin()
  const controller = pending = new AbortController()
  checking.value = true
  try {
    const response = await postSetup({action:'wireless'},controller.signal)
    const data = await response.json()
    if(pending!==controller)return
    login.value = response.ok ? {target:data.target,at:new Date().toLocaleTimeString()}
      : {error:data.error || data.detail || '无线 SSH 登录失败'}
  } catch {
    if(pending===controller)login.value = {error:'无法访问本机工作台，请检查服务后重试'}
  } finally {
    if(pending===controller)checking.value = false
  }
}
const wireless = ref(true)
const invitation = ref(null), approval = ref('')
function resetInvitation(){
  invitation.value = null
  approval.value = ''
}
const incoming = ref(''), review = ref(null), issued = ref('')
function resetReview(){
  incoming.value = issued.value = error.value = message.value = ''
  review.value = null
}
watch(()=>device.connected, ()=>{
  if(!issued.value && busy.value!=='approve')review.value = null
})
async function authorize(action){
  busy.value = action
  error.value = message.value = ''
  try {
    const response = await postSetup(action==='review'
      ? {action,code:incoming.value.trim()}
      : {action,confirmation:review.value.confirmation})
    const data = await response.json()
    if(!response.ok){
      review.value = null
      error.value = data.detail || data.error || '请重新核对申请'
    } else if(action==='review'){
      review.value = data
    } else {
      issued.value = data.approval
    }
  } catch {
    review.value = null
    error.value = action==='approve'?'未收到授权结果，请核对机载公钥记录后重试':'无法访问本机工作台'
  } finally {
    busy.value = ''
  }
}
async function copyCode(code,label){
  try {
    await navigator.clipboard.writeText(code)
    error.value = ''
    message.value = '已复制'+label
  } catch {
    error.value = '请手动复制'+label
  }
}
const visible = ref(false)
const ethernet = ref({})
const networkStates = {
  checking:'检测中…', ready:'网卡就绪', disconnected:'未连接网线',
  address:'缺少 192.168.123.x/24 地址', ambiguous:'多个直连地址', failed:'检测失败'
}
let probe
async function inspectEthernet(){
  probe?.abort()
  if(!visible.value || wireless.value)return
  probe = new AbortController()
  const {signal} = probe
  ethernet.value = {state:'checking'}
  try {
    const response = await postSetup({action:'wired'},signal)
    const data = await response.json()
    if(!signal.aborted)ethernet.value = response.ok ? data : {state:'failed'}
  } catch {
    if(!signal.aborted)ethernet.value = {state:'failed'}
  }
}

watch([visible,wireless],inspectEthernet)
const changed = computed(()=>config.value?.editable && identity.value!==config.value.identity)
function selectMode(value){
  if(wireless.value===value)return
  wireless.value=value
  error.value=message.value=''
}
const loginState = computed(()=>{
  if(changed.value)return '密钥未保存'
  if(!config.value?.valid)return '待配置登录密钥'
  if(!config.value.paired)return '待配对'
  if(!device.connected)return '未连接 AS2'
  if(checking.value)return '正在登录…'
  if(login.value.error)return '登录失败'
  return login.value.target ? '登录成功' : '尚未检查'
})
const status = computed(() => {
  const data = config.value
  if(!data)return busy.value ? '读取中…' : '状态未知'
  if(!data.configured)return '未配置'
  return data.valid && data.present ? '已配置' : '待核对'
})
async function request(action){
  clearLogin()
  busy.value = action
  error.value = message.value = ''
  try {
    const payload = {action}
    if(action==='enroll' || action==='accept')payload.identity = identity.value
    if(action==='accept')payload.approval = approval.value.trim()
    if(action==='create')Object.assign(payload,{identity:identity.value,public:publicKey.value.trim().split(/\s+/).slice(0,2).join(' ')})
    if(action==='change')Object.assign(payload,{identity:identity.value,previous:config.value.identity})
    const response = await postSetup(payload)
    const data = await response.json()
    if(!response.ok){
      if(action==='test' || action==='pair')inspectEthernet()
      error.value = response.status===404 ? '当前工作台缺少 SSH 设置接口，请重启本机工作台' : data.detail || data.error || '无法读取 SSH 设置'
      return
    }
    if(action==='enroll'){
      invitation.value = {...data,identity:identity.value}
      approval.value = ''
      return
    }
    config.value = data
    const preferred = invitation.value?.identity || 'id_ed25519_as2_edu'
    identity.value = data.configured ? data.identity : data.keys.includes(preferred)?preferred:''
    if(action!=='status' || data.paired || invitation.value?.identity!==identity.value)resetInvitation()
    if(action==='accept')message.value = '已配对，请连接 AS2 并检查无线登录'
    if(action==='test') message.value = '有线 SSH 登录成功 · unitree'
    if(action==='pair') message.value = '有线登录和配对已确认。'
    if(['change','create'].includes(action) && data.valid)message.value = '已保存到本机，尚未验证登录'
  } catch {
    error.value = '无法访问本机工作台，请检查服务后重试'
  } finally {
    busy.value = ''
  }
}
function refresh(){
  if(busy.value)return
  config.value = null
  request('status')
}
defineExpose({refresh})
function open(){
  wireless.value = device.form.mode !== 'WIRED'
  publicKey.value = ''
  dialog.value.showModal()
  visible.value = true
  refresh()
}
</script>

<template>
  <Button variant="ghost" size="sm" v-bind="$attrs" type="button" aria-haspopup="dialog" @click="open"><slot :status="status">机载 SSH 设置</slot></Button>
  <Teleport to="body">
    <dialog class="ws-modal ssh-setup" ref="dialog" aria-label="机载 SSH 设置" @keydown.stop @close="visible=false"
      @cancel="busy && $event.preventDefault()">
      <DialogHeading title="机载 SSH 设置" :busy="!!busy" @close="dialog.close()">
        <Button variant="ghost" size="icon-sm" type="button" class="refresh" aria-label="刷新配置" title="刷新配置"
                :disabled="!!busy || checking" @click="inspectEthernet();request('status')"><SvgIcon name="loop" :size="16"/></Button>
      </DialogHeading>
      <div class="ws-switch" role="group" aria-label="SSH 连接方式">
        <Button variant="ghost" size="sm" type="button" :aria-pressed="wireless" :disabled="!!busy" @click="selectMode(true)">无线</Button>
        <Button variant="ghost" size="sm" type="button" :aria-pressed="!wireless" :disabled="!!busy" @click="selectMode(false)">有线</Button>
      </div>
      <form @submit.prevent="!busy && (changed || (!wireless && !config?.configured)) && request(changed?'change':'create')">
        <div class="fields">
        <template v-if="config">
          <template v-if="wireless">
            <div v-if="device.connected || changed || !config.valid || !config.paired" class="line">
              <code v-if="login.target">unitree@{{login.target}}</code>
              <strong v-else>SSH 登录</strong>
              <span class="state" role="status" :class="{checking,success:login.target, warn:login.error}">{{loginState}} {{login.at}}</span>
            </div>
            <p v-if="config.configured && !config.valid">请在「有线」中核对 SSH 配置。</p>
            <p v-else-if="!config.paired && !invitation">选择个人 Ed25519 密钥，向已配对的管理员申请默认 Orin 的登录权限。</p>
            <p v-else-if="login.error" class="warn">{{login.error}}</p>
            <p v-else-if="!config.deviceConfigured && !device.connected">先连接 AS2，即可通过当前会话验证 Orin 配对，无需保存 AES 密钥。</p>
            <div v-if="config.valid && !config.editable" class="line">登录密钥
              <Button variant="ghost" size="sm" type="button" class="key" @click="selectMode(false)">查看自定义配置 ›</Button>
            </div>
          </template>
          <template v-else>
            <div class="line">
              <strong>以太网</strong>
              <span class="state" role="status" :class="{success:ethernet.state==='ready', checking:ethernet.state==='checking'}">
                {{networkStates[ethernet.state] || '状态未知'}}
              </span>
            </div>
          <template v-if="config.configured">
            <div v-if="!config.editable" class="line">登录密钥 <code>{{config.identity || '未指定'}}</code></div>
            <p v-if="!config.valid" class="warn">目标与项目默认的 unitree@192.168.123.18:22 不符，请核对本机配置。</p>
            <p v-else-if="!config.present" class="warn">未找到首选密钥文件，请检查 SSH 代理或本机密钥路径。</p>
            <p v-if="!config.editable">自定义 OpenSSH 配置，请编辑 <code>~/.ssh/config</code> 后刷新。</p>
          </template>
          </template>
          <template v-if="!config.configured || (config.editable && (!wireless || config.valid))">
            <label>SSH 登录密钥
              <select v-model="identity" required :disabled="!!busy || checking" @change="resetInvitation();clearLogin();message=error=''">
                <option value="" disabled>选择 ~/.ssh 下的密钥对</option>
                <option v-if="config.identity && !config.keys.includes(config.identity)" disabled :value="config.identity">{{config.identity}}</option>
                <option v-for="name in config.keys" :key="name">{{name}}</option>
              </select>
            </label>
            <details v-if="!config.keys.length || (!wireless && !config.configured)" :open="!config.keys.length">
              <summary>如何准备登录密钥？</summary>
              <p>在 PowerShell 生成个人密钥，已有密钥可跳过。请勿覆盖原文件。生成后刷新列表。</p>
              <code>New-Item -ItemType Directory -Force "$HOME/.ssh"<br>ssh-keygen -t ed25519 -f "$HOME/.ssh/id_ed25519_as2_edu"</code>
              <p>带口令的密钥需先在本机 SSH 代理中解锁。</p>
            </details>
          </template>
          <template v-if="wireless && invitation && !config.paired">
            <div class="line">申请码<Button type="button" class="key" variant="ghost" size="sm" @click="copyCode(invitation.code,'申请码')">复制申请码</Button></div>
            <code>{{invitation.code}}</code>
            <p>私发给管理员并核对申请指纹。重启工作台服务或重新申请后，原授权码失效。</p>
            <code>{{invitation.fingerprint}}</code>
            <label>管理员授权码
              <Input v-model="approval" placeholder="仅粘贴已核实的管理员发回的授权码" autocomplete="off" spellcheck="false" :disabled="!!busy"/>
            </label>
            <button class="key" type="button" :disabled="!!busy" @click="request('enroll')">重新生成申请码</button>
          </template>
          <details v-if="wireless && config.valid && config.paired && !changed" class="connection">
            <summary>授权新电脑</summary>
            <div class="grant">
              <template v-if="issued">
                <strong>已授权 · {{review.target}}</strong>
                <p>通过可信私聊将授权码发给申请人，在新电脑上导入。</p>
                <code>{{issued}}</code>
                <Button type="button" @click="copyCode(issued,'授权码')">复制授权码</Button>
                <button class="key" type="button" @click="resetReview">完成</button>
              </template>
              <template v-else-if="review">
                <strong>unitree@{{review.target}}</strong>
                <p>与申请人核对指纹。确认后，这台电脑的公钥将立即获得机载账号登录权限。</p>
                <code>{{review.fingerprint}}</code>
                <Button type="button" :disabled="!!busy || checking" @click="authorize('approve')">{{busy==='approve'?'授权中…':'确认授权并生成授权码'}}</Button>
                <button class="key" type="button" :disabled="!!busy" @click="resetReview">取消</button>
              </template>
              <template v-else-if="device.connected">
                <label>新电脑的申请码
                  <Input v-model="incoming" :disabled="!!busy" placeholder="粘贴申请码" autocomplete="off" spellcheck="false"/>
                </label>
                <Button type="button" :disabled="!!busy || checking || !incoming.trim()" @click="authorize('review')">核对设备与申请</Button>
              </template>
              <p v-else>请先连接要授权的默认 AS2。</p>
            </div>
          </details>
          <template v-if="!wireless">
          <template v-if="!config.configured">
            <label>机载主机公钥
              <Input v-model="publicKey" required pattern="ssh-ed25519\s+.*" placeholder="ssh-ed25519 AAAA…" autocomplete="off" spellcheck="false" :disabled="!!busy"/>
            </label>
            <p>向管理员索取已核验的 Orin 主机公钥（ssh_host_ed25519_key.pub）。保存将向本机 ~/.ssh/config 添加别名并记录主机身份。</p>
          </template>
          <details class="connection">
            <summary>连接详情</summary>
            <div v-if="ethernet.address" class="line">本机地址<code>{{ethernet.address}}</code></div>
            <div class="line">as2-edu<code>{{config.user}}@{{config.host}}:{{config.port}}</code></div>
            <Button variant="ghost" size="sm" v-if="config.valid && !changed" type="button" class="key" :disabled="!!busy" @click="request('pair')">
              {{busy==='pair'?'处理中…':config.paired?'核对无线配对':'通过网线配对'}}
            </Button>
          </details>
          </template>
        </template>
        </div>
        <div role="status" :class="{warn:error}">{{error || message || (busy==='status'?'读取本机配置…':'')}}</div>
        <footer>
          <Button type="submit" v-if="changed" :disabled="!!busy">保存登录密钥</Button>
          <template v-else-if="wireless && config">
            <Button v-if="!config.valid && (config.configured || config.paired)" type="button" :disabled="!!busy" @click="selectMode(false)">核对 SSH 配置</Button>
            <Button v-else-if="!config.paired && !invitation" type="button" :disabled="!!busy || !identity" @click="request('enroll')">生成申请码</Button>
            <Button v-else-if="!config.paired" type="button" :disabled="!!busy || !approval.trim()" @click="request('accept')">导入授权并配对</Button>
            <Button v-else-if="!device.connected" type="button" :disabled="!!busy" @click="connect">连接 AS2</Button>
            <Button v-else type="button" :disabled="!!busy || checking" @click="checkLogin">检查无线连接</Button>
          </template>
          <Button v-else-if="config?.valid && ethernet.state && !['ready','failed'].includes(ethernet.state)" type="button"
                  :disabled="!!busy || ethernet.state==='checking'" @click="inspectEthernet">
            {{ethernet.state==='checking'?'检测中…':'重新检测网卡'}}
          </Button>
          <Button v-else-if="config?.configured" type="button" :disabled="!!busy || !config.valid" @click="request('test')">{{busy==='test'?'检查中…':'检查有线连接'}}</Button>
          <Button type="submit" v-else-if="config" :disabled="!!busy || !identity || !publicKey.trim()">{{busy==='create'?'保存中…':'保存到本机'}}</Button>
        </footer>
      </form>
    </dialog>
  </Teleport>
</template>

<style scoped>
.ssh-setup{width:420px;box-sizing:border-box}
.ssh-setup[open],form{display:flex;flex-direction:column;min-height:0}
.ssh-setup>.ws-heading{margin-bottom:4px;border:0;gap:4px}
.refresh{margin-left:auto}
.ws-switch button{flex:1;cursor:pointer;height:32px}
form{margin-top:16px;gap:14px}
label,.fields{display:grid;gap:10px;min-width:0}
.fields{overflow:auto;padding:2px;grid-template-columns:minmax(0,1fr)}
label{gap:6px;font-size:13px}
.line{min-height:21px;display:flex;align-items:center;justify-content:space-between;gap:10px}
.line strong{font-size:14px;font-weight:550}
.state{flex:none;display:flex;align-items:center;gap:7px}
.state::before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}
.state.success{color:var(--positive)}
.state.checking{color:var(--brand)}
.line code,.line .key{min-width:0}
.line .key{text-align:right}
footer{padding:0}
footer button{width:100%}
code{font-size:13px;overflow-wrap:anywhere;user-select:text}
p,span,summary,[role=status]{margin:0;color:var(--muted);font-size:13px}
summary{cursor:pointer;color:var(--brand)}
details{padding:0}
details p{margin:6px 0}
.connection{font-size:13px;padding:12px;border-radius:9px;background:var(--surface)}
.grant{display:grid;grid-template-columns:minmax(0,1fr);gap:8px;margin-top:12px}
.connection summary{color:var(--muted)}
.connection summary:hover{color:var(--ink)}
.connection .line,.connection button{margin-top:8px}
select,input{box-sizing:border-box;width:100%;height:36px;padding:0 9px;background:var(--field);color:inherit;border:1px solid var(--edge);border-radius:7px;font:inherit}
.key{font:inherit;font-size:13px;color:var(--brand);padding:0;border:0;background:none;cursor:pointer;justify-self:start;overflow-wrap:anywhere;text-align:left}
.key:hover{text-decoration:underline}
.warn{color:var(--danger)}
[role=status]:empty{display:none}
</style>
