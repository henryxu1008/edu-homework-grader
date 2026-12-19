<template>
  <div class="student-detail">
    <StudentHeader />
    <main class="study-page">
      <NuxtLink class="list-return" to="/student"><ArrowLeft :size="16" aria-hidden="true" />作业列表</NuxtLink>
      <p v-if="!detail" role="status" class="study-panel">{{ message || '正在读取作业…' }}</p>
      <template v-else>
        <div class="study-heading">
          <h1>{{ detail.title }}</h1>
          <div class="study-meta">
            <span v-if="detail.subject">{{ studentSubject(detail.subject) }}</span>
            <span>共 {{ detail.items.length }} 题</span>
            <span v-if="detail.due_at">{{ isCorrection ? '原截止时间' : '截止' }} {{ formatDueTime(detail.due_at) }}</span>
            <span class="study-status">{{ statusLabel }}</span>
          </div>
        </div>
        <p v-if="message" role="status" class="study-notice">{{ message }}</p>
        <div class="study-columns">
          <aside class="navigator study-panel">
            <div class="nav-title">
              <strong><LayoutGrid :size="16" aria-hidden="true" />答题卡</strong>
              <span>{{ writable ? '已答 ' + (detail.items.length - unanswered) : '第 ' + (current + 1) + ' 题' }} / {{ detail.items.length }}</span>
            </div>
            <progress v-if="writable && detail.items.length" :value="detail.items.length - unanswered" :max="detail.items.length" aria-label="作答进度" />
            <nav aria-label="选择题号" class="item-links">
              <button
                v-for="(item, index) in detail.items"
                :key="item.id"
                :aria-label="'第 ' + item.position + ' 题，' + (requiresEdit.has(item.id) ? '需修改' : isAnswered(item) ? '已答' : '未答')"
                :aria-current="current === index ? 'step' : undefined"
                :class="{ answered: isAnswered(item), invalid: requiresEdit.has(item.id) }"
                type="button"
                @click="selectItem(index)"
              >
                {{ item.position }}
                <span v-if="isMissed(item.id)" class="missed-dot" />
              </button>
            </nav>
            <span v-if="grades && detail.status === 'completed' && grades.total !== grades.maximum" class="missed-label">橙点标记未得满分的题目</span>
            <button v-if="writable && requiresEdit.size" type="button" class="next-blank validation-link" @click="selectItem(detail.items.findIndex(item => requiresEdit.has(item.id)))">
              {{ requiresEdit.size }} 题需要修改后重新同步<ArrowRight :size="14" aria-hidden="true" />
            </button>
            <button v-if="writable && unanswered" type="button" class="next-blank" @click="selectItem(detail.items.findIndex(item => !isAnswered(item)))">
              还有 {{ unanswered }} 题未作答<ArrowRight :size="14" aria-hidden="true" />
            </button>
          </aside>

          <div class="study-work">
            <div v-if="detail.status === 'overdue' || detail.status === 'submitted_pending_review' || detail.status === 'correction_pending_review'" class="study-notice" role="status">
              <Clock3 :size="18" aria-hidden="true" />
              {{ detail.status === 'overdue' ? '已过截止时间，当前仅可查看。' : '作答已提交，等待教师复核并发布成绩。' }}
            </div>
            <section v-if="grades" aria-label="已发布反馈" class="study-panel grades">
              <div class="grade-heading">
                <span><CircleCheck :size="18" aria-hidden="true" />{{ gradeTitle }}</span>
                <span class="grade-score"><strong>{{ grades.total }}</strong> / {{ grades.maximum }} 分</span>
              </div>
              <div class="grade-items">
                <button v-for="(item, index) in detail.items" :key="item.id" type="button" :class="{ active: current === index }" @click="selectItem(index)">
                  第 {{ item.position }} 题 <b>{{ itemScore(item.id) }}</b>
                </button>
              </div>
              <p v-for="(entry, index) in feedback" :key="index" class="teacher-note">第 {{ currentItem?.position }} 题 · {{ entry }}</p>
            </section>

            <section v-if="currentItem" ref="questionPanel" class="study-panel item-card" aria-labelledby="question-text">
              <div class="item-heading">
                <span class="item-number">第 {{ currentItem.position }} 题</span>
                <span v-if="currentGrade">{{ writable ? '上次本题得分' : '本题得分' }} · {{ itemScore(currentItem.id) }}</span>
              </div>
              <div v-if="currentItem.reading_material" class="reading-material" style="white-space: pre-wrap">{{ currentItem.reading_material }}</div>
              <h2 id="question-text">{{ currentItem.prompt }}</h2>
              <div class="answer-caption">{{ isCorrection ? '我的订正' : '我的作答' }}</div>
              <MathAnswerField
                v-if="currentItem.input?.kind === 'mathjson-v1'"
                :key="currentItem.id"
                :model-value="mathAnswer"
                :disabled="!editable"
                @update:model-value="saveMathDraft"
              />
              <textarea
                v-else
                :key="currentItem.id"
                :value="answer"
                class="student-text"
                rows="5"
                aria-label="答案"
                :placeholder="writable ? '在这里输入你的答案' : '未作答'"
                :disabled="!editable"
                @input="saveDraft"
              />
              <div class="sync-info" :class="{ warning: conflict || writesBlocked || retryExhausted || !online }" role="status">
                <CloudOff v-if="writable && !online" :size="16" aria-hidden="true" />
                <CloudCheck v-else-if="writable" :size="16" aria-hidden="true" />
                <CircleCheck v-else :size="16" aria-hidden="true" />
                <span>同步状态：{{ syncStatus }}</span>
              </div>
              <div v-if="conflict" class="resolve">
                <button class="study-action" data-testid="use-server-answer" type="button" @click="useServerAnswer">采用服务器答案</button>
                <button class="study-action" data-testid="keep-local-answer" type="button" @click="keepLocalAnswer">保留我的答案</button>
              </div>
              <button v-if="retryExhausted" class="study-action" data-testid="retry-sync" type="button" @click="retrySync">重新同步</button>
            </section>
            <div class="study-controls">
              <button class="study-action" type="button" :disabled="current === 0" @click="selectItem(previousQuestionIndex(current))"><ChevronLeft :size="16" aria-hidden="true" />上一题</button>
              <button class="study-action" type="button" :disabled="current >= detail.items.length - 1" @click="selectItem(nextQuestionIndex(current, detail.items.length))">下一题<ChevronRight :size="16" aria-hidden="true" /></button>
              <button v-if="writable" class="study-action primary-action" type="button" :disabled="!ready" @click="submit">
                {{ submitting ? '正在提交…' : isCorrection ? '提交订正' : '提交作业' }}<Send :size="15" aria-hidden="true" />
              </button>
            </div>
            <section v-if="grades && detail.status === 'completed'" class="study-panel appeal-area" aria-label="成绩申诉">
              <p v-if="appealSubmitted || detail.has_open_appeal" role="status">申诉已提交，教师会查看评分证据后处理。</p>
              <form v-else @submit.prevent="submitAppeal">
                <h2>对成绩有疑问？</h2>
                <label for="appeal">申诉理由</label>
                <textarea id="appeal" v-model.trim="appealReason" class="student-text" aria-label="申诉理由" required maxlength="2000" rows="2" placeholder="写下题号和希望老师复核的内容" />
                <button class="study-action" type="submit" :disabled="appealing || !appealReason">{{ appealing ? '正在提交…' : '提交申诉' }}</button>
              </form>
              <p v-if="appealError" role="alert">{{ appealError }}</p>
            </section>
          </div>
        </div>
      </template>
    </main>
  </div>
</template>

<script setup lang="ts">
import { canSubmitAttempt, flushAttempt, getDraft, getSubmissionKey, queueAnswer, requeueConflictWithLocal, resolveConflictWithServer, type DraftRecord } from '../../../lib/drafts'
import { classifyStudentSaveError, retryDelayMs, studentSyncMessage, type StudentSyncOutcome } from '../../../lib/student-sync'
import { fetchCurrentPrincipal, formatDueTime, formatPoints, publishedFeedback, studentAssignmentStatusLabel, studentGradeSummary, studentSubject, type CurrentPrincipal, type StudentAssignmentDetail } from '../../../lib/student-api'
import { editorStateForItem, getUnansweredCount, isAnswered, isAssignmentWritable, nextQuestionIndex, previousQuestionIndex } from '../../../lib/student-workflow'
import type { MathAnswer } from '../../../lib/math-answer'
import { ArrowLeft, ArrowRight, ChevronLeft, ChevronRight, CircleCheck, Clock3, CloudCheck, CloudOff, LayoutGrid, Send } from '@lucide/vue'
import { nextTick, toRaw } from 'vue'
import StudentHeader from '../../../components/student/StudentHeader.vue'

const route = useRoute()
const detail = ref<StudentAssignmentDetail | null>(null)
const principal = ref<CurrentPrincipal | null>(null)
const current = ref(0)
const answer = ref('')
const mathAnswer = ref<MathAnswer | null>(null)
const syncStatus = ref('等待作答')
const submitting = ref(false)
const appealing = ref(false)
const appealError = ref('')
const questionPanel = ref<HTMLElement | null>(null)
const message = ref('')
const appealReason = ref('')
const appealSubmitted = ref(false)
const online = ref(typeof window !== 'undefined' ? navigator.onLine : false)
const writesBlocked = ref(false)
const conflict = ref<DraftRecord | null>(null)
const retryExhausted = ref(false)
const requiresEdit = ref(new Set<string>())
const canSubmit = ref(false)

const currentItem = computed(() => detail.value?.items[current.value])
const writable = computed(() => isAssignmentWritable(detail.value?.status) && detail.value?.attempt.status !== 'submitted')
const editable = computed(() => writable.value && !submitting.value && !writesBlocked.value && !conflict.value)
const isCorrection = computed(() => (detail.value?.attempt.attempt_number ?? 1) > 1)
const unanswered = computed(() => detail.value ? getUnansweredCount(detail.value.items) : 0)
const ready = computed(() => editable.value && online.value && !unanswered.value && canSubmit.value)
const grades = computed(() => studentGradeSummary(detail.value?.grading))
const currentGrade = computed(() => currentItem.value && grades.value?.byItem.get(currentItem.value.id))
const feedback = computed(() => currentGrade.value ? publishedFeedback({ grading: [currentGrade.value] }) : [])
const gradeTitle = computed(() => detail.value?.status !== 'completed'
  ? '上次成绩' : isCorrection.value ? '订正成绩' : '作业成绩')
const statusLabel = computed(() => {
  if (detail.value?.status === 'completed') return isCorrection.value ? '订正已完成' : '成绩已发布'
  return studentAssignmentStatusLabel(detail.value?.status ?? '')
})

function itemScore(id: string) {
  const grade = grades.value?.byItem.get(id)
  return grade ? `${formatPoints(grade.score)} / ${formatPoints(grade.max_score)} 分` : '—'
}

function isMissed(id: string) {
  const grade = grades.value?.byItem.get(id)
  return detail.value?.status === 'completed' && grade && grade.score < grade.max_score
}

async function selectItem(index: number) {
  if (!detail.value?.items[index]) return
  current.value = index
  await nextTick()
  const nav = document.querySelector<HTMLElement>('.item-links [aria-current="step"]')
  nav?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  if (questionPanel.value && questionPanel.value.getBoundingClientRect().top < 0) {
    questionPanel.value.scrollIntoView?.({ block: 'start' })
  }
}

let syncInProgress: Promise<void> | null = null
let syncAgain = false
let retryTimer: ReturnType<typeof setTimeout> | null = null
let retryAttempt = 0
let abortController: AbortController | null = null
let sessionRefreshAttempted = false
let mounted = false

function loadCurrentItemEditor() {
  const state = editorStateForItem(currentItem.value)
  answer.value = state.text
  mathAnswer.value = state.mathAnswer as MathAnswer | null
}

function readOnlyStatus() {
  if (detail.value?.status === 'overdue') return '已逾期，仅可查看'
  if (detail.value?.status === 'completed') return isCorrection.value ? '订正成绩已发布' : '成绩已发布'
  return isCorrection.value ? '订正已提交，等待教师复核' : '已提交'
}

async function restoreAnswers() {
  const assignment = detail.value
  const user = principal.value
  if (!assignment || !user) return
  if (!writable.value) {
    syncStatus.value = readOnlyStatus()
    return
  }
  const initialAnswers = assignment.items.map(item => item.answer)
  const drafts = await Promise.all(assignment.items.map(item =>
    getDraft(user.tenant_id, user.id, assignment.attempt.id, item.id)
  ))
  if (!mounted || !writable.value) return
  for (const [index, draft] of drafts.entries()) {
    const item = assignment.items[index]
    // The server owns submitted answers and newer synced versions.
    if (!draft || draft.status === 'synced' || !item || item.answer !== initialAnswers[index]) continue
    item.answer = draft.answer
    if (['validation_error', 'session_expired', 'processing_blocked'].includes(draft.status)) {
      requiresEdit.value.add(item.id)
    }
    if (draft.status === 'conflict' && !conflict.value) {
      conflict.value = draft
      current.value = index
    }
  }
  loadCurrentItemEditor()
  await refreshSubmit()
  if (conflict.value) syncStatus.value = '答案已在其他位置更新，请选择保留的版本。'
  else if (drafts.some(draft => draft?.status === 'validation_error')) syncStatus.value = '答案格式需要修改后再同步。'
  else if (drafts.some(draft => draft?.status === 'processing_blocked' || draft?.status === 'session_expired')) syncStatus.value = '请检查并重新输入未同步的答案。'
  else if (!canSubmit.value) {
    syncStatus.value = '已保存到本机，等待同步'
    await sync()
  } else if (assignment.items.some(isAnswered)) syncStatus.value = '已同步。'
}

function stopSyncWork() {
  if (retryTimer !== null) clearTimeout(retryTimer)
  retryTimer = null
  abortController?.abort()
  abortController = null
}

function startSaveRequest(): AbortSignal {
  abortController?.abort()
  abortController = new AbortController()
  return abortController.signal
}

async function saveAnswer(record: DraftRecord, csrfToken: string): Promise<{ version: number }> {
  return $fetch<{ version: number }>(
    `/api/core/v1/student/attempts/${record.attemptId}/answers/${record.itemId}`,
    {
      method: 'PUT',
      headers: { 'X-CSRF-Token': csrfToken },
      body: { answer: record.answer, version: record.version },
      signal: startSaveRequest()
    }
  )
}

async function redirectToLogin() {
  const fullPath = typeof route.fullPath === 'string'
    ? route.fullPath
    : `/student/assignments/${route.params.assignmentId}`
  await navigateTo(`/api/auth/login?returnTo=${encodeURIComponent(fullPath)}`, { external: true })
}

async function refreshSessionAndRetry(record: DraftRecord): Promise<StudentSyncOutcome> {
  if (sessionRefreshAttempted) return { kind: 'session_expired' }
  sessionRefreshAttempted = true
  try {
    const renewed = await fetchCurrentPrincipal($fetch)
    if (!renewed.csrf_token) throw new Error('missing csrf token')
    principal.value = renewed
    const saved = await saveAnswer(record, renewed.csrf_token)
    return { kind: 'saved', version: saved.version }
  } catch {
    await redirectToLogin()
    return { kind: 'session_expired' }
  }
}

function scheduleRetry(outcome: Extract<StudentSyncOutcome, { kind: 'rate_limited' | 'server_error' }>) {
  const delay = retryDelayMs(++retryAttempt, outcome.retryAfterMs)
  if (delay === null) {
    retryExhausted.value = true
    syncStatus.value = '自动重试已停止，请手动重试。'
    return
  }
  if (retryTimer !== null) clearTimeout(retryTimer)
  retryTimer = setTimeout(() => {
    retryTimer = null
    void sync()
  }, delay)
}

async function sync() {
  if (retryTimer !== null) return
  if (syncInProgress) {
    syncAgain = true
    return syncInProgress
  }
  syncInProgress = drainQueue()
  try {
    await syncInProgress
  } finally {
    syncInProgress = null
  }
}

async function drainQueue() {
  do {
    syncAgain = false
    await syncOnce()
  } while (syncAgain && !retryExhausted.value && retryTimer === null)
}

async function syncOnce() {
  if (!mounted || !writable.value || !detail.value || !online.value || !principal.value?.csrf_token || writesBlocked.value || conflict.value) return
  let outcome: StudentSyncOutcome | null = null
  let conflicting: DraftRecord | null = null
  await flushAttempt(detail.value.attempt.id, {
    saveAnswer: async (record) => {
      try {
        const saved = await saveAnswer(record, principal.value!.csrf_token!)
        outcome = { kind: 'saved', version: saved.version }
      } catch (error: unknown) {
        outcome = classifyStudentSaveError(error)
        if (outcome.kind === 'session_expired') outcome = await refreshSessionAndRetry(record)
        if (outcome.kind === 'validation_error') requiresEdit.value.add(record.itemId)
        if (outcome.kind === 'conflict') {
          conflicting = { ...record, status: 'conflict', serverAnswer: outcome.current.answer, serverVersion: outcome.current.version }
        }
      }
      return outcome!
    }
  }, {
    onSaved: (record, version) => {
      requiresEdit.value.delete(record.itemId)
      const item = detail.value?.items.find((candidate) => candidate.id === record.itemId)
      if (item) item.version = version
    }
  })
  if (!mounted) return
  await refreshSubmit()
  if (!outcome) return
  const result = outcome as StudentSyncOutcome
  syncStatus.value = studentSyncMessage(result)
  writesBlocked.value = result.kind === 'processing_blocked' || result.kind === 'session_expired'
  if (conflicting) {
    const record = conflicting as DraftRecord
    conflict.value = await getDraft(record.tenantId, record.userId, record.attemptId, record.itemId) ?? record
    const index = detail.value.items.findIndex(item => item.id === record.itemId)
    if (index >= 0) current.value = index
    syncStatus.value = '答案已在其他位置更新，请选择保留的版本。'
  }
  if (result.kind === 'saved') {
    if (!canSubmit.value) syncStatus.value = '仍有未同步的答案，请检查答题卡。'
    retryAttempt = 0
    retryExhausted.value = false
  }
  if (result.kind === 'rate_limited' || result.kind === 'server_error') scheduleRetry(result)
}

async function useServerAnswer() {
  if (!conflict.value) return
  const record = toRaw(conflict.value)
  await resolveConflictWithServer(record)
  const item = detail.value?.items.find(candidate => candidate.id === record.itemId)
  if (item && record.serverAnswer && record.serverVersion !== undefined) {
    requiresEdit.value.delete(item.id)
    item.answer = record.serverAnswer
    item.version = record.serverVersion
    loadCurrentItemEditor()
  }
  conflict.value = null
  syncStatus.value = '已采用服务器答案。'
  await sync()
}

async function keepLocalAnswer() {
  if (!conflict.value) return
  await requeueConflictWithLocal(toRaw(conflict.value))
  conflict.value = null
  syncStatus.value = '已保留本机答案，等待同步。'
  await sync()
}

async function retrySync() {
  retryAttempt = 0
  retryExhausted.value = false
  await sync()
}

async function refreshSubmit() {
  canSubmit.value = detail.value ? await canSubmitAttempt(detail.value.attempt.id) : false
}

async function saveDraft(event: Event) {
  answer.value = (event.target as HTMLTextAreaElement).value
  await persistAnswer({ format: 'text-v1', text: answer.value })
}

async function saveMathDraft(value: MathAnswer | null) {
  mathAnswer.value = value
  if (!value) {
    if (editable.value && currentItem.value) currentItem.value.answer = null
    syncStatus.value = '公式尚不完整，未保存'
    return
  }
  await persistAnswer(value)
}

async function persistAnswer(value: Record<string, unknown>) {
  if (!editable.value || !detail.value || !currentItem.value || !principal.value) return
  const item = currentItem.value
  item.answer = value
  canSubmit.value = false
  try {
    await queueAnswer({
      tenantId: principal.value.tenant_id, userId: principal.value.id,
      attemptId: detail.value.attempt.id, itemId: item.id, answer: value, version: item.version
    })
    syncStatus.value = '已保存到本机，等待同步'
    await sync()
  } catch {
    syncStatus.value = '保存失败，请检查浏览器存储后再试。'
  }
}

async function submit() {
  if (!ready.value || !detail.value || !principal.value?.csrf_token) return
  submitting.value = true
  message.value = ''
  try {
    await sync()
    if (!await canSubmitAttempt(detail.value.attempt.id)) return
    const key = await getSubmissionKey(detail.value.attempt.id)
    const endpoint = isCorrection.value
      ? `/api/core/v1/student/attempts/${detail.value.attempt.id}/submit`
      : `/api/core/v1/student/assignments/${detail.value.id}/submit`
    await $fetch(endpoint, { method: 'POST', headers: { 'Idempotency-Key': key, 'X-CSRF-Token': principal.value.csrf_token } })
    detail.value.attempt.status = 'submitted'
    detail.value.status = isCorrection.value ? 'correction_pending_review' : 'submitted_pending_review'
    canSubmit.value = false
    syncStatus.value = readOnlyStatus()
  } catch {
    message.value = '未能确认提交结果，请检查网络后重试。'
  } finally {
    submitting.value = false
  }
}

async function submitAppeal() {
  if (!detail.value || !principal.value?.csrf_token || !appealReason.value || appealing.value) return
  appealing.value = true
  appealError.value = ''
  try {
    await $fetch(`/api/core/v1/student/attempts/${detail.value.attempt.id}/appeals`, { method: 'POST', headers: { 'X-CSRF-Token': principal.value.csrf_token }, body: { reason: appealReason.value } })
    appealSubmitted.value = true
  } catch {
    appealError.value = '暂时无法提交申诉，请稍后重试。'
  } finally {
    appealing.value = false
  }
}

function onOnline() { online.value = true; void sync() }
function onOffline() { online.value = false; if (writable.value) syncStatus.value = '网络不可用，答案已保存在本机。' }
function onVisibilityChange() { if (document.visibilityState === 'hidden') void sync() }

watch(currentItem, loadCurrentItemEditor)
onMounted(async () => {
  abortController = new AbortController()
  mounted = true
  try {
    const [identity, assignment] = await Promise.all([fetchCurrentPrincipal($fetch), $fetch<StudentAssignmentDetail>(`/api/core/v1/student/assignments/${route.params.assignmentId}`)])
    if (!mounted) return
    principal.value = identity
    detail.value = assignment
    // Select only within this assignment. Restored conflicts must still take priority.
    const requestedItem = route.query?.item
    if (typeof requestedItem === 'string') {
      const index = assignment.items.findIndex(item => item.id === requestedItem)
      if (index >= 0) current.value = index
    }
    loadCurrentItemEditor()
    await restoreAnswers()
    if (!mounted) return
    window.addEventListener('online', onOnline)
    window.addEventListener('offline', onOffline)
    window.addEventListener('visibilitychange', onVisibilityChange)
  } catch {
    message.value = '暂时无法读取作业。'
  }
})
onBeforeUnmount(() => {
  mounted = false
  stopSyncWork()
  window.removeEventListener('online', onOnline)
  window.removeEventListener('offline', onOffline)
  window.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>

<style scoped>
.student-detail { color: #17213a; min-height: 100dvh; background: #f5f7fb; }
.study-page { width: min(1060px, 100% - 40px); margin: auto; padding: 22px 0 60px; }
.list-return, .study-meta, .study-notice, .study-action, .study-controls, .resolve, .next-blank, .nav-title, .nav-title strong, .grade-heading, .grade-heading > span, .item-heading, .sync-info { display: flex; align-items: center; gap: 7px; }
.list-return { width: fit-content; min-height: 36px; color: #52617b; text-decoration: none; font-size: 14px; }
.list-return:hover { color: #4f46e5; }
.study-heading { margin: 12px 0 24px; }
.study-heading h1 { line-height: 1.35; font-size: clamp(22px, 3vw, 28px); letter-spacing: -.025em; overflow-wrap: anywhere; }
.study-meta { margin-top: 9px; gap: 10px 16px; color: #5e6e88; font-size: 13px; flex-wrap: wrap; }
.study-status, .item-number { border-radius: 6px; background: #eaeaff; color: #4338ca; font-weight: 600; font-size: 13px; padding: 4px 9px; }
.study-columns { display: grid; grid-template-columns: 246px minmax(0, 1fr); gap: 22px; align-items: start; }
.study-work { min-width: 0; display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; }
.study-panel { border: 1px solid #e0e6f0; border-radius: 14px; background: white; padding: 22px; box-shadow: 0 2px 4px #17213a03; }
.study-notice { background: #e9eeff; border-radius: 10px; padding: 13px 16px; font-size: 14px; line-height: 1.55; color: #394979; }
.study-notice svg, .sync-info svg { flex-shrink: 0; }
.navigator { position: sticky; top: 18px; padding: 20px; }
.nav-title, .grade-heading, .item-heading { justify-content: space-between; }
.nav-title strong { font-weight: 650; font-size: 15px; }
.nav-title span, .item-heading { font-size: 13px; color: #576780; }
.navigator progress { width: 100%; display: block; height: 6px; margin: 14px 0 0; border: none; border-radius: 99px; overflow: hidden; background: #edf0f7; color: #4f46e5; }
.navigator progress::-webkit-progress-bar { background: #edf0f7; }
.navigator progress::-webkit-progress-value { background: #4f46e5; border-radius: 99px; }
.navigator progress::-moz-progress-bar { background: #4f46e5; }
.item-links { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 9px; margin: 14px -3px 0; padding: 3px; max-height: 48vh; overflow: auto; }
.item-links button, .grade-items button, .study-action, .next-blank { color: #485875; cursor: pointer; background: white; font: inherit; font-size: 14px; font-weight: 600; border-radius: 9px; border: 1px solid #dce2ec; padding: 0 15px; line-height: 1.4; min-height: 42px; }
.item-links button { padding: 0; position: relative; font-variant-numeric: tabular-nums; }
.item-links .answered { background: #edeeff; color: #4338ca; border-color: #dedffd; }
.item-links button[aria-current] { background: #4f46e5; color: white; border-color: #4f46e5; }
.missed-dot { width: 7px; height: 7px; position: absolute; top: 4px; right: 4px; background: #f59038; border-radius: 50%; }
.missed-label { display: block; margin-top: 12px; color: #6d5b4f; font-size: 12px; }
.next-blank { margin-top: 10px; min-height: 32px; font-size: 13px; padding: 0; border: 0; color: #4338ca; }
.item-links button.invalid, .validation-link { color: #a13336; }
.item-links button.invalid { background: #ffedef; border-color: #e7a9aa; }
.item-links button.invalid[aria-current] { box-shadow: 0 0 0 2px #a13336; }
.study-action { justify-content: center; white-space: nowrap; }
.study-action:disabled { opacity: .5; cursor: not-allowed; }
.study-action:enabled:hover, .item-links button:hover, .grade-items button:hover { border-color: #817bf2; color: #4338ca; background: #f3f3ff; }
.study-action.primary-action { color: white; background: #4f46e5; border-color: #4f46e5; margin-left: auto; }
.study-action.primary-action:enabled:hover { background: #4338ca; color: white; }
.grade-heading { font-size: 15px; color: #07715e; font-weight: 600; flex-wrap: wrap; }
.grade-score { color: #52617b; font-size: 14px; }
.grade-score strong { font-size: 26px; color: #17213a; line-height: 1.2; }
.grade-items { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 16px; }
.grade-items button { font-size: 13px; padding-inline: 12px; font-weight: 450; min-height: 38px; }
.grade-items b { margin-left: 4px; }
.grade-items .active { background: #eeefff; border-color: #bfc1ff; color: #4338ca; }
.teacher-note { color: #344266; font-size: 14px; line-height: 1.7; margin: 14px 0 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.item-card { padding: clamp(20px, 3vw, 30px); scroll-margin-top: 12px; }
.reading-material { margin-top: 19px; color: #33415b; font-size: 16px; line-height: 1.85; background: #f6f8fc; padding: 16px; border-radius: 10px; overflow-wrap: anywhere; }
.item-card h2 { margin: 18px 0 26px; font-size: clamp(18px, 2vw, 21px); line-height: 1.65; font-weight: 600; white-space: pre-wrap; overflow-wrap: anywhere; }
.answer-caption, .appeal-area label { display: block; font-size: 14px; font-weight: 600; line-height: 1.6; margin-bottom: 8px; }
.student-text { display: block; width: 100%; min-height: 88px; resize: vertical; border: 1px solid #cfd7e5; border-radius: 10px; padding: 12px 14px; font: inherit; font-size: 16px; line-height: 1.65; color: #17213a; background: #fff; }
.student-text:focus { outline: 3px solid #e5e7ff; border-color: #665fee; }
.student-text:disabled { background: #f8f9fd; opacity: 1; color: #37445e; -webkit-text-fill-color: currentColor; }
.item-card :deep(.math-answer-field) { overflow: auto; }
.item-card :deep(.math-answer-field math-field) { border-color: #cfd7e5; padding: 15px; min-height: 76px; border-radius: 10px; }
.item-card :deep(.notice) { background: transparent; color: #687891; padding: 0; margin-top: 10px; font-size: 13px; }
.sync-info { margin-top: 13px; font-size: 13px; color: #566580; line-height: 1.6; }
.sync-info.warning { color: #955016; }
.resolve { margin-top: 12px; flex-wrap: wrap; }
.study-controls { gap: 10px; }
.appeal-area { color: #485875; font-size: 14px; }
.appeal-area h2 { margin: 0 0 14px; font-size: 16px; color: #17213a; }
.appeal-area p { margin: 0; }
.appeal-area form button { margin: 12px 0 0 auto; }
@media (max-width: 760px) {
  .study-page { width: calc(100% - 28px); padding: 10px 0 18px; }
  .study-heading { margin: 6px 0 16px; }
  .study-meta { gap: 6px 10px; }
  .study-panel { padding: 16px; }
  .study-columns { grid-template-columns: minmax(0, 1fr); gap: 12px; }
  .study-work { gap: 12px; }
  .navigator { position: static; padding: 13px 16px; }
  .item-links { display: flex; overflow-x: auto; margin-top: 10px; }
  .item-links button { min-width: 42px; }
  .navigator progress { margin-top: 10px; }
  .next-blank { margin-top: 4px; min-height: 28px; }
  .study-controls { position: sticky; bottom: 0; z-index: 1; margin: 0 -14px; padding: 10px 14px max(10px, env(safe-area-inset-bottom)); border-top: 1px solid #dfe4ee; background: white; gap: 7px; }
  .study-controls .study-action { min-height: 44px; flex: 1; padding-inline: 6px; gap: 4px; }
  .study-controls .primary-action { flex: 1.35; }
  .item-card h2 { margin: 12px 0 18px; }
  .student-text { max-height: 30vh; }
}
</style>
