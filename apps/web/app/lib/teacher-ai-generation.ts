import type { VariantSource } from './teacher-ai-variant'

type Request = <T>(url: string, options?: {
  method?: 'POST'
  headers?: Record<string, string>
  body?: unknown
}) => Promise<T>

export const teacherAiQuestionTypes = ['M1', 'M2', 'E1', 'E2', 'E3', 'E4'] as const
export type TeacherAiQuestionType = typeof teacherAiQuestionTypes[number]
export const teacherAiDifficultyBands = ['foundation', 'standard', 'stretch'] as const
export type TeacherAiDifficultyBand = typeof teacherAiDifficultyBands[number]

export interface TeacherAiGenerationPlanItem {
  question_type: TeacherAiQuestionType
  difficulty_band: TeacherAiDifficultyBand
}

export interface CurriculumProfile {
  code: string
  name: string
  jurisdiction?: string
  version_label?: string
}

export interface CurriculumGradeMapping {
  id?: string
  internal_level: string
  external_label: string
}

export interface CurriculumObjective {
  id: string
  code: string
  subject: string
  domain?: string
  revision: {
    id: string
    text: string
    status?: string
    activity_type?: string
    allowed_question_types: TeacherAiQuestionType[]
    difficulty_min: number
    difficulty_max: number
  }
}

export interface GenerationLimits {
  max_batch_size: number
  remaining_count: number
}

export interface CreateAiGenerationJobInput {
  curriculum_objective_revision_id: string
  items: TeacherAiGenerationPlanItem[]
  requested_count: number
  teacher_constraint?: string
  variant_source?: VariantSource
}

export interface TeacherAiGenerationJobResult {
  id: string
}

export function expandGenerationPlanCounts(
  counts: Partial<Record<TeacherAiQuestionType, Partial<Record<TeacherAiDifficultyBand, number>>>>,
): TeacherAiGenerationPlanItem[] {
  return teacherAiQuestionTypes.flatMap((questionType) => teacherAiDifficultyBands.flatMap((difficultyBand) => Array.from(
    { length: Math.max(0, counts[questionType]?.[difficultyBand] ?? 0) },
    () => ({ question_type: questionType, difficulty_band: difficultyBand }),
  )))
}

export async function fetchCurriculumProfiles(request: Request): Promise<CurriculumProfile[]> {
  return (await request<{ items: CurriculumProfile[] }>('/api/core/v1/curriculum-profiles')).items
}

export async function fetchCurriculumGradeMappings(
  request: Request,
  profile: string,
): Promise<CurriculumGradeMapping[]> {
  return (await request<{ items: CurriculumGradeMapping[] }>(
    `/api/core/v1/curriculum-profiles/${encodeURIComponent(profile)}/grade-mappings`,
  )).items
}

export async function fetchCurriculumObjectives(
  request: Request,
  profile: string,
  gradeLevel: string,
  subject?: string,
): Promise<CurriculumObjective[]> {
  const params = new URLSearchParams({ grade_level: gradeLevel })
  if (subject) params.set('subject', subject)
  return (await request<{ items: CurriculumObjective[] }>(
    `/api/core/v1/curriculum-profiles/${encodeURIComponent(profile)}/objectives?${params.toString()}`,
  )).items
}

export function fetchGenerationLimits(request: Request): Promise<GenerationLimits> {
  return request<GenerationLimits>('/api/core/v1/ai-question-generation/limits')
}

export function createAiGenerationJob(
  request: Request,
  csrfToken: string,
  idempotencyKey: string,
  input: CreateAiGenerationJobInput,
): Promise<TeacherAiGenerationJobResult> {
  const body = {
    curriculum_objective_revision_id: input.curriculum_objective_revision_id,
    items: input.items,
    requested_count: input.requested_count,
    ...(input.teacher_constraint === undefined ? {} : { teacher_constraint: input.teacher_constraint }),
    ...(input.variant_source && {
      variant_source: {
        assignment_id: input.variant_source.assignment_id,
        assignment_item_id: input.variant_source.assignment_item_id,
      },
    }),
  }
  return request<TeacherAiGenerationJobResult>('/api/core/v1/ai-question-generation/jobs', {
    method: 'POST',
    headers: { 'X-CSRF-Token': csrfToken, 'Idempotency-Key': idempotencyKey },
    body,
  })
}
