import { availableQuestionsForSubject, type AssignmentSubject } from './assignment-composition'
import type { TeacherQuestionVersion } from './teacher-api'

export const resultLabels = {
  not_submitted: '未提交',
  needs_review: '待人工复核',
  auto_confirmation: '待确认',
  ready_to_publish: '可发布',
  published: '已发布',
} as const
export type ResultState = keyof typeof resultLabels
export interface StudentResult {
  student_id: string
  student_name: string
  attempt_id: string | null
  attempt_number: number | null
  submitted_at: string | null
  status: ResultState
  is_correction: boolean
  correction_in_progress: boolean
  has_open_appeal: boolean
  score: number | null
  max_score: number | null
  manual_review_count: number
  auto_confirmation_count: number
}
export interface ItemResult {
  assignment_item_id: string
  question_version_id: string
  position: number
  question_type: string
  prompt: string
  graded_count: number
  incorrect_count: number
}
export interface ClassResults {
  assignment_id: string
  students: StudentResult[]
  items: ItemResult[]
}

export function fetchClassResults(request: <T>(url: string) => Promise<T>, assignmentId: string) {
  return request<ClassResults>(`/api/core/v1/assignments/${encodeURIComponent(assignmentId)}/results`)
}

export function questionsForCopy(ids: string[], versions: TeacherQuestionVersion[], subject: AssignmentSubject, items?: ItemResult[]) {
  const byId = new Map(availableQuestionsForSubject(versions, subject).map(version => [version.id, version]))
  const mistakes = items && new Set(items.filter(item => item.graded_count > 0 && item.incorrect_count > 0)
    .map(item => item.question_version_id))
  return Array.from(new Set(ids)).filter(id => !mistakes || mistakes.has(id)).map(id => {
    const version = byId.get(id)
    if (!version) throw new Error('原作业中的题目已不可用，请重新选题。')
    return version
  })
}

export function reviewLink(assignmentId: string, student?: StudentResult) {
  const query: Record<string, string> = { assignment_id: assignmentId }
  if (student?.attempt_id) {
    query.attempt_id = student.attempt_id
    query.reason = student.manual_review_count > 0 ? 'needs_review' : 'auto_confirmation'
  }
  return { path: '/teacher/reviews', query }
}

export function scoreLabel(row: StudentResult) {
  return row.score === null || row.max_score === null ? '—' : `${row.score} / ${row.max_score}`
}

export function submissionRate(assigned: number, submitted: number) {
  return assigned > 0 ? Math.min(100, Math.round(submitted / assigned * 100)) : 0
}
