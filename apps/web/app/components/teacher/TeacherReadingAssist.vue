<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { AlertTriangle, BookOpenText } from '@lucide/vue'
import { fetchCurrentPrincipal } from '../../lib/student-api'
import { fetchReadingAssistance, type ReadingAssistancePoint } from '../../lib/teacher-api'

const props = defineProps<{ taskId: string; version: number; disabled: boolean }>()
const points = ref<ReadingAssistancePoint[]>([])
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
const hints: Record<string, string> = {
  phrase: '原文短语出现在作答中，请核对上下文',
  alternative: '作答中出现了备选表达，请核对具体含义',
  supported_paraphrase: '找到相近表达，请逐项核实',
  cause_phrase: '作答中出现了原因短语，请核对因果关系',
  supported_entailment: '模型找到相近表达，请核对含义和条件',
}

function reset() {
  pending?.abort()
  pending = undefined
  points.value = []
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
      || !Array.isArray(data.points) || ![1, 2].includes(data.points.length)
      || data.points.some(p => typeof p.code !== 'string' || typeof p.reason !== 'string'
        || typeof p.subject !== 'string' || typeof p.evidence !== 'string'
        || !Array.isArray(p.risks) || p.risks.some(r => typeof r !== 'string'))) {
      throw new Error('Invalid reading evidence')
    }
    points.value = data.points.map(({ code, subject, evidence, reason, risks }) => ({ code, subject, evidence, reason, risks }))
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
      <h3><BookOpenText :size="18" aria-hidden="true" />阅读复核辅助</h3>
      <button
        v-if="!points.length && state !== 'stale'" class="button secondary compact" type="button"
        :disabled="disabled || state === 'loading'" @click="analyse"
      >{{ state === 'loading' ? '分析中…' : state === 'error' ? '重试分析' : '分析阅读答案' }}</button>
      <span v-if="points.length" class="tag">仅供核对</span>
    </div>
    <p v-if="state === 'error'" role="status" class="alert">暂时无法分析。可直接对照原文和评分规则人工复核。</p>
    <p v-else-if="state === 'stale'" role="status" class="alert">任务已更新，请重新打开「查看证据」核对最新答案。</p>
    <ol v-else-if="points.length" aria-live="polite">
      <li v-for="(point, index) in points" :key="point.code">
        <strong>核对点 {{ index + 1 }}<template v-if="point.subject"> · {{ point.subject }}</template></strong>
        <p class="quote">{{ point.evidence }}</p>
        <p v-if="point.risks.length" class="alert">
          <AlertTriangle :size="15" aria-hidden="true" />
          {{ point.risks.map(r => Object.hasOwn(risks, r) ? risks[r] : '请对照原文核实').join('。') }}
        </p>
        <p v-else class="reason">{{ Object.hasOwn(hints, point.reason) ? hints[point.reason] : '请对照原文核实' }}</p>
      </li>
    </ol>
    <p class="note">DeBERTa 仅提供核对线索。即使没有风险提示，也请对照题干和原文，逐项核实时间条件和事实归属。</p>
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
.reason { color: #455681; }
.note { font-size: 13px; color: #556680; margin-top: 8px; }
</style>
