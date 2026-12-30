<script setup>
import {date, links} from './orin'
import {SvgIcon} from '../../app/workspace'

defineProps({record:{type:Object, required:true}, labels:Object, detailed:Boolean, historical:Boolean})
const phases = {prepare:'准备回退',upload:'上传',verify:'校验',install:'安装',activate:'激活',confirm:'确认'}
const results = {pending:'结果未确认',succeeded:'脚本执行成功',failed:'失败'}
const matches = value => value===true?'一致':value===false?'不同':'未确认'
</script>

<template>
  <div class="record">
    <div class="line">
      <b><SvgIcon name="lab"/>{{labels[record.module]||labels[record.action]||record.module||record.action}} {{record.action?.endsWith('rollback')?'回退':'发布'}}</b>
      <span :class="record.result==='failed'?'warn':record.result==='succeeded'?'ok':'pending'">
        <SvgIcon :name="record.result==='succeeded'?'checked':record.result==='failed'?'warning':'clock'"/>
        {{results[record.result]||'结果未确认'}}
      </span>
      <span v-if="record.result==='succeeded'&&record.module!=='install'" :class="{pending:record.active_match!==true}">
        {{record.active_match==null?'运行版本待确认':'运行与安装版本'+matches(record.active_match)}}
      </span>
      <span v-else-if="record.phase&&record.result==='pending'">{{phases[record.phase]||record.phase}}</span>
      <slot/>
    </div>
    <div v-if="record.reason" class="warn">{{record.reason}}</div>
    <div v-if="historical||detailed||!record.token||record.result==='failed'" class="meta">
      {{phases[record.phase]||record.phase||'阶段未知'}} <span v-if="record.exit!=null">· 退出码 {{record.exit}}</span>
      · 最后记录 {{date(record.updated||record.started)}} · {{links[record.transport]||record.transport||'连接未知'}}
    </div>
    <template v-if="detailed">
      <p>任务 {{record.token}} · 开始 {{date(record.started)}}</p>
      <p>原版本 {{record.before||'未知'}} · 目标 {{record.release||'未知'}} · 完成后 {{record.after||'未知'}}（与目标{{matches(record.installed_match)}}）</p>
      <p v-if="record.module!=='install'">当时进程 {{record.running||'未确认'}}（与安装版本{{matches(record.active_match)}}） · 服务 {{record.state||'未知'}} {{record.evidence}}</p>
      <details v-if="record.events?.length">
        <summary>阶段记录</summary>
        <div v-for="event in record.events" :key="event.at">{{date(event.at)}} · {{phases[event.phase]||event.phase}} · {{results[event.result]||event.result}}</div>
      </details>
      <details>
        <summary>变化文件与摘要</summary>
        <code>{{record.code}}</code>
        <div v-if="!record.changes?.length">没有记录到变化文件</div>
        <div v-for="name in record.changes" :key="name">{{name}} <code>{{record.hashes?.[name]}}</code></div>
      </details>
      <details>
        <summary>发布日志</summary>
        <small>{{record.log_path}}</small>
        <pre>{{record.log||'暂无可显示的记录'}}</pre>
      </details>
    </template>
  </div>
</template>

<style scoped>
.line{display:flex;align-items:center;flex-wrap:wrap;gap:6px 18px;min-height:32px}
.line b,.line span{display:inline-flex;align-items:center;gap:7px}
.line b{font-size:14px;font-weight:550}
.meta,small{color:var(--muted);font-size:12px}
.ok,.pending,.warn{border-radius:6px;padding:2px 7px;background:color-mix(in srgb,currentColor 9%,transparent);font-size:12px}
.ok{color:var(--positive)}
.pending{color:var(--amber)}
.warn{color:var(--danger)}
p,details{margin:6px 0}
pre{padding:12px;background:var(--surface);color:var(--ink);border-radius:8px;max-height:260px;overflow:auto;white-space:pre-wrap}
</style>
