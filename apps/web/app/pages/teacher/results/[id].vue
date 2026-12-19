<script setup lang="ts">
import { ArrowLeft, BarChart3, Copy, ListChecks, RefreshCw, Send, Sparkles, UsersRound } from '@lucide/vue'
import { canCreateVariant } from '../../../lib/teacher-ai-variant'
import { fetchClassResults, resultLabels, reviewLink, scoreLabel, type ClassResults, type ResultState, type StudentResult } from '../../../lib/class-results'
import { fetchTeacherAssignment, publishAttemptResults } from '../../../lib/teacher-api'
import { fetchCurrentPrincipal } from '../../../lib/student-api'

const route = useRoute()
const id = computed(() => String(route.params.id))
const results = ref<ClassResults | null>(null)
const assignment = ref<Awaited<ReturnType<typeof fetchTeacherAssignment>> | null>(null)
const selected = ref<'all' | ResultState>('all')
const search = ref('')
const loading = ref(false)
const publishing = ref(false)
const message = ref('')
const error = ref('')
const visible = computed(() => (results.value?.students ?? []).filter(row =>
  (selected.value === 'all' || row.status === selected.value) && row.student_name.includes(search.value.trim())))
const ready = computed(() => visible.value.filter(row => row.status === 'ready_to_publish' && row.attempt_id))
const queueLink = computed(() => {
  const link = reviewLink(id.value)
  if (results.value?.students.some(row => row.auto_confirmation_count) &&
      !results.value.students.some(row => row.manual_review_count)) link.query.reason = 'auto_confirmation'
  return link
})
const weak = computed(() => results.value?.items.filter(item => item.incorrect_count > 0) ?? [])
const counts = computed(() => {
  const rows = results.value?.students ?? []
  return Object.entries(resultLabels).map(([status, label]) => ({
    status: status as ResultState, label, count: rows.filter(row => row.status === status).length,
  }))
})
let generation = 0
async function load() {
  const current = ++generation
  loading.value = true
  error.value = ''
  try {
    const [summary, next] = await Promise.all([fetchTeacherAssignment($fetch, id.value), fetchClassResults($fetch, id.value)])
    if (current !== generation) return
    const initial = !results.value
    results.value = next
    assignment.value = summary
    if (initial && route.hash?.startsWith('#item-')) {
      await nextTick()
      document.getElementById(route.hash.slice(1))?.scrollIntoView({ block: 'center' })
    }
  } catch {
    if (current !== generation) return
    results.value = null
    error.value = '暂时无法读取成绩，请确认作业已发布且你有查看权限。'
  } finally { if (current === generation) loading.value = false }
}

async function publish(rows: StudentResult[]) {
  const target = id.value
  const attempts = rows.filter(row => row.status === 'ready_to_publish' && row.attempt_id)
  if (publishing.value || loading.value || !attempts.length) return
  const scope = attempts.length === 1 ? attempts[0].student_name : `当前列表中 ${attempts.length} 名学生`
  if (!window.confirm(`向${scope}发布「${assignment.value?.title}」的成绩？发布后学生即可查看。`)) return
  publishing.value = true
  message.value = ''
  let success = 0
  try {
    const { csrf_token } = await fetchCurrentPrincipal($fetch)
    if (!csrf_token) throw new Error('登录已过期，请重新登录。')
    for (const row of attempts) {
      if (id.value !== target) return
      try {
        await publishAttemptResults($fetch, csrf_token, target, row.attempt_id!)
        success++
      } catch { /* Reconcile partial success with the authoritative list below. */ }
    }
    if (id.value !== target) return
    message.value = success === attempts.length
      ? `已发布 ${success} 份成绩。`
      : `本次成功发布 ${success} 份，另有 ${attempts.length - success} 份未确认成功，请核对最新状态。`
    await load()
  } catch { message.value = '无法验证教师会话，请重新登录后再试。' }
  finally { publishing.value = false }
}

function copyLink(practice: boolean) {
  return { path: '/teacher', query: { reuse: id.value, ...(practice ? { practice: '1' } : {}) }, hash: '#assignments' }
}
onMounted(load)
watch(id, () => {
  results.value = null
  assignment.value = null
  message.value = ''
  selected.value = 'all'
  search.value = ''
  void load()
})
</script>
<template>
  <main class="teacher-workbench">
    <aside class="teacher-workbench__sidebar">
      <NuxtLink class="teacher-brand" to="/teacher"><AppBrand /></NuxtLink>
      <p class="teacher-brand__role">教师工作区</p>
      <TeacherWorkbenchNav active-module="assignments" />
    </aside>
    <section class="teacher-workbench__content">
      <div class="shell teacher-page">
        <header class="teacher-topbar">
          <NuxtLink class="teacher-topbar__back" to="/teacher#assignments"><ArrowLeft :size="16" />我的作业</NuxtLink>
          <LogoutButton />
        </header>
        <header class="teacher-page-heading">
          <div><p class="eyebrow">成绩管理</p><h1>{{ assignment?.title || '班级成绩' }}</h1></div>
          <div class="row-actions">
            <button class="button secondary" :disabled="loading || publishing" @click="load"><RefreshCw :size="16" />刷新</button>
            <NuxtLink v-if="assignment" class="button secondary" :to="copyLink(false)"><Copy :size="16" />复用作业</NuxtLink>
            <NuxtLink v-if="results" class="button primary" :to="queueLink"><ListChecks :size="17" />复核队列</NuxtLink>
          </div>
        </header>
        <p v-if="message" class="notice" role="status">{{ message }}</p>
        <p v-if="error" role="alert" class="notice">{{ error }}</p>
        <p v-else-if="!results" role="status" class="notice">正在读取成绩…</p>
        <template v-if="results">
          <div class="states" role="group" aria-label="按成绩状态筛选">
            <button :aria-pressed="selected==='all'" @click="selected='all'">全班人数<strong>{{ results.students.length }}</strong></button>
            <button v-for="count in counts" :key="count.status" :aria-pressed="selected === count.status" @click="selected=count.status">
              {{ count.label }}<strong>{{ count.count }}</strong>
            </button>
          </div>
          <section class="teacher-panel">
            <header class="line">
              <h2><UsersRound :size="19"/>学生成绩</h2>
              <div class="row-actions">
                <input v-model="search" type="search" aria-label="搜索学生" placeholder="搜索学生姓名">
                <button type="button" class="button primary" :disabled="!ready.length || publishing || loading" @click="publish(ready)">
                  <Send :size="16"/>{{ publishing ? '发布中…' : '批量发布成绩 (' + ready.length + ')' }}
                </button>
              </div>
            </header>
            <p class="help">按学生的最新提交显示。批量发布仅包含当前筛选范围内可发布的答卷。</p>
            <div class="result-grid table-head"><span>学生</span><span>提交记录</span><span>得分 / 满分</span><span>状态</span><span>操作</span></div>
            <article v-for="row in visible" :key="row.student_id" class="result-grid">
              <h3>{{ row.student_name }}</h3>
              <span class="submission">{{ row.is_correction ? '订正 · ' : '' }}{{ row.submitted_at ? new Date(row.submitted_at).toLocaleString('zh-CN', { month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit' }) : '尚未提交' }}</span>
              <strong>{{ scoreLabel(row) }}</strong>
              <div>
                <span :class="['tag', row.status === 'published' ? 'good' : row.status === 'needs_review' ? 'warn' : row.status === 'not_submitted' ? 'neutral' : '']">{{ resultLabels[row.status] }}</span>
                <small v-if="row.correction_in_progress">订正中</small><small v-if="row.has_open_appeal">申诉中</small>
              </div>
              <div class="row-action">
                <button v-if="row.status==='ready_to_publish'" class="button compact secondary" :disabled="publishing || loading" @click="publish([row])">发布成绩</button>
                <NuxtLink v-else-if="row.manual_review_count || row.auto_confirmation_count" class="text-link" :to="reviewLink(id, row)">
                  {{ row.manual_review_count ? '去复核' : '去确认' }} ({{ row.manual_review_count || row.auto_confirmation_count }})
                </NuxtLink>
                <NuxtLink v-else-if="row.has_open_appeal" class="text-link" to="/teacher/appeals">处理申诉</NuxtLink>
                <span v-else>—</span>
              </div>
            </article>
            <p v-if="!visible.length" class="notice">{{ results.students.length ? '没有符合条件的学生。' : '班级暂无学生，请先添加名册。' }}</p>
          </section>
          <section class="teacher-panel analysis">
            <header class="line"><h2><BarChart3 :size="19"/>班级易错题</h2>
              <NuxtLink v-if="weak.length" class="button secondary" :to="copyLink(true)">用 {{ weak.length }} 道错题创建巩固练习</NuxtLink>
            </header>
            <p class="help">只统计已完成复核的答卷。未得满分记为错题，订正后以最近一次提交为准。</p>
            <div v-for="item in results.items" :id="'item-' + item.assignment_item_id" :key="item.assignment_item_id" class="question">
              <div><b>第 {{ item.position }} 题</b> {{ item.prompt }}</div>
              <progress :value="item.incorrect_count" :max="item.graded_count || 1" aria-label="未得满分比例" />
              <span>{{ item.graded_count ? item.incorrect_count + ' / ' + item.graded_count + ' 人未满分' : '暂无已复核答卷' }}</span>
              <NuxtLink v-if="canCreateVariant(item)" class="variant-link"
                :to="{ path: '/teacher/ai-questions/new', query: { assignment: id, item: item.assignment_item_id } }">
                <Sparkles :size="15" aria-hidden="true" />AI 出变式
              </NuxtLink>
            </div>
          </section>
        </template>
      </div>
    </section>
  </main>
</template>
<style scoped>
.states {display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px;margin:22px 0}
.states button {background:#fff;border:1px solid var(--line);border-radius:12px;text-align:left;padding:15px 18px;font-size:13px;color:var(--muted)}
.states strong {display:block;font-size:23px;color:var(--ink);margin-top:4px}
.states button[aria-pressed=true],.states button:hover {background:var(--tint);border-color:#b8b5ff;color:var(--accent)}
.line,.row-actions,h2 {display:flex;align-items:center;flex-wrap:wrap;gap:10px}
.line {justify-content:space-between}
.row-actions input {width:180px}
.help {color:var(--muted);font-size:13px;margin:9px 0 18px}
.result-grid,.question {display:grid;grid-template-columns:1.2fr 1.2fr 1fr 1.1fr 100px;gap:12px;align-items:center;padding:15px 12px;border-top:1px solid var(--line);font-size:14px}
.result-grid h3 {font-size:15px}
.table-head {font-size:13px;color:var(--muted);background:#f7f8fc;border:none;border-radius:8px;padding-block:10px}
.result-grid>:last-child {text-align:right}
.submission,small {color:var(--muted);font-size:13px}
small {display:block;margin-top:4px}
.text-link,h2 svg {color:var(--accent);font-weight:600}
.analysis {margin-top:20px}
.question {grid-template-columns:minmax(0,1fr) 16% 125px 100px;overflow-wrap:anywhere}
.question:target {background:var(--tint);border-radius:10px}
.variant-link {display:inline-flex;justify-content:center;align-items:center;gap:5px;min-height:36px;padding:6px 10px;background:var(--tint);color:var(--accent);font-weight:600;border-radius:9px;font-size:13px}
.variant-link:hover {background:var(--accent);color:white}
.question b {color:var(--muted);margin-right:9px}
.question span {text-align:right}
@media(max-width:960px){
  .states {grid-template-columns:repeat(3,1fr)}
  .states button {padding:12px}
  .result-grid {grid-template-columns:1fr 1fr auto;gap:8px;padding-inline:0}
  .result-grid h3 {grid-column:1/3}
  .result-grid .submission {grid-column:1/3;grid-row:2}
  .result-grid strong {grid-row:1;grid-column:3;text-align:right}
  .result-grid .row-action {grid-area:2/3/4;align-self:end}
  .table-head {display:none}
  .question {grid-template-columns:minmax(0,1fr) auto auto;padding-inline:0}
  .variant-link {min-height:42px}
  .question>div {grid-column:1/-1}
}
@media(max-width:500px){
  .states {gap:6px}.states button {padding:10px 8px}.row-actions input{width:100%}
  .question {grid-template-columns:minmax(0,1fr) auto;gap:8px}
  .question progress {width:100%;grid-column:1/-1}
  .question span {text-align:left}
}
</style>
