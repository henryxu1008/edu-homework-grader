<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { AlertTriangle, BookOpenText } from '@lucide/vue'
import { fetchCurrentPrincipal } from '../../lib/student-api'
import {
  fetchReadingAssistance, type ReadingAssistancePoint, type ReadingContext, type ReadingSemanticEvidence,
} from '../../lib/teacher-api'
import { checkGroups, passageContext, riskLabels, validSemanticPoint } from '../../lib/teacher-reading-evidence'

const props = defineProps<{
  taskId: string; version: number; disabled: boolean; passage?: string | null; answer?: string | null
}>()
const points = ref<Array<ReadingAssistancePoint & { warning: string; semantic?: ReadingSemanticEvidence; original?: ReturnType<typeof passageContext> }>>([])
const state = ref<'idle' | 'loading' | 'error' | 'stale'>('idle')
let pending: AbortController | undefined

const questions: Record<ReadingContext['focus'], string> = {
  cause: '解释原因',
  purpose: '说明目的',
  sequence: '梳理事件先后',
  place: '指出地点',
  quantity: '说明数量和单位',
  comparison: '比较异同',
  detail: '找出具体细节',
}
const fields = {
  subject: '主体', action: '动作', object: '对象', time: '时间', condition: '条件', cause: '原因',
} as const
const risks: Record<string, string> = {
  source: '无法定位原文句子，请查阅全文',
  context: '结合题干核对关系、时序和条件',
  role: '核对动作的发出者和承受者',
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
const semanticHints = {
  supported: '找到相关依据，请核对改写含义',
  contradicted: '作答与原文可能有出入',
  insufficient: '现有片段不足以判断',
} as const

function semanticHint(result: ReadingSemanticEvidence) {
  const values = Object.values(result.checks)
  if (result.status === 'insufficient' && values.includes('aligned')
    && !values.includes('unknown') && !values.includes('conflict')) {
    return '片段之间的关系尚未核实，请对照全文检查指代、时间和动作归属'
  }
  return semanticHints[result.status]
}

const contextKeys = ['source', 'anchor', ...Object.keys(fields)] as (keyof ReadingContext)[]

function validContext(context: ReadingContext) {
  return context && typeof context.focus === 'string' && Object.hasOwn(questions, context.focus)
    && contextKeys.every(key => context[key] === null || typeof context[key] === 'string')
}

function warnings(point: ReadingAssistancePoint, semantic?: ReadingSemanticEvidence) {
  const codes = new Set(point.risks)
  // Only v2 needs syntax-based fallbacks. Missing grammatical fields must
  // not reinstate a risk resolved by the validated v3 evidence.
  if (!semantic) {
    if (!point.context.source?.trim()) codes.add('source')
    if (!point.context.anchor?.trim()) codes.add('insufficient')
    if (point.context.source && !point.context.subject && !point.context.action) codes.add('context')
  }
  return [...codes].map(code => Object.hasOwn(risks, code) ? risks[code] : '请对照原文核实').join('。')
}

function reset() {
  pending?.abort()
  pending = undefined
  points.value = []
  state.value = 'idle'
}
watch(() => [props.taskId, props.version, props.passage, props.answer], reset)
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
    if (!['reading-evidence-v2', 'reading-evidence-v3'].includes(data.schema_version)
      || data.requires_review !== true || data.model !== 'cross-encoder/nli-deberta-v3-small'
      || !Array.isArray(data.points) || ![1, 2].includes(data.points.length)
      || new Set(data.points.map(p => p.code)).size !== data.points.length
      || data.points.some(p => !validContext(p.context) || typeof p.code !== 'string' || typeof p.reason !== 'string'
        || typeof p.subject !== 'string' || typeof p.evidence !== 'string'
        || !Array.isArray(p.risks) || p.risks.some(r => typeof r !== 'string'))
      || (data.schema_version === 'reading-evidence-v3'
        ? data.points.some(p => !validSemanticPoint(p, props.passage, props.answer))
        : data.points.some(p => 'semantic' in p || p.reason === 'semantic_support'))) {
      throw new Error('Invalid reading evidence')
    }
    points.value = data.points.map((point, index) => {
      const { code, subject, evidence, reason, risks, context } = point
      const semantic = data.schema_version === 'reading-evidence-v3' ? data.points[index].semantic : undefined
      const original = semantic && props.passage ? passageContext(props.passage, semantic.source_quotes) : null
      return { code, subject, evidence, reason, risks, context, warning: warnings(point, semantic), semantic, original }
    })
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
      <span v-if="points.length" class="tag">{{ points[0].semantic ? '本地语义复核 · 仅供核对' : '仅供核对' }}</span>
    </div>
    <p v-if="state === 'error'" role="status" class="alert">暂时无法分析。可直接对照原文和评分规则人工复核。</p>
    <p v-else-if="state === 'stale'" role="status" class="alert">任务已更新，请重新打开「查看证据」核对最新答案。</p>
    <ol v-else-if="points.length" aria-live="polite">
      <li v-for="(point, index) in points" :key="point.code">
        <div class="heading">
          <strong>核对点 {{ index + 1 }}<template v-if="point.subject"> · {{ point.subject }}</template></strong>
          <span class="focus">题目要求 · {{ questions[point.context.focus] }}</span>
        </div>
        <template v-if="point.semantic">
          <p class="semantic-hint" :class="{ caution: point.semantic.status !== 'supported' }">
            {{ semanticHint(point.semantic) }}
          </p>
          <div class="checks">
            <span v-for="group in checkGroups(point.semantic.checks)" :key="group.status" :class="group.status">
              <b>{{ group.label }}</b> {{ group.text }}
            </span>
          </div>
          <div class="excerpts">
            <div>
              <h4>原文依据</h4>
              <div v-for="(quote, i) in point.semantic.source_quotes" :key="i" class="citation">
                <span v-if="point.semantic.source_quotes.length > 1" class="citation-role">
                  {{ point.context.anchor && quote.includes(point.context.anchor) ? '含关键短语' : '关联原文' }}
                </span>
                <p class="excerpt" lang="en">{{ quote }}</p>
              </div>
              <p v-if="!point.semantic.source_quotes.length" class="missing">未提取原文片段，请查看全文。</p>
            </div>
            <div>
              <h4>{{ point.semantic.answer_quote === answer ? '完整作答' : '作答摘录' }}</h4>
              <p v-if="point.semantic.answer_quote" class="excerpt" lang="en">{{ point.semantic.answer_quote }}</p>
              <p v-else class="missing">未提取相关片段，请查看完整作答。</p>
            </div>
          </div>
          <details v-if="point.original?.partial" class="full-passage">
            <summary>对照全文 · {{ point.semantic.source_quotes.length ? '检查引文之外的指代、时间与因果' : '查找相关原句' }}</summary>
            <p v-if="point.original.ambiguous">原文有重复片段，无法唯一定位，请结合上下文核对。</p>
            <p v-else-if="point.semantic.source_quotes.length">高亮处为本次引用。请核实前后句是否改变了含义。</p>
            <p class="passage-text" lang="en"><template v-for="(part, n) in point.original.parts" :key="n"><mark v-if="part.cited">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p>
          </details>
        </template>
        <p v-else-if="point.context.source" class="quote"><span>原文</span>{{ point.context.source }}</p>
        <p v-if="point.context.anchor || point.evidence" class="anchor">
          <span>关键短语</span>{{ point.context.anchor || point.evidence }}
        </p>
        <dl v-if="point.context.source">
          <template v-for="(label, key) in fields" :key="key">
            <div v-if="point.context[key]">
              <dt>{{ label }}</dt>
              <dd>{{ point.context[key] }}</dd>
            </div>
          </template>
        </dl>
        <p v-if="point.semantic" class="previous">
          原有提示 · {{ point.semantic.previous_risks.map(code => riskLabels[code]).join('、') || '无' }}
          <template v-if="point.semantic.previous_risks.length && !point.warning">（本轮未保留）</template>
        </p>
        <p v-if="point.warning" class="alert">
          <AlertTriangle :size="15" aria-hidden="true" />
          <template v-if="point.semantic">{{ point.semantic.previous_risks.length ? '当前提示' : '新增提示' }} · </template>
          {{ point.warning }}
        </p>
        <p v-else-if="!point.semantic" class="reason">{{ Object.hasOwn(hints, point.reason) ? hints[point.reason] : '请对照原文核实' }}</p>
      </li>
    </ol>
    <p v-if="points[0]?.semantic" class="note">语义复核只提供线索。即使没有风险提示，也请结合题干和原文核实时间条件和事实归属，由您决定如何处理。</p>
    <p v-else class="note">DeBERTa 仅提供核对线索。即使没有风险提示，也请对照题干和原文，逐项核实时间条件和事实归属。</p>
  </section>
</template>

<style scoped>
.assist { margin: 16px 0; padding: 16px; background: #f8f9ff; border: 1px solid #dce1f0; border-radius: 12px; overflow-wrap: anywhere; }
.heading, h3 { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.heading { justify-content: space-between; }
h3 { color: #374483; font-size: 15px; }
.semantic-hint { margin: 7px 0; color: #364474; font-weight: 600; }
.caution { color: #91450a; }
.checks { display: flex; flex-wrap: wrap; gap: 5px 12px; font-size: 13px; color: #475d80; }
.checks span { padding: 3px 8px; border-radius: 5px; background: #eaf0fa; }
.checks .conflict, .checks .unknown { background: #fff1de; color: #834711; }
.checks b { margin-right: 4px; }
.citation + .citation { border-top: 1px solid #e5e9f3; margin-top: 8px; padding-top: 8px; }
.citation-role { color: #52617b; font-weight: 600; font-size: 12px; }
.excerpts { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin: 10px 0; }
.excerpts > div { padding: 12px; border-radius: 8px; border: 1px solid #dfe5f3; background: white; }
.full-passage { margin: 10px 0; color: #394879; font-size: 13px; }
.full-passage summary { padding: 7px 0; font-weight: 600; cursor: pointer; }
.passage-text { color: var(--ink); white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.8; margin-top: 6px; }
.passage-text mark { background: #ffe8ac; color: #47330b; }
.excerpts h4, .previous, .missing { font-size: 13px; color: #536588; }
.excerpt { color: var(--ink); white-space: pre-wrap; margin-top: 5px; }
.excerpt + .excerpt { padding-top: 6px; border-top: 1px dashed #dfe5f3; }
@media(max-width: 760px) {
  .excerpts { grid-template-columns: minmax(0, 1fr); gap: 6px; }
  .assist { padding: 12px; }
}
ol { margin: 12px 0 0; padding: 0; list-style: none; }
li { padding: 12px 0; border-top: 1px solid #dde3f0; font-size: 14px; }
li:last-child { padding-bottom: 4px; }
.quote { margin: 7px 0; color: var(--ink); padding-left: 10px; border-left: 3px solid #c3c9ec; white-space: pre-wrap; }
.anchor, .focus, dl { font-size: 13px; }
.focus, dt, .quote span, .anchor span { color: #536588; }
.quote span, .anchor span { font-size: 13px; margin-right: 8px; }
dl { display: flex; flex-wrap: wrap; gap: 6px 18px; margin: 10px 0; }
dl > div { display: flex; gap: 6px; }
dt { flex: none; }
dd { margin: 0; font-weight: 600; }
.alert { color: #91450a; font-weight: 600; margin-top: 6px; }
.reason { color: #455681; margin-top: 6px; }
.note { font-size: 13px; color: #556680; margin-top: 8px; }
</style>
