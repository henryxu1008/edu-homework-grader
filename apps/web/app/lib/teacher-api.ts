export interface TeacherClass {
  id: string
  code: string
  name: string
}

export interface TeacherQuestionVersion {
  id: string
  question_id: string
  title: string
  prompt: string
  question_type: string
  policy_version: string
  status: string
  max_score: number
}

export interface QuestionPolicyCatalogEntry {
  question_type: string
  policy_version: string
}

export interface TeacherAssignment {
  id: string
  title: string
  subject: string
  class_id: string
  class_name: string
  due_at: string
  status: string
  student_count: number
  submitted_count: number
}

export interface TeacherReviewTask {
  student_name: string
  assignment_title: string
  position: number
  id: string
  assignment_id: string
  attempt_id: string
  assignment_item_id: string
  reason: string
  question_type: string
  version: number
  submitted_late: boolean
}

export interface ReadingContext {
  focus: 'cause' | 'purpose' | 'sequence' | 'place' | 'quantity' | 'comparison' | 'detail'
  source: string | null
  anchor: string | null
  subject: string | null
  action: string | null
  object: string | null
  time: string | null
  condition: string | null
  cause: string | null
}

export interface ReadingAssistancePoint {
  context: ReadingContext
  code: string
  subject: string
  evidence: string
  reason: string
  risks: string[]
}

export type ReadingRisk = 'source' | 'context' | 'role' | 'entity' | 'relation' | 'quantity'
  | 'negation' | 'ownership' | 'uncertain' | 'insufficient'

export interface ReadingSemanticEvidence {
  status: 'supported' | 'contradicted' | 'insufficient'
  checks: Record<'actor' | 'action' | 'object' | 'relation' | 'quantity', 'aligned' | 'conflict' | 'unknown' | 'irrelevant'>
  source_quotes: string[]
  answer_quote: string | null
  previous_risks: ReadingRisk[]
}

export interface SemanticReadingPoint extends ReadingAssistancePoint {
  reason: 'semantic_support' | 'needs_check'
  risks: ReadingRisk[]
  semantic: ReadingSemanticEvidence
}

export type ReadingAssistance = {
  task_id: string
  version: number
  model: 'cross-encoder/nli-deberta-v3-small'
  requires_review: true
} & (
  | { schema_version: 'reading-evidence-v2'; points: ReadingAssistancePoint[] }
  | { schema_version: 'reading-evidence-v3'; points: SemanticReadingPoint[] }
)

export interface TeacherReviewTaskDetail {
  reading_assist_available?: boolean
  prompt: string
  reading_material: string | null
  id: string
  reason: string
  status: string
  version: number
  answer: Record<string, unknown> | null
  rule_snapshot: Record<string, unknown>
  grading: {
    decision: string
    score: number
    max_score: number
    confidence: number
    requires_review: boolean
    evidence: Record<string, unknown>
  }
  signals: Array<Record<string, unknown>>
  decisions: Array<Record<string, unknown>>
}

export interface TeacherAppeal {
  id: string
  assignment_id: string
  assignment_title: string
  attempt_id: string
  student_id: string
  student_name: string | null
  reason: string
  status: string
  version: number
  decision_reason: string | null
}

export interface CreateQuestionInput {
  title: string
  prompt: string
  question_type: string
  policy_version: string
  rule: Record<string, unknown>
}

export interface CreateTestCaseInput {
  category: string
  answer: Record<string, unknown>
  expected_decision: string
  expected_score: number
  expected_evidence: Record<string, unknown>
}

export interface QuestionTestCaseTemplate {
  category: string
  answer: Record<string, unknown>
}

export interface QuestionTestCasePreview {
  decision: string
  score: number
  evidence: Record<string, unknown>
  grader_version: string
}

export interface QuestionTestRun {
  id: string
  status: string
  failure_summary?: string | null
  case_runs: Array<{
    category: string
    decision: string
    score: number
    evidence: Record<string, unknown>
    passed: boolean
    error_detail?: string | null
  }>
}

export interface CreateAssignmentInput {
  class_id: string
  title: string
  subject: string
  due_at: string
  submission_rule: Record<string, unknown>
  question_version_ids: string[]
}

export interface UpdateAssignmentInput {
  title: string
  due_at: string
  submission_rule: Record<string, unknown>
  question_version_ids: string[]
}

type Request = <T>(url: string, options?: {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE'
  headers?: Record<string, string>
  body?: unknown
  signal?: AbortSignal
  cache?: 'no-store'
  retry?: number
}) => Promise<T>

export async function fetchTeacherWorkspace(request: Request): Promise<{
  classes: TeacherClass[]
  questionVersions: TeacherQuestionVersion[]
  assignments: TeacherAssignment[]
  reviewMetrics: Record<string, unknown>
  reviewTasks: TeacherReviewTask[]
}> {
  const [classes, questions, assignments, reviewMetrics, reviewTasks] = await Promise.all([
    request<{ classes: TeacherClass[] }>('/api/core/v1/classes'),
    request<{ question_versions: TeacherQuestionVersion[] }>('/api/core/v1/questions'),
    request<{ assignments: TeacherAssignment[] }>('/api/core/v1/assignments'),
    request<Record<string, unknown>>('/api/core/v1/review-metrics'),
    request<{ review_tasks: TeacherReviewTask[] }>('/api/core/v1/review-tasks'),
  ])
  return {
    classes: classes.classes,
    questionVersions: questions.question_versions,
    assignments: assignments.assignments,
    reviewMetrics,
    reviewTasks: reviewTasks.review_tasks,
  }
}

export async function fetchQuestionPolicyCatalog(request: Request): Promise<QuestionPolicyCatalogEntry[]> {
  return (await request<{ policies: QuestionPolicyCatalogEntry[] }>('/api/core/v1/question-policy-catalog')).policies
}

export function fetchTeacherReviewTasks(
  request: Request, filters: Record<string, string> = {},
): Promise<{ review_tasks: TeacherReviewTask[] }> {
  const query = new URLSearchParams(
    Object.entries(filters).filter(([, value]) => value),
  ).toString()
  return request(`/api/core/v1/review-tasks${query ? `?${query}` : ''}`)
}

export function fetchTeacherReviewTask(
  request: Request, taskId: string,
): Promise<TeacherReviewTaskDetail> {
  return request(`/api/core/v1/review-tasks/${taskId}`)
}

export function fetchReadingAssistance(
  request: Request, csrfToken: string, taskId: string, version: number, signal: AbortSignal,
): Promise<ReadingAssistance> {
  return request(`/api/core/v1/review-tasks/${encodeURIComponent(taskId)}/reading-assistance`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken }, body: { version },
    cache: 'no-store', retry: 0, signal,
  })
}

export function decideReviewTask(
  request: Request, csrfToken: string, taskId: string,
  input: { action: string; version: number; score?: number; reason?: string },
): Promise<{ id: string; action: string; final_score: number; task_version: number }> {
  return request(`/api/core/v1/review-tasks/${taskId}/decisions`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken }, body: input,
  })
}

export function batchConfirmReviewTasks(
  request: Request, csrfToken: string, assignmentId: string, taskIds: string[],
): Promise<{ decisions: Array<{ id: string; action: string }> }> {
  return request(`/api/core/v1/review-tasks/batch-confirm?assignment_id=${assignmentId}`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken }, body: { task_ids: taskIds },
  })
}

export function publishAttemptResults(
  request: Request, csrfToken: string, assignmentId: string, attemptId: string,
): Promise<{ id: string; status: string }> {
  return request(`/api/core/v1/assignments/${assignmentId}/attempts/${attemptId}/publish-results`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken },
  })
}

export function fetchTeacherAppeals(request: Request): Promise<{ appeals: TeacherAppeal[] }> {
  return request('/api/core/v1/review-appeals')
}

export function decideTeacherAppeal(
  request: Request, csrfToken: string, appealId: string,
  input: { approve: boolean; version: number; reason?: string },
): Promise<{ correction_attempt_id: string | null }> {
  return request(`/api/core/v1/review-appeals/${appealId}/decisions`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken }, body: input,
  })
}

export function createQuestion(
  request: Request,
  csrfToken: string,
  input: CreateQuestionInput,
): Promise<{ id: string; status: string }> {
  return request('/api/core/v1/questions', {
    method: 'POST',
    headers: { 'X-CSRF-Token': csrfToken },
    body: input,
  })
}

export function createTestCase(
  request: Request,
  csrfToken: string,
  versionId: string,
  input: CreateTestCaseInput,
): Promise<{ id: string; category: string }> {
  return request(`/api/core/v1/question-versions/${versionId}/test-cases`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken }, body: input,
  })
}

export async function fetchQuestionTestCaseTemplates(
  request: Request, versionId: string,
): Promise<QuestionTestCaseTemplate[]> {
  return (await request<{ templates: QuestionTestCaseTemplate[] }>(
    `/api/core/v1/question-versions/${versionId}/test-case-templates`,
  )).templates
}

export function previewQuestionTestCase(
  request: Request, csrfToken: string, versionId: string, answer: Record<string, unknown>,
): Promise<QuestionTestCasePreview> {
  return request(`/api/core/v1/question-versions/${versionId}/test-case-preview`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken }, body: { answer },
  })
}

export function runQuestionTests(
  request: Request, csrfToken: string, versionId: string,
): Promise<QuestionTestRun> {
  return request(`/api/core/v1/question-versions/${versionId}/test-runs`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken },
  })
}

export function publishQuestionVersion(
  request: Request, csrfToken: string, versionId: string,
): Promise<{ id: string; status: string }> {
  return request(`/api/core/v1/question-versions/${versionId}/publish`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken },
  })
}

export function createAssignment(
  request: Request, csrfToken: string, input: CreateAssignmentInput,
): Promise<{ id: string; status: string; positions: number[] }> {
  return request('/api/core/v1/assignments', {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken }, body: input,
  })
}

export function updateAssignment(
  request: Request, csrfToken: string, assignmentId: string, input: UpdateAssignmentInput,
): Promise<{ id: string; status: string; positions: number[] }> {
  return request(`/api/core/v1/assignments/${assignmentId}`, {
    method: 'PUT', headers: { 'X-CSRF-Token': csrfToken }, body: input,
  })
}

export function fetchTeacherAssignment(
  request: Request, assignmentId: string,
): Promise<{
  id: string
  title: string
  subject: string
  class_id: string
  due_at: string
  submission_rule: Record<string, unknown>
  status: string
  question_version_ids: string[]
}> {
  return request(`/api/core/v1/assignments/${assignmentId}`)
}

export function addAssignmentItem(
  request: Request, csrfToken: string, assignmentId: string,
  input: { question_version_id: string; position: number },
): Promise<{ id: string; position: number }> {
  return request(`/api/core/v1/assignments/${assignmentId}/items`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken }, body: input,
  })
}

export function publishAssignment(
  request: Request, csrfToken: string, assignmentId: string,
): Promise<{ id: string; status: string }> {
  return request(`/api/core/v1/assignments/${assignmentId}/publish`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken },
  })
}

export function deleteAssignment(
  request: Request, csrfToken: string, assignmentId: string,
): Promise<{ id: string; status: string }> {
  return request(`/api/core/v1/assignments/${assignmentId}`, {
    method: 'DELETE', headers: { 'X-CSRF-Token': csrfToken },
  })
}

export function voidAssignment(
  request: Request, csrfToken: string, assignmentId: string,
): Promise<{ id: string; status: string }> {
  return request(`/api/core/v1/assignments/${assignmentId}/void`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken },
  })
}

export interface TeacherRosterClass {
  id: string
  code: string
  name: string
  student_count: number
}

export interface TeacherRosterStudent {
  id: string
  school_id: string
  display_name: string
  account_state: 'unbound' | 'activation_issued' | 'bound'
}

export interface CreateTeacherRosterClass {
  code: string
  name: string
}

export interface CreateTeacherRosterStudent {
  school_id: string
  display_name: string
  under_14: boolean
  guardian_consent_status: 'not_required' | 'pending' | 'granted' | 'withdrawn'
  guardian_consent_notice_version?: string
  guardian_consent_evidence_reference?: string
}

export async function fetchTeacherRosterClasses(request: Request): Promise<TeacherRosterClass[]> {
  return (await request<{ items: TeacherRosterClass[] }>('/api/core/v1/teacher/classes')).items
}

export async function fetchTeacherRosterStudents(
  request: Request, classId: string,
): Promise<TeacherRosterStudent[]> {
  return (await request<{ items: TeacherRosterStudent[] }>(
    `/api/core/v1/teacher/classes/${classId}/students`,
  )).items
}

export async function downloadTeacherActivationCodes(fetchImpl: typeof fetch, csrfToken: string, classId: string, studentIds: string[]): Promise<{ blob: Blob; filename: string }> {
  const response = await fetchImpl(`/api/core/v1/teacher/classes/${classId}/activation-codes`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken }, body: JSON.stringify({ student_ids: studentIds }) })
  if (!response.ok) throw new Error('生成激活码失败，请稍后重试。')
  const filename = /filename="?([^";]+)"?/i.exec(response.headers.get('content-disposition') ?? '')?.[1] ?? 'student-activation-codes.csv'
  return { blob: await response.blob(), filename }
}

export function updateTeacherRosterStudent(
  request: Request,
  csrfToken: string,
  classId: string,
  studentId: string,
  input: Pick<TeacherRosterStudent, 'display_name'>,
): Promise<TeacherRosterStudent> {
  return request(`/api/core/v1/teacher/classes/${classId}/students/${studentId}`, {
    method: 'PATCH', headers: { 'X-CSRF-Token': csrfToken }, body: input,
  })
}

export function removeTeacherRosterStudent(
  request: Request, csrfToken: string, classId: string, studentId: string,
): Promise<void> {
  return request(`/api/core/v1/teacher/classes/${classId}/students/${studentId}`, {
    method: 'DELETE', headers: { 'X-CSRF-Token': csrfToken },
  })
}

export function createTeacherRosterClass(
  request: Request, csrfToken: string, input: CreateTeacherRosterClass,
): Promise<TeacherRosterClass> {
  return request('/api/core/v1/teacher/classes', {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken }, body: input,
  })
}

export function createTeacherRosterStudent(
  request: Request, csrfToken: string, classId: string, input: CreateTeacherRosterStudent,
): Promise<{ imported: number }> {
  return request(`/api/core/v1/teacher/classes/${classId}/students`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken }, body: input,
  })
}

export function importTeacherRoster(
  request: Request, csrfToken: string, classId: string, roster: Blob,
): Promise<{ imported: number }> {
  const body = new FormData()
  body.append('file', roster, 'roster.csv')
  return request(`/api/core/v1/teacher/classes/${classId}/students/import`, {
    method: 'POST', headers: { 'X-CSRF-Token': csrfToken }, body,
  })
}
