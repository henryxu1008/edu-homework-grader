<script setup lang="ts">
import { ArrowRight, BookOpen, CalendarClock, Calculator, Check, Inbox, RefreshCw } from '@lucide/vue'
import StudentHeader from '../../components/student/StudentHeader.vue'
import StudentPractice from '../../components/student/StudentPractice.vue'
import { fetchStudentAssignments, formatDueTime, studentAssignmentStatusLabel, studentSubject, type StudentAssignment } from '../../lib/student-api'
import { isAssignmentWritable, studentTaskAction, studentTaskGroup } from '../../lib/student-workflow'

const sections = [
  { id: 'pending', title: '待完成' },
  { id: 'correction', title: '待订正' },
  { id: 'review', title: '待复核' },
  { id: 'completed', title: '已完成' },
  { id: 'overdue', title: '已逾期' }
] as const

const loading = ref(true)
const error = ref(false)
const tasks = ref<StudentAssignment[]>([])
const filter = ref<'all' | typeof sections[number]['id']>('all')
const groups = computed(() => sections.map(section => ({
  ...section,
  tasks: tasks.value.filter(task => studentTaskGroup(task.status) === section.id)
})).filter(group => group.tasks.length))
const visible = computed(() => groups.value.filter(group => filter.value === 'all' || filter.value === group.id))
const remaining = computed(() => tasks.value.filter(task => isAssignmentWritable(task.status)).length)

async function loadAssignments() {
  error.value = false
  loading.value = true
  try {
    const response = await fetchStudentAssignments($fetch)
    tasks.value = [...response.pending, ...response.correction_required, ...response.completed]
    filter.value = 'all'
  } catch {
    error.value = true
  } finally {
    loading.value = false
  }
}
onMounted(loadAssignments)
</script>

<template>
  <div class="student-home">
    <StudentHeader />
    <main class="task-list">
      <div class="list-heading">
        <div>
          <h1>我的作业</h1>
          <p v-if="!loading && !error && tasks.length" aria-live="polite">
            <template v-if="remaining">还有 <strong>{{ remaining }}</strong> 份作业需要作答或订正</template>
            <template v-else>当前没有需要作答的作业</template>
          </p>
        </div>
        <button type="button" class="refresh" aria-label="刷新作业列表" :disabled="loading" @click="loadAssignments">
          <RefreshCw :size="15" aria-hidden="true" />刷新
        </button>
      </div>
      <div v-if="loading || error || !tasks.length" class="list-empty" role="status">
        <Inbox :size="32" aria-hidden="true" />
        <span v-if="loading">正在读取作业…</span>
        <span v-else-if="error">暂时无法读取作业，请检查网络后刷新。</span>
        <span v-else>还没有作业。老师发布后，作业会出现在这里。</span>
      </div>
      <template v-else>
        <nav v-if="groups.length > 1" aria-label="按状态筛选作业" class="filters">
          <button type="button" :aria-pressed="filter === 'all'" @click="filter = 'all'">全部 <span>{{ tasks.length }}</span></button>
          <button v-for="group in groups" :key="group.id" type="button" :aria-pressed="filter === group.id" @click="filter = group.id">
            {{ group.title }} <span>{{ group.tasks.length }}</span>
          </button>
        </nav>
        <section v-for="group in visible" :key="group.id" class="task-section" :data-group="group.id" :aria-label="group.title">
          <h2>{{ group.title }} <span>{{ group.tasks.length }}</span></h2>
          <article v-for="task in group.tasks" :key="task.id" class="task-row">
            <div class="task-subject" :class="{ english: task.subject === 'english' }">
              <BookOpen v-if="task.subject === 'english'" :size="23" aria-hidden="true" />
              <Calculator v-else :size="23" aria-hidden="true" />
            </div>
            <div class="task-copy">
              <div class="task-meta">
                <span>{{ studentSubject(task.subject) }}</span>
                <span class="task-status"><Check v-if="task.status === 'completed'" :size="13" aria-hidden="true" />{{ studentAssignmentStatusLabel(task.status) }}</span>
              </div>
              <h3>{{ task.title }}</h3>
              <p><CalendarClock :size="14" aria-hidden="true" />{{ task.status.startsWith('correction') ? '原截止时间' : '截止' }} {{ formatDueTime(task.due_at) }}</p>
            </div>
            <NuxtLink class="task-open" :class="{ actionable: isAssignmentWritable(task.status) }" :to="'/student/assignments/' + task.id">
              {{ studentTaskAction(task.status) }}<ArrowRight :size="16" aria-hidden="true" />
            </NuxtLink>
          </article>
        </section>
      </template>
      <StudentPractice v-if="!loading && !error" />
    </main>
  </div>
</template>

<style scoped>
.student-home { background: #f5f7fb; min-height: 100dvh; color: #17213a; }
.task-list { width: min(860px, 100% - 40px); margin: auto; padding: 38px 0 64px; }
.list-heading, .task-row, .task-meta, .refresh, .task-open, .task-copy p, .task-status, .filters, .filters button { display: flex; align-items: center; }
.list-heading { justify-content: space-between; gap: 12px; }
.list-heading h1 { font-size: 28px; letter-spacing: -.025em; line-height: 1.3; }
.list-heading p { margin: 7px 0 0; color: #627089; font-size: 14px; }
.list-heading strong { color: #4f46e5; font-variant-numeric: tabular-nums; }
.refresh, .task-open, .filters button { gap: 8px; border: 1px solid #dfe4ed; border-radius: 9px; color: #4c5972; background: white; cursor: pointer; min-height: 38px; padding: 0 13px; font: inherit; font-size: 14px; text-decoration: none; white-space: nowrap; font-weight: 600; }
.refresh:disabled { opacity: .5; cursor: wait; }
.filters { margin-top: 22px; gap: 7px; overflow: auto; padding: 4px; margin-inline: -4px; }
.filters button { padding-inline: 12px; border-color: transparent; background: transparent; }
.filters button[aria-pressed="true"] { background: #e6e8ff; color: #4338ca; }
.filters button span { font-size: 12px; color: inherit; }
.task-section { margin-top: 25px; --accent: #4f46e5; --wash: #eeefff; }
.task-section[data-group="correction"] { --accent: #a24c0e; --wash: #fff1dc; }
.task-section[data-group="overdue"] { --accent: #b03144; --wash: #ffedf0; }
.task-section[data-group="completed"] { --accent: #04735a; --wash: #e0f7ef; }
.task-section[data-group="review"] { --accent: #48617f; --wash: #eef2f8; }
.task-section h2 { margin: 0 0 12px; font-size: 16px; line-height: 1.5; }
.task-section h2 span { color: #68768d; margin-left: 5px; font-weight: 500; font-size: 14px; }
.list-empty, .task-row { border: 1px solid #e1e6ef; border-radius: 14px; background: white; }
.list-empty { margin-top: 28px; display: grid; justify-items: center; gap: 16px; text-align: center; padding: 64px 18px; font-size: 15px; color: #637089; }
.task-row { margin-top: 10px; gap: 18px; padding: 21px 22px; box-shadow: 0 2px 4px #17213a03; }
.task-subject { display: grid; place-items: center; flex: 0 0 48px; height: 48px; border-radius: 13px; background: #eef0ff; color: #4f46e5; }
.task-subject.english { color: #087960; background: #def6ee; }
.task-copy { min-width: 0; flex: 1; }
.task-meta { font-size: 13px; gap: 9px; color: #516079; font-weight: 600; }
.task-status { gap: 3px; font-size: 12px; line-height: 20px; padding: 0 7px; background: var(--wash); color: var(--accent); border-radius: 6px; }
.task-copy h3 { margin: 5px 0 7px; font-size: 17px; line-height: 1.45; overflow-wrap: anywhere; }
.task-copy p { margin: 0; gap: 6px; color: #61708b; font-size: 13px; }
.task-open { justify-content: center; min-height: 42px; padding-inline: 16px; color: #4338ca; }
.refresh:hover, .filters button:hover, .task-open:hover { background: #eef0ff; color: #4338ca; }
.task-open.actionable { color: white; background: #4f46e5; border-color: #4f46e5; }
.task-open.actionable:hover { background: #4338ca; }
@media (max-width: 600px) {
  .task-list { width: calc(100% - 28px); padding-top: 24px; }
  .list-heading h1 { font-size: 24px; }
  .filters { margin-top: 14px; gap: 4px; }
  .filters button { padding-inline: 9px; }
  .task-section { margin-top: 20px; }
  .task-row { gap: 12px; padding: 16px; display: grid; grid-template-columns: 38px 1fr; align-items: start; }
  .task-subject { height: 38px; border-radius: 10px; }
  .task-copy h3 { font-size: 16px; }
  .task-open { grid-column: 1 / -1; min-height: 44px; }
}
</style>
