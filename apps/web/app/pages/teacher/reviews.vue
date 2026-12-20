<template>
  <main class="teacher-workbench">
    <aside class="teacher-workbench__sidebar">
      <NuxtLink class="teacher-brand" to="/teacher"><AppBrand /></NuxtLink>
      <p class="teacher-brand__role">教师工作区</p>
      <TeacherWorkbenchNav active-module="reviews" />
    </aside>

    <section class="teacher-workbench__content">
      <div class="shell teacher-page">
        <header class="teacher-topbar">
          <NuxtLink class="teacher-topbar__back" to="/teacher">← 返回教师工作台</NuxtLink>
          <LogoutButton />
        </header>
        <p class="eyebrow">教师端 · 复核</p>
        <header class="teacher-page-heading">
      <h1>复核队列</h1>
      <NuxtLink v-if="resultId" class="button primary" :to="`/teacher/results/${resultId}`">管理成绩</NuxtLink>
      <NuxtLink v-else class="button secondary" to="/teacher#assignments">查看我的作业</NuxtLink>
    </header>
    <p v-if="message" class="notice" role="status">{{ message }}</p>

    <section class="card wide">
      <h2>筛选待处理事项</h2>
      <form class="stack review-filters" @submit.prevent="applyFilters">
        <label>班级<select :disabled="loading || saving" v-model="filters.class_id" aria-label="复核班级"><option value="">全部班级</option><option v-for="classroom in workspace.classes" :key="classroom.id" :value="classroom.id">{{ classroom.code }} · {{ classroom.name }}</option></select></label>
        <label>作业<select :disabled="loading || saving" v-model="filters.assignment_id" aria-label="复核作业"><option value="">全部作业</option><option v-for="assignment in workspace.assignments" :key="assignment.id" :value="assignment.id">{{ assignment.title }}</option></select></label>
        <label>学科<select :disabled="loading || saving" v-model="filters.subject" aria-label="复核学科"><option value="">全部学科</option><option value="mathematics">数学</option><option value="english">英语</option></select></label>
        <label>题型<select :disabled="loading || saving" v-model="filters.question_type" aria-label="复核题型"><option value="">全部题型</option><option v-for="type in questionTypes" :key="type" :value="type">{{ type }}</option></select></label>
        <label>原因<select :disabled="loading || saving" v-model="filters.reason" aria-label="复核原因"><option value="">默认 · 人工复核</option><option value="auto_confirmation">确定性答案待确认</option><option value="needs_review">需人工复核</option></select></label>
        <button class="button secondary" :disabled="loading || saving" type="submit">{{ loading ? '正在加载…' : '应用筛选' }}</button>
      </form>
    </section>

    <section class="stack" aria-labelledby="review-list-heading">
      <header class="teacher-page-heading">
        <h2 id="review-list-heading">待复核答案 · {{ tasks.length }}</h2>
        <button v-if="attemptId" :disabled="loading || saving" type="button" class="button secondary compact" @click="applyFilters">查看全部学生</button>
        <button v-if="canSelectAll" :disabled="loading || saving" type="button" class="button secondary compact" @click="toggleAll">
          {{ batchTaskIds.length === tasks.length ? '取消全选' : '全选本次作业' }}
        </button>
      </header>
      <article v-for="task in tasks" :key="task.id" class="assignment">
        <div><span class="subject">{{ task.question_type }} · {{ task.reason === 'auto_confirmation' ? '待确认' : '人工复核' }}</span>
        <h3>{{ task.student_name }} · 第 {{ task.position }} 题</h3><p>{{ task.assignment_title }} · {{ task.submitted_late ? '迟交' : '按时提交' }}</p></div>
        <div class="actions"><input v-if="task.reason === 'auto_confirmation'" :disabled="loading || saving" v-model="batchTaskIds" :aria-label="`批量确认 ${task.id}`" type="checkbox" :value="task.id"><button class="button secondary" type="button" :disabled="saving || loading" @click="selectTask(task)">查看证据</button></div>
      </article>
      <p v-if="!loading && tasks.length === 0" class="notice">当前筛选条件下没有待处理复核。<NuxtLink v-if="resultId" :to="`/teacher/results/${resultId}`">查看可发布的成绩 →</NuxtLink></p>
      <button v-if="batchTaskIds.length" class="button primary" :disabled="saving" type="button" @click="confirmBatch">批量确认 {{ batchTaskIds.length }} 个确定性答案</button>
    </section>

        <section v-if="activeTask && detail" id="review-detail" class="card wide" aria-labelledby="review-detail-heading">
      <span class="tag">{{ activeTask.student_name }} · 第 {{ activeTask.position }} 题</span>
      <h2 id="review-detail-heading">复核详情</h2>
      <p v-if="detail.reading_material" class="passage">{{ detail.reading_material }}</p>
      <p class="prompt">{{ detail.prompt }}</p>
      <div class="evidence">
        <div><p>学生答案</p><strong>{{ detail.answer?.text ?? detail.answer?.latex ?? pretty(detail.answer) }}</strong></div>
        <div><p>系统暂分</p><strong>{{ detail.grading.score }} / {{ detail.grading.max_score }}</strong></div>
      </div>
      <TeacherReadingAssist
        v-if="activeTask.question_type === 'E4' && activeTask.id === detail.id && detail.status === 'open' && detail.reading_assist_available === true"
        :key="`${detail.id}:${detail.version}`"
        :task-id="detail.id" :version="detail.version" :disabled="saving || loading"
        :passage="detail.reading_material" :answer="typeof detail.answer?.text === 'string' ? detail.answer.text : null"
      />
      <details><summary>查看评分规则、证据与复核记录</summary>
        <h3>规则快照</h3><pre>{{ pretty(detail.rule_snapshot) }}</pre>
        <h3>评分结果</h3><pre>{{ pretty(detail.grading) }}</pre>
        <h3>评分点与信号</h3><pre>{{ pretty(detail.signals) }}</pre>
        <h3>既有决策</h3><pre>{{ pretty(detail.decisions) }}</pre>
      </details>
      <form v-if="detail.status === 'open'" class="stack" @submit.prevent="submitDecision">
        <label>处理方式<select :disabled="saving" v-model="decision.action" aria-label="处理方式"><option value="confirm">确认原评分</option><option value="adjust_score">改分</option><option value="request_regrade">重新批改</option><option value="report_rule_problem">报告规则问题</option></select></label>
        <label v-if="decision.action === 'adjust_score'">最终分数<input v-model.number="decision.score" aria-label="最终分数" required type="number" min="0" :max="detail.grading.max_score" step="any"></label>
        <label v-if="requiresReason">处理理由<textarea v-model.trim="decision.reason" aria-label="处理理由" required rows="3" /></label>
        <button class="button primary" :disabled="saving" type="submit">保存复核决策</button>
      </form>
      <button v-if="detail.status === 'resolved' && resolvedAttempt?.status === 'ready_to_publish'" class="button primary release" :disabled="saving" type="button" @click="publishResult">发布此学生成绩</button>
      <button v-else-if="resolvedAttempt?.auto_confirmation_count || resolvedAttempt?.manual_review_count"
        class="button secondary release" type="button" :disabled="loading || saving" @click="resumeAttempt">
        {{ resolvedAttempt.manual_review_count ? '继续人工复核' : '继续确认自动评分' }}
      </button>
        </section>
      </div>
    </section>
  </main>
</template>

<script setup lang="ts">
import { fetchClassResults, type StudentResult } from '../../lib/class-results'
import { fetchCurrentPrincipal } from '../../lib/student-api'
import { batchConfirmReviewTasks, decideReviewTask, fetchTeacherReviewTask, fetchTeacherReviewTasks, fetchTeacherWorkspace, publishAttemptResults, type TeacherReviewTask, type TeacherReviewTaskDetail } from '../../lib/teacher-api'
import TeacherReadingAssist from '../../components/teacher/TeacherReadingAssist.vue'
import TeacherWorkbenchNav from '../../components/teacher/TeacherWorkbenchNav.vue'

const route = useRoute()
const resolvedAttempt = ref<StudentResult | null>(null)
const attemptId = ref('')
const lastAssignment = ref('')
const resultId = computed(() => lastAssignment.value || filters.assignment_id)
const canSelectAll = computed(() => tasks.value.length > 1 && tasks.value.every(t =>
  t.reason === 'auto_confirmation' && t.assignment_id === tasks.value[0].assignment_id))
function toggleAll() {
  batchTaskIds.value = batchTaskIds.value.length === tasks.value.length ? [] : tasks.value.map(t => t.id)
}
async function resumeAttempt() {
  const row = resolvedAttempt.value
  if (!row || !activeTask.value) return
  Object.assign(filters, { class_id: '', assignment_id: activeTask.value.assignment_id, subject: '', question_type: '',
    reason: row.manual_review_count ? 'needs_review' : 'auto_confirmation' })
  attemptId.value = row.attempt_id ?? ''
  activeTask.value = null
  resolvedAttempt.value = null
  detail.value = null
  await loadTasks()
}
async function applyFilters() {
  if (loading.value || saving.value) return
  attemptId.value = ''
  lastAssignment.value = ''
  activeTask.value = null
  detail.value = null
  await loadTasks()
}
const workspace = ref<{ classes: Array<{ id: string; code: string; name: string }>; assignments: Array<{ id: string; title: string }> }>({ classes: [], assignments: [] })
const tasks = ref<TeacherReviewTask[]>([])
const activeTask = ref<TeacherReviewTask | null>(null)
const detail = ref<TeacherReviewTaskDetail | null>(null)
const message = ref('')
const loading = ref(false)
const saving = ref(false)
const batchTaskIds = ref<string[]>([])
const questionTypes = ['M1', 'M2', 'E1', 'E2', 'E3', 'E4']
const filters = reactive({ class_id: '', assignment_id: '', subject: '', question_type: '', reason: '' })
const decision = reactive({ action: 'confirm', score: 0, reason: '' })
const requiresReason = computed(() => ['adjust_score', 'request_regrade', 'report_rule_problem'].includes(decision.action))
const pretty = (value: unknown) => JSON.stringify(value, null, 2)

async function csrfToken(): Promise<string> {
  const principal = await fetchCurrentPrincipal($fetch)
  if (!principal.csrf_token) throw new Error('登录会话已过期，请重新登录。')
  return principal.csrf_token
}

async function loadTasks() {
  loading.value = true
  message.value = ''
  tasks.value = []
  batchTaskIds.value = []
  try {
    const result = await fetchTeacherReviewTasks($fetch, filters)
    tasks.value = result.review_tasks.filter(t => !attemptId.value || t.attempt_id === attemptId.value)
  } catch { message.value = '暂时无法读取复核队列，请检查网络或权限。' }
  finally { loading.value = false }
}

async function selectTask(task: TeacherReviewTask) {
  activeTask.value = task
  detail.value = null
  message.value = ''
  resolvedAttempt.value = null
  decision.action = 'confirm'
  decision.reason = ''
  try {
    const next = await fetchTeacherReviewTask($fetch, task.id)
    if (activeTask.value?.id !== task.id) return
    detail.value = next
    decision.score = next.grading.score
    lastAssignment.value = task.assignment_id
    await nextTick()
    document.getElementById('review-detail')?.scrollIntoView({ block: 'start' })
  }
  catch { message.value = '暂时无法读取复核证据，任务可能已被其他教师处理。' }
}

async function submitDecision() {
  if (!activeTask.value || !detail.value) return
  if (requiresReason.value && !decision.reason) { message.value = '改分、重批和报告规则问题必须填写处理理由。'; return }
  saving.value = true
  try {
    await decideReviewTask($fetch, await csrfToken(), activeTask.value.id, {
      action: decision.action, version: detail.value.version,
      ...(decision.action === 'adjust_score' ? { score: Number(decision.score) } : {}),
      ...(requiresReason.value ? { reason: decision.reason } : {}),
    })
    const { id, assignment_id, attempt_id } = activeTask.value
    const [updated, results] = await Promise.all([
      fetchTeacherReviewTask($fetch, id),
      fetchClassResults($fetch, assignment_id).catch(() => null),
    ])
    detail.value = updated
    resolvedAttempt.value = results?.students.find(row => row.attempt_id === attempt_id) ?? null
    await loadTasks()
    if (!results) {
      message.value = '已保存复核决策。请打开成绩管理，确认整份答卷的发布状态。'
      return
    }
    message.value = decision.action === 'request_regrade' ? '已提交重批，新的复核任务已进入队列。' : '复核决策已保存。'
  } catch (error: unknown) { message.value = error instanceof Error ? error.message : '保存失败，任务可能已变更。' }
  finally { saving.value = false }
}

async function confirmBatch() {
  if (saving.value || loading.value) return
  const selected = tasks.value.filter((task) => batchTaskIds.value.includes(task.id))
  const assignmentId = selected[0]?.assignment_id
  const taskIds = selected.map(task => task.id)
  if (!assignmentId || selected.some((task) => task.assignment_id !== assignmentId)) { message.value = '批量确认只能选择同一作业的确定性答案。'; return }
  saving.value = true
  try {
    await batchConfirmReviewTasks($fetch, await csrfToken(), assignmentId, taskIds)
    lastAssignment.value = assignmentId
    activeTask.value = null
    detail.value = null
    await loadTasks()
    message.value = '确定性答案已批量确认。'
  } catch (error: unknown) { message.value = error instanceof Error ? error.message : '批量确认失败，部分任务可能已变更。' }
  finally { saving.value = false }
}

async function publishResult() {
  if (!activeTask.value || resolvedAttempt.value?.status !== 'ready_to_publish') return
  saving.value = true
  try {
    await publishAttemptResults($fetch, await csrfToken(), activeTask.value.assignment_id, activeTask.value.attempt_id)
    resolvedAttempt.value = null
    message.value = '学生成绩已发布。'
  } catch (error: unknown) { message.value = error instanceof Error ? error.message : '无法发布：该尝试可能还有未解决的复核任务。' }
  finally { saving.value = false }
}

onMounted(async () => {
  const { assignment_id, reason, attempt_id } = route.query
  if (typeof assignment_id === 'string') filters.assignment_id = assignment_id
  if (reason === 'needs_review' || reason === 'auto_confirmation') filters.reason = reason
  if (typeof attempt_id === 'string') attemptId.value = attempt_id
  try { workspace.value = await fetchTeacherWorkspace($fetch) }
  catch { message.value = '暂时无法读取教师工作台。' }
  await loadTasks()
})
</script>

<style scoped>
.prompt,.passage {white-space:pre-wrap;overflow-wrap:anywhere;margin:12px 0}
.prompt {font-size:17px;font-weight:600}
.passage {color:var(--muted)}
.evidence {display:grid;grid-template-columns:2fr 1fr;gap:14px;margin-top:15px}
.evidence>div {padding:16px;background:#f6f7fc;border-radius:10px;overflow-wrap:anywhere}
.evidence strong {font-size:18px;white-space:pre-wrap}
.notice a {font-weight:600;color:var(--accent)}
.release {margin-top:18px}
@media(min-width:1100px){
  .teacher-page form.review-filters {grid-template-columns:repeat(3,minmax(0,1fr));align-items:end}
  .teacher-page form.review-filters>button {grid-column:auto}
}
</style>
