import type { ClassResults, ItemResult } from './class-results'
import type { CurriculumObjective } from './teacher-ai-generation'

export interface VariantSource {
  assignment_id: string
  assignment_item_id: string
}

const subjects = { M1: 'mathematics', M2: 'mathematics', E1: 'english', E4: 'english' } as const
export type VariantType = keyof typeof subjects
export interface VariantQuestion {
  source: VariantSource
  type: VariantType
  position: number
  prompt: string
}

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
export function parseVariantQuery(query: { assignment?: unknown, item?: unknown }): VariantSource | 'invalid' | null {
  const { assignment, item } = query
  if (assignment === undefined && item === undefined) return null
  if (typeof assignment !== 'string' || typeof item !== 'string' || !uuid.test(assignment) || !uuid.test(item)) {
    return 'invalid'
  }
  return { assignment_id: assignment.toLowerCase(), assignment_item_id: item.toLowerCase() }
}

export function canCreateVariant(item: ItemResult): item is ItemResult & { question_type: VariantType } {
  return item.graded_count > 0 && item.incorrect_count > 0 && Object.hasOwn(subjects, item.question_type)
}

export function variantQuestion(results: ClassResults, source: VariantSource): VariantQuestion | null {
  if (source.assignment_id !== results.assignment_id) return null
  const item = results.items.find(row => row.assignment_item_id === source.assignment_item_id)
  if (!item || !canCreateVariant(item)) return null
  // Keep only the question shown to the teacher. No student records belong in the generation form.
  return { source, type: item.question_type, position: item.position, prompt: item.prompt }
}

export function variantResultsLink(source: VariantSource) {
  return '/teacher/results/' + encodeURIComponent(source.assignment_id) + '#item-' + encodeURIComponent(source.assignment_item_id)
}

export function compatibleObjectives(objectives: CurriculumObjective[], type: VariantType) {
  return objectives.filter(({ revision, subject }) => subject.trim().toLowerCase() === subjects[type]
    && revision.status === 'active'
    && revision.activity_type === 'scored_question'
    && revision.allowed_question_types.includes(type))
}

const variantErrors = new Map([
  ['variant_source_not_found', '原题已不可用或你没有查看权限，请返回班级成绩重新选择。'],
  ['variant_source_not_eligible', '原题已没有复核后未满分的答卷，请返回班级成绩重新选择。'],
  ['variant_source_incompatible', '原题与当前课程目标或生成要求不兼容，请重新选择目标并检查补充要求。'],
  ['variant_source_unsafe', '原题过长或包含不适合发送的信息，请返回班级成绩选择其他题目。'],
  ['variant_source_duplicate', '生成结果与原题重复，请调整要求后重新生成。'],
])

export function variantRejection(error: unknown) {
  const detail = (error as { data?: { detail?: { code?: string } | string } } | null)?.data?.detail
  const code = typeof detail === 'string' ? detail : detail?.code
  const message = code ? variantErrors.get(code) : undefined
  if (!message) return null
  return {
    message,
    blocked: code !== 'variant_source_incompatible' && code !== 'variant_source_duplicate',
  }
}
