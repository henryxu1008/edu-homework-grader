export interface StudentAssignment {
  id: string
  title: string
  subject: string
  due_at: string
  status: string
}

export interface StudentAssignmentGroups {
  pending: StudentAssignment[]
  correction_required: StudentAssignment[]
  completed: StudentAssignment[]
}

export interface PracticeLocation {
  assignment_id: string
  item_id: string
  assignment_title: string
  position: number
}

export function questionLink(location: PracticeLocation) {
  return `/student/assignments/${encodeURIComponent(location.assignment_id)}?item=${encodeURIComponent(location.item_id)}`
}

export interface FollowUpResult extends PracticeLocation {
  full_score: boolean
  correction?: 'full' | 'miss' | null
}

export interface PracticeNextStep {
  version: string
  action: 'review_feedback' | 'try_new' | 'await_new' | 'await_result' | 'review'
    | 'wait_retest' | 'take_retest' | 'await_retest' | 'reflect'
  reason: 'first_miss' | 'correction_miss' | 'correction_full' | 'submitted'
    | 'review_due' | 'new_full' | 'retest_due' | 'retest_full'
  focus: 'source' | 'new_question' | 'retest'
}

export interface PracticeFollowUp {
  version: string
  source: PracticeLocation
  correction: 'full' | 'miss' | null
  new_question: FollowUpResult | null
  retest: (FollowUpResult & { interval_days: number }) | null
  retest_in_days: number | null
  target: PracticeLocation | null
  next_step?: PracticeNextStep | null
}

export interface KnowledgeMastery {
  model_version: string
  evidence_level: 'limited' | 'moderate' | 'strong'
  class_name: string
  subject: 'mathematics' | 'english'
  knowledge_point: string
  attempt_count: number
  correction_count?: number
  mastery_percent: number | null
  level: 'insufficient' | 'weak' | 'developing' | 'secure'
  review_due: boolean
  review_in_days?: number | null
  days_since_last: number
  follow_up?: PracticeFollowUp | null
}

export interface PracticeItem extends PracticeLocation {
  practice_rank?: number | null
  practice_reason?: 'due' | 'weak' | 'repeated' | 'retry' | null
  knowledge_point?: string | null
  review_due?: boolean
  subject: 'mathematics' | 'english'
  question_type: string
  prompt: string
  reading_material: string | null
  miss_count: number
  can_check: boolean
  can_check_math?: boolean
  target: (PracticeLocation & { kind: 'variant' | 'repeat' | 'objective' }) | null
}

export interface PracticeResult {
  outcome: 'correct' | 'retry' | 'review'
  score: number
  max_score: number
  requires_review: boolean
}

export interface StudentItem {
  id: string
  position: number
  prompt: string
  reading_material: string | null
  input: { kind: string }
  answer: Record<string, unknown> | null
  version: number
}

export interface StudentGrade {
  assignment_item_id: string
  score: number
  max_score: number
  feedback: Array<{ message?: string }>
}

export interface StudentAssignmentDetail extends StudentAssignment {
  attempt: { id: string; attempt_number?: number; status?: string }
  items: StudentItem[]
  grading?: StudentGrade[]
  corrections?: Array<{ attempt_id: string; status: string }>
  has_open_appeal?: boolean
}

export function studentSubject(subject: string) {
  if (subject === 'mathematics') return '数学'
  if (subject === 'english') return '英语'
  return subject
}

const dueTime = new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false
})

export function formatDueTime(value: string) {
  return value ? dueTime.format(new Date(value)) : ''
}

export function formatPoints(score: number): string {
  return String(Number(score.toFixed(6)))
}

export function studentGradeSummary(grades: StudentGrade[] = []) {
  if (!grades.length) return null
  return {
    total: formatPoints(grades.reduce((sum, grade) => sum + grade.score, 0)),
    maximum: formatPoints(grades.reduce((sum, grade) => sum + grade.max_score, 0)),
    byItem: new Map(grades.map(grade => [grade.assignment_item_id, grade]))
  }
}

export function studentAssignmentStatusLabel(status: string): string {
  return {
    pending: '待完成',
    overdue: '已逾期',
    late_allowed: '允许迟交',
    submitted_pending_review: '待复核',
    correction_required: '待订正',
    correction_pending_review: '订正待复核',
    completed: '已完成'
  }[status] ?? status
}

export interface CurrentPrincipal {
  id: string
  tenant_id: string
  csrf_token?: string
}

type Request<T> = (url: string) => Promise<T>

export function publishedFeedback(detail: { grading?: Array<{ feedback?: Array<{ message?: string }> }> }): string[] {
  return (detail.grading ?? []).flatMap((run) => (run.feedback ?? [])
    .flatMap((entry) => typeof entry.message === 'string' ? [entry.message] : []))
}

export function correctionAvailable(detail: { corrections?: Array<{ status?: string }> }): boolean {
  return (detail.corrections ?? []).some((entry) => entry.status === 'published')
}

export function fetchStudentAssignments(request: Request<StudentAssignmentGroups>): Promise<StudentAssignmentGroups> {
  return request('/api/core/v1/student/assignments')
}

export function fetchCurrentPrincipal(request: Request<CurrentPrincipal>): Promise<CurrentPrincipal> {
  return request('/api/auth/session')
}
