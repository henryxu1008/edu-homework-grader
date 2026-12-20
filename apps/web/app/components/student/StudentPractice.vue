<script setup lang="ts">
import { ArrowRight, RefreshCw } from '@lucide/vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { studentSubject, type KnowledgeMastery, type PracticeItem, type PracticeLocation } from '../../lib/student-api'
import StudentMastery from './StudentMastery.vue'
import PracticeCheck from './PracticeCheck.vue'

const mastery = ref<KnowledgeMastery[]>([])
const targets = {
  objective: { name: '同知识点练习', action: '练习同知识点' },
  repeat: { name: '同题练习', action: '练习同题' },
  variant: { name: '变式题', action: '练习变式题' },
}
const items = ref<PracticeItem[]>([])
const reasons = {
  due: '该复习了',
  weak: '知识点需巩固',
  repeated: '多次出错',
  retry: '再练一次',
}
const showAll = ref(false)
const checked = ref(new Set<string>())
const round = computed<PracticeItem[]>(() => items.value
  .filter((item): item is PracticeItem & { practice_rank: number } =>
    item.practice_rank != null && Number.isInteger(item.practice_rank) && item.practice_rank >= 1
    && item.practice_rank <= 3 && !!(item.can_check || item.target))
  .sort((a, b) => a.practice_rank - b.practice_rank))
const visibleItems = computed(() => showAll.value || !round.value.length ? items.value : round.value)
const canSwitch = computed(() => items.value.some((item, index) => round.value[index] !== item))
const selfChecks = computed(() => round.value.filter(item => !item.target))
const tried = computed(() => selfChecks.value.filter(item => checked.value.has(item.item_id)).length)
const assigned = computed(() => round.value.length - selfChecks.value.length)
const active = ref<string | null>(null)
const loading = ref(false)
const failed = ref(false)
const heading = computed(() => items.value.length || failed.value ? '我的错题' : '我的学习进度')
const controller = new AbortController()

function switchList() {
  showAll.value = !showAll.value
  if (!visibleItems.value.some(item => item.item_id === active.value)) active.value = null
}

function questionLink(location: PracticeLocation) {
  return `/student/assignments/${encodeURIComponent(location.assignment_id)}?item=${encodeURIComponent(location.item_id)}`
}

async function refresh() {
  if (loading.value) return
  loading.value = true
  active.value = null
  showAll.value = false
  checked.value.clear()
  try {
    const response = await $fetch<{ items: PracticeItem[]; mastery?: KnowledgeMastery[] }>('/api/core/v1/student/practice', {
      cache: 'no-store', signal: controller.signal, retry: 0
    })
    if (!Array.isArray(response?.items)) throw new Error('Invalid practice list')
    items.value = response.items
    mastery.value = Array.isArray(response.mastery) ? response.mastery : []
    failed.value = false
  } catch {
    items.value = []
    mastery.value = []
    failed.value = true
  } finally {
    loading.value = false
  }
}

onMounted(refresh)
onBeforeUnmount(() => controller.abort())
</script>

<template>
  <section v-if="failed || items.length || mastery.length" class="practice" :aria-label="heading">
    <div class="practice-heading">
      <h2>{{ heading }}</h2>
      <button class="button secondary" type="button" :aria-label="items.length || failed ? '刷新错题' : '刷新学习进度'" :disabled="loading" @click="refresh">
        <RefreshCw :size="15" aria-hidden="true" />刷新
      </button>
    </div>
    <p v-if="failed" role="status">暂时无法读取错题，请稍后刷新。</p>
    <template v-else>
      <StudentMastery v-if="mastery.length" :records="mastery" />
      <div v-if="round.length" class="practice-heading round">
        <div>
          <h3>{{ showAll ? '错题列表' : '本轮推荐' }} · {{ visibleItems.length }} 题</h3>
          <p v-if="!showAll" role="status">
            <span v-if="selfChecks.length">本页已试做 {{ tried }} / {{ selfChecks.length }} 题，刷新后清空。</span>
            <span v-if="assigned">{{ assigned }} 题需在作业中提交。</span>
          </p>
        </div>
        <button v-if="canSwitch" type="button" class="button secondary compact" :disabled="loading" @click="switchList">
          {{ showAll ? '返回本轮推荐' : '查看错题列表（' + items.length + '）' }}
        </button>
      </div>
      <p v-if="items.length && (showAll || !round.length)">每次未得满分记为一次错题。列表最多显示 20 题。</p>
      <article v-for="(item, index) in visibleItems" :key="item.item_id" class="card">
        <div class="practice-meta">
          <span v-if="round.includes(item)" class="tag">
            推荐 {{ item.practice_rank }}<template v-if="item.practice_reason"> · {{ reasons[item.practice_reason] }}</template>
          </span>
          <span v-else-if="!round.length && index === 0 && (item.target || item.can_check)" class="tag">优先练习</span>
          <span v-if="item.review_due && item.practice_reason !== 'due'" class="tag warn">该复习了</span>
          <span v-if="checked.has(item.item_id)" class="tag neutral">已试做</span>
          <strong v-if="item.knowledge_point">{{ item.knowledge_point }}</strong>
          <span class="tag warn">错 {{ item.miss_count }} 次</span>
          <span>{{ studentSubject(item.subject) }} · {{ item.assignment_title }} · 第 {{ item.position }} 题</span>
        </div>
        <p v-if="active === item.item_id && item.reading_material" class="material">{{ item.reading_material }}</p>
        <h3>{{ item.prompt }}</h3>
        <p v-if="item.target">
          老师已布置{{ targets[item.target.kind].name }}，请在《{{ item.target.assignment_title }}》第 {{ item.target.position }} 题正式作答。
        </p>
        <div class="actions">
          <NuxtLink v-if="item.target" class="button primary" :to="questionLink(item.target)">
            {{ targets[item.target.kind].action }}<ArrowRight :size="16" aria-hidden="true" />
          </NuxtLink>
          <button
            v-else-if="item.can_check"
            class="button primary" type="button" :aria-expanded="active === item.item_id" :disabled="loading"
            @click="active = active === item.item_id ? null : item.item_id"
          >
            {{ active === item.item_id ? '收起试做' : '立即试做' }}
          </button>
          <NuxtLink class="button secondary" :to="questionLink(item)">回看原题</NuxtLink>
        </div>
        <PracticeCheck v-if="!item.target && item.can_check && active === item.item_id" :item="item"
          @checked="checked.add(item.item_id)" />
      </article>
    </template>
  </section>
</template>

<style scoped>
.practice { margin-top: 30px; }
.practice-heading, .practice-meta { display: flex; align-items: center; gap: 8px; }
.practice-heading { justify-content: space-between; margin-bottom: 6px; }
.practice-heading h2 { font-size: 18px; }
.round { flex-wrap: wrap; margin-top: 16px; }
.round h3 { font-size: 16px; }
.round p { margin-top: 4px; }
.practice > p, .round p, .practice-meta { color: #52617b; font-size: 13px; line-height: 1.7; }
.practice-meta { flex-wrap: wrap; overflow-wrap: anywhere; }
.card { margin-top: 12px; }
.card h3, .material { margin: 10px 0; white-space: pre-wrap; }
.material { padding: 14px; border-radius: 10px; background: #f6f8fc; }
.card .actions { margin-top: 14px; }
@media (max-width: 600px) {
  .practice .button { min-height: 44px; }
  .actions .button { flex: 1; padding-inline: 6px; }
}
</style>
