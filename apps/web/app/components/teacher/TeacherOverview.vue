<script setup lang="ts">
import { ArrowRight, CheckCheck, ChevronRight, ClipboardCheck, ClipboardList, Clock3, FilePlus2, GraduationCap, Languages, LibraryBig, ListChecks, Plus, Sigma, Sparkles, UsersRound } from '@lucide/vue'
import type { TeacherModule } from '../../lib/teacher-workbench'
import type { TeacherAssignment } from '../../lib/teacher-api'
import { submissionRate } from '../../lib/class-results'

const props = defineProps<{
  reviewCount: number
  completionRate: number
  publishedAssignments: number
  assignments: TeacherAssignment[]
  classCount: number
  autoCount: number | null
  loading: boolean
}>()
const emit = defineEmits<{ 'open-module': [module: TeacherModule] }>()
const selectedClass = ref('')
const classes = computed(() => [...new Map(props.assignments.map(a => [a.class_id,a.class_name]))])
const recent = computed(() => props.assignments.filter(a => a.status === 'published' && (!selectedClass.value || selectedClass.value === a.class_id))
  .sort((a,b) => Date.parse(b.due_at) - Date.parse(a.due_at)).slice(0,6))
const metrics = computed(() => [
  { icon:ClipboardList, label:'已发布作业', value:props.publishedAssignments, action:'assignments', tone:'purple' },
  { icon:CheckCheck, label:'作业提交率', value:props.completionRate+'%', action:'assignments', tone:'mint' },
  { icon:ClipboardCheck, label:'待人工复核', value:props.reviewCount, action:'reviews', tone:'orange' },
  { icon:UsersRound, label:'我的班级', value:props.classCount, action:'roster', tone:'blue' },
] as const)
function due(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(value))
}
</script>
<template>
  <section aria-labelledby="teacher-workbench-title" class="overview" :aria-busy="loading">
    <header class="intro">
      <div><h1 id="teacher-workbench-title">教学工作台</h1>
        <p>{{ loading ? '正在读取班级进度…' : reviewCount ? '有 ' + reviewCount + ' 道答案需要你复核。' : '查看全班的提交进度，安排下一次练习。' }}</p>
        <div class="actions">
          <button class="button primary" type="button" @click="emit('open-module', 'assignments')"><Plus :size="18" />创建作业</button>
          <button class="button secondary" type="button" @click="emit('open-module', 'questions')"><FilePlus2 :size="17" />创建题目</button>
        </div>
      </div><img :src="'/study.webp'" alt="" width="270" height="180" />
    </header>
    <section class="stats" aria-label="教学数据概览">
      <button v-for="metric in metrics" :key="metric.label" type="button" class="teacher-panel stat" @click="emit('open-module', metric.action)">
        <i :class="metric.tone"><component :is="metric.icon" :size="21" /></i>
        <span>{{ metric.label }}<strong>{{ loading ? '—' : metric.value }}</strong></span>
      </button>
    </section>
    <div class="dashboard">
      <section class="teacher-panel progress">
        <header><h2>作业进度</h2>
          <select v-model="selectedClass" aria-label="按班级查看作业"><option value="">全部班级</option><option v-for="[id,name] in classes" :key="id" :value="id">{{ name }}</option></select>
        </header>
        <p v-if="loading" class="empty">正在读取作业…</p>
        <p v-else-if="!recent.length" class="empty">没有已发布的作业。创建作业后，可在这里跟进每个班的进度。</p>
        <NuxtLink v-for="a in recent" :key="a.id" class="work-row" :to="`/teacher/results/${a.id}`">
          <i :class="a.subject === 'english' ? 'mint' : 'purple'"><Languages v-if="a.subject === 'english'" :size="19" /><Sigma v-else :size="19" /></i>
          <div class="title"><h3>{{ a.title }}</h3><p>{{ a.class_name }} · {{ due(a.due_at) }} 截止</p></div>
          <div class="bar"><span>{{ a.submitted_count }} / {{ a.student_count }} 已交</span>
            <progress :value="submissionRate(a.student_count, a.submitted_count)" max="100" aria-label="提交率" />
          </div>
          <ChevronRight :size="17" />
        </NuxtLink>
        <button class="more" type="button" @click="emit('open-module', 'assignments')">查看全部作业 <ArrowRight :size="16" /></button>
      </section>
      <div class="side">
        <section class="teacher-panel">
          <h2>待处理事项</h2>
          <NuxtLink class="task" to="/teacher/reviews"><Clock3 :size="18" />人工复核 <b>{{ loading ? '—' : reviewCount }}</b><ChevronRight :size="16" /></NuxtLink>
          <NuxtLink class="task" to="/teacher/reviews?reason=auto_confirmation"><ListChecks :size="18" />自动评分待确认 <b>{{ autoCount ?? '—' }}</b><ChevronRight :size="16" /></NuxtLink>
          <NuxtLink class="task" to="/teacher/appeals"><GraduationCap :size="18" />学生申诉 <ChevronRight :size="16" /></NuxtLink>
        </section>
        <section class="teacher-panel">
          <h2>教学工具</h2>
          <button class="task" type="button" @click="emit('open-module', 'ai_questions')"><Sparkles :size="18" />AI 出题与审核 <ChevronRight :size="16" /></button>
          <button class="task" type="button" @click="emit('open-module', 'questions')"><LibraryBig :size="18" />管理题目 <ChevronRight :size="16" /></button>
          <button class="task" type="button" @click="emit('open-module', 'roster')"><UsersRound :size="18" />管理名册 <ChevronRight :size="16" /></button>
        </section>
      </div>
    </div>
  </section>
</template>
<style scoped>
.overview,.side {display:grid;gap:20px;min-width:0}
.intro {display:flex;align-items:center;justify-content:space-between;min-height:188px;position:relative;padding:26px 32px;overflow:hidden;background:linear-gradient(106deg,#eeefff,#e3e5ff);border-radius:18px}
.intro p {color:#505d7c;margin-top:7px;font-size:14px}
.intro img {height:94%;position:absolute;right:5%;width:32%;object-fit:contain}
.intro .actions {margin-top:20px}
.stats {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px}
.stat {display:flex;align-items:center;gap:15px;text-align:left;padding:20px}
.stat:hover,.work-row:hover {border-color:#bebdf8;color:var(--accent)}
.stat span {color:var(--muted);font-size:13px}
.stat strong {color:var(--ink);display:block;font-size:26px;line-height:1.3;margin-top:3px}
i {display:grid;width:44px;height:44px;place-items:center;border-radius:13px;flex:none}
.purple {color:var(--accent);background:#eeedff}
.mint {color:#0b866c;background:#e0f7f1}
.orange {color:#c46821;background:#fff1df}
.blue {color:#3071d5;background:#e5efff}
.dashboard {display:grid;grid-template-columns:minmax(0,2fr) minmax(250px,1fr);gap:20px;align-items:start}
.progress header {display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:6px}
.progress select {width:auto;max-width:54%;font-size:13px;min-height:34px;padding:5px 10px}
.work-row,.task,.more {display:flex;align-items:center;gap:12px;width:100%;background:transparent;border:0;padding:17px 0;font-size:14px}
.work-row {border-bottom:1px solid #ecf0f6}
.work-row i {width:38px;height:38px;border-radius:10px}
.title {flex:1;min-width:0}
.title h3 {font-size:15px}
.title p,.bar span,.empty {color:var(--muted);font-size:13px}
.title p {margin-top:4px}
.bar {width:22%;min-width:75px}
.bar progress {margin-top:5px}
.work-row>svg,.task>svg:last-child {color:#92a0b7}
.task {font-weight:550;padding:12px 0 7px;color:#40506a}
.task>svg:first-child {color:var(--accent)}
.task b {color:var(--accent);margin-left:auto}
.task>svg:nth-child(2) {margin-left:auto}
.task:hover,.more {color:var(--accent)}
.side h2 {margin-bottom:8px}
.more {justify-content:center;padding:17px 0 0;gap:6px;font-weight:600}
.empty {padding:36px 0;text-align:center}
@media(max-width:1100px){.stat{padding:16px;gap:10px}.stats{gap:10px}.stat i{width:33px;height:33px}.dashboard{grid-template-columns:1fr}.side{grid-template-columns:1fr 1fr}}
@media(max-width:840px){.stats{grid-template-columns:repeat(2,1fr)}.intro img{height:76%;right:3%}}
@media(max-width:590px){.side{grid-template-columns:1fr}.intro{padding:20px;min-height:160px}.intro img{width:28%;top:4%;height:54%}.intro p{max-width:68%;font-size:13px}.intro .button{padding-inline:12px}.dashboard,.side,.overview{gap:14px}.stat{padding:12px}.stat strong{font-size:22px}.stat span{font-size:12px}.work-row{gap:8px}.work-row i{display:none}.title p{font-size:12px}.bar{min-width:68px}.bar span{font-size:12px}}
</style>
