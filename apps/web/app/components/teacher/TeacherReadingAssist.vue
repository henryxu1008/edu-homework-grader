<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { AlertTriangle, BookOpenCheck } from '@lucide/vue'
import { fetchCurrentPrincipal, formatPoints } from '../../lib/student-api'
import { fetchReadingAssistance, type ReadingAssistance, type ReadingAssistancePoint } from '../../lib/teacher-api'

const props = defineProps<{ taskId: string; version: number; disabled: boolean }>()
const result = ref<ReadingAssistance | null>(null)
const state = ref<'idle' | 'loading' | 'error' | 'stale'>('idle')
let pending: AbortController | undefined

const risks: Record<string, string> = {
  entity: '核对人物、物品或地点',
  relation: '核对方向、先后或因果关系',
  quantity: '核对数量和单位',
  negation: '核对否定词和肯定、否定含义',
  ownership: '核对人物或时段与事实的对应关系',
  uncertain: '表述存在歧义，请结合上下文判断',
  insufficient: '证据不足，请人工判断',
}
const support: Record<string, string> = {
  phrase: '与原文证据一致',
  alternative: '符合预设的同义表达',
  supported_paraphrase: '措辞有变化，关键信息一致',
  cause_phrase: '原因与原文证据一致',
  supported_entailment: '模型认为含义相近，请核对细节',
}

function needsCheck(point: ReadingAssistancePoint) {
  return point.risks.length > 0 || !Object.hasOwn(support, point.reason) || point.score === null
}

const suggestion = computed(() => {
  const data = result.value
  if (!data || data.suggested_score === null || data.points.some(needsCheck)) return null
  const sum = data.points.reduce((n, p) => n + (p.score ?? 0), 0)
  return data.suggested_score === sum && sum <= data.max_score ? sum : null
})

function reset() {
  pending?.abort()
  pending = undefined
  result.value = null
  state.value = 'idle'
}
watch(() => [props.taskId, props.version], reset)
onBeforeUnmount(reset)

async function analyse() {
  if (props.disabled || pending || state.value === 'stale') return
  const { taskId, version } = props
  const controller = new AbortController()
  pending = controller
  state.value = 'loading'
  try {
    const principal = await fetchCurrentPrincipal($fetch)
    if (controller.signal.aborted) return
    if (!principal?.csrf_token) throw new Error('Session unavailable')
    const data = await fetchReadingAssistance($fetch, principal.csrf_token, taskId, version, controller.signal)
    if (controller.signal.aborted) return
    if (data.task_id !== taskId || data.version !== version) {
      state.value = 'stale'
      return
    }
    if (data.requires_review !== true || data.model !== 'cross-encoder/nli-deberta-v3-small'
      || data.max_score !== 1 || !Array.isArray(data.points) || ![1, 2].includes(data.points.length)
      || data.points.some(p => !Array.isArray(p.risks) || typeof p.evidence !== 'string'
        || typeof p.subject !== 'string' || p.max_score !== 1 / data.points.length
        || (p.score !== null && p.score !== p.max_score))) {
      throw new Error('Invalid reading evidence')
    }
    result.value = data
    state.value = 'idle'
  } catch (error) {
    if (controller.signal.aborted) return
    const failure = error as { statusCode?: number; status?: number; response?: { status?: number } }
    const status = failure?.statusCode ?? failure?.status ?? failure?.response?.status
    state.value = status === 409 ? 'stale' : 'error'
  } finally {
    if (pending === controller) pending = undefined
  }
}
</script>

<template>
  <section class="assist" aria-label="阅读复核辅助" :aria-busy="state === 'loading'">
    <div class="heading">
      <h3><BookOpenCheck :size="18" aria-hidden="true" />阅读复核辅助</h3>
      <button
        v-if="!result && state !== 'stale'" class="button secondary compact" type="button"
        :disabled="disabled || state === 'loading'" @click="analyse"
      >{{ state === 'loading' ? '分析中…' : state === 'error' ? '重试分析' : '分析阅读答案' }}</button>
      <strong v-if="suggestion !== null" class="score">建议 {{ formatPoints(suggestion) }} / 1 分</strong>
      <span v-else-if="result" class="tag warn">需核对，暂不建议分数</span>
    </div>
    <p v-if="state === 'error'" role="status" class="alert">暂时无法分析。可直接对照原文和评分规则人工复核。</p>
    <p v-else-if="state === 'stale'" role="status" class="alert">任务已更新，请重新打开「查看证据」核对最新答案。</p>
    <ol v-else-if="result" aria-live="polite">
      <li v-for="(point, index) in result.points" :key="point.code">
        <div class="heading">
          <strong>得分点 {{ index + 1 }}<template v-if="point.subject"> · {{ point.subject }}</template></strong>
          <span v-if="!needsCheck(point) && point.score !== null">{{ formatPoints(point.score) }} / {{ formatPoints(point.max_score) }} 分</span>
        </div>
        <p class="quote">{{ point.evidence }}</p>
        <p v-if="needsCheck(point)" class="alert">
          <AlertTriangle :size="15" aria-hidden="true" />
          {{ point.risks.length ? point.risks.map(r => Object.hasOwn(risks, r) ? risks[r] : '请对照原文核实').join('。') : '请对照原文核实' }}
        </p>
        <p v-else class="reason">{{ support[point.reason] }}</p>
      </li>
    </ol>
    <p class="note">DeBERTa 仅辅助核对得分点，不自动改分。请根据原文和学生答案作出复核决定。</p>
  </section>
</template>

<style scoped>
.assist { margin: 16px 0; padding: 16px; background: #f8f9ff; border: 1px solid #dce1f0; border-radius: 12px; overflow-wrap: anywhere; }
.heading, h3 { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.heading { justify-content: space-between; }
h3 { color: #374483; font-size: 15px; }
ol { margin: 12px 0 0; padding: 0; list-style: none; }
li { padding: 12px 0; border-top: 1px solid #dde3f0; font-size: 14px; }
li:last-child { padding-bottom: 4px; }
.quote { margin: 7px 0; color: var(--ink); padding-left: 10px; border-left: 3px solid #c3c9ec; white-space: pre-wrap; }
.alert { color: #91450a; font-weight: 600; margin-top: 6px; }
.reason, .score { color: #115f52; }
.note { font-size: 13px; color: #556680; margin-top: 8px; }
</style>
