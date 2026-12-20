import type { ReadingRisk, ReadingSemanticEvidence, SemanticReadingPoint } from './teacher-api'

export const riskLabels: Record<ReadingRisk, string> = {
  source: '原文位置', context: '题干与语境', role: '动作角色', entity: '人物或事物',
  relation: '方向与因果', quantity: '数量和单位', negation: '否定含义', ownership: '事实归属',
  uncertain: '表述歧义', insufficient: '证据不足',
}

type Dimension = keyof ReadingSemanticEvidence['checks']
const dimensions: Record<Dimension, string> = {
  actor: '主体', action: '动作', object: '对象', relation: '事实关系', quantity: '数量和单位',
}
const keys = Object.keys(dimensions) as Dimension[]

const labels = { conflict: '可能冲突', unknown: '待确认', aligned: '可对照' }

export function checkGroups(checks: ReadingSemanticEvidence['checks']) {
  return Object.entries(labels).map(([status, label]) => ({
    status, label, text: keys.filter(key => checks[key] === status).map(key => dimensions[key]).join('、'),
  })).filter(group => group.text)
}

function validRisks(codes: ReadingRisk[]) {
  return Array.isArray(codes) && new Set(codes).size === codes.length
    && codes.every(code => typeof code === 'string' && Object.hasOwn(riskLabels, code))
}

function validExcerpt(text: string) {
  return typeof text === 'string' && text.trim().length > 0 && [...text].length <= 600
}

// Reconstruct only unambiguous locations from the literal excerpts in this
// snapshot. Core sends strings, so repeated text alone cannot identify a span.
export function passageContext(passage: string, quotes: string[]) {
  const parts: { text: string; cited: boolean }[] = []
  let start = 0
  let ambiguous = false
  for (const quote of quotes) {
    if (!validExcerpt(quote)) return null
    const pos = passage.indexOf(quote, start)
    if (pos < 0) return null
    if (passage.indexOf(quote) !== passage.lastIndexOf(quote)) ambiguous = true
    if (pos > start) parts.push({ text: passage.slice(start, pos), cited: false })
    parts.push({ text: quote, cited: true })
    start = pos + quote.length
  }
  if (start < passage.length) parts.push({ text: passage.slice(start), cited: false })
  const partial = parts.some(p => !p.cited && p.text.trim())
  if (ambiguous) return { partial, ambiguous, parts: [{ text: passage, cited: false }] }
  return { partial, ambiguous, parts }
}

// Core resolves offsets. Only display literal excerpts, in order, from the
// same passage and answer the teacher currently has open.
export function validSemanticPoint(point: SemanticReadingPoint, passage?: string | null, answer?: string | null) {
  const { semantic, risks, reason, context } = point
  if (!semantic || !passage || !answer || !validRisks(risks) || !validRisks(semantic.previous_risks)) return false
  const { status, source_quotes: quotes, answer_quote: response, checks, previous_risks: previous } = semantic
  if (Object.keys(semantic).length !== 5 || !checks || Object.keys(checks).length !== keys.length
    || !keys.every(key => ['aligned', 'conflict', 'unknown', 'irrelevant'].includes(checks[key]))) return false
  if (!Array.isArray(quotes) || quotes.length > 3 || (response !== null
    && (!validExcerpt(response) || !answer.includes(response)))) return false
  if (!passageContext(passage, quotes)) return false
  if (reason !== (risks.length ? 'needs_check' : 'semantic_support')) return false
  const { source, anchor } = context
  if (source === null ? anchor !== null : !source || !passage.includes(source) || !anchor || !source.includes(anchor)) return false
  if (previous.includes('source') !== (context.source === null)) return false
  if (status === 'supported' && risks.some(code => !previous.includes(code))) {
    // A unit conversion can reveal an additional conflict. Preserve every prior warning.
    if (previous.includes('quantity') || !risks.includes('quantity') || risks.length !== previous.length + 1
      || previous.some(code => !risks.includes(code))) return false
  }
  if (previous.some(code => (code === 'source' || status !== 'supported' || !context.source)
    && !risks.includes(code))) return false
  if (status === 'insufficient') return risks.includes('insufficient')
  if (!quotes.length || !response || (anchor && !quotes.some(quote => quote.includes(anchor)))) return false
  const values = Object.values(checks)
  if (status === 'contradicted') return risks.includes('context') && values.includes('conflict')
  return status === 'supported' && values.includes('aligned') && !values.includes('conflict') && !values.includes('unknown')
}
