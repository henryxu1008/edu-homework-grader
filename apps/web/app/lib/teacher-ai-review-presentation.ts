import type { TeacherAiDraft, TeacherAiValidationFinding, TeacherAiValidationRun } from './teacher-ai-review'

// A rejected variant may never become a draft. Use the same guidance in the
// batch summary and in the review of a saved candidate.
export const variantQualityIssues: ReadonlyMap<string, { reason: string, advice: string }> = new Map([
  ['variant_math_incorrect', {
    reason: '参考答案与独立验算结果不一致',
    advice: '请根据题干重新列式，逐步核对计算结果、单位和参考答案。',
  }],
  ['variant_math_unverified', {
    reason: '无法根据题干可靠验算',
    advice: '请写清已知条件和所求量。如需近似值，请注明保留位数和舍入方式。',
  }],
  ['variant_reading_incomplete', {
    reason: '阅读评分可能漏掉必要证据，部分作答也能得满分',
    advice: '请为每项要求列出原文依据和对应分值，再用只答对一部分的答案试评。',
  }],
  ['variant_reading_unverified', {
    reason: '无法核验阅读题的提问与评分结构',
    advice: '请分开列出各小问，说明每问需要几条证据，并标明对应的评分点。',
  }],
  ['variant_reading_inconsistent', {
    reason: '示范答案与评分规则不一致',
    advice: '请按评分点逐项核对示范答案，检查证据短语、各项分值和总分。',
  }],
  ['variant_target_mismatch', {
    reason: '变式偏离原题知识点或作答方向',
    advice: '请对照原题确认考查内容，检查是否把题目给出的信息和要求学生回答的内容颠倒了。',
  }],
])

export function findingFeedback(finding: TeacherAiValidationFinding) {
  return variantQualityIssues.get(finding.code) ?? { reason: finding.code, advice: finding.remediation }
}

export type TeacherAiReviewPresentationKind =
  | 'needs_fix' | 'needs_confirmation' | 'ready' | 'accepted' | 'rejected' | 'waiting'

export interface TeacherAiReviewPresentation {
  kind: TeacherAiReviewPresentationKind
  label: string
  title: string
  description: string
  primaryAction: string | null
}

export function reviewPresentation(
  draft: TeacherAiDraft,
  validation: TeacherAiValidationRun | null,
): TeacherAiReviewPresentation {
  if (draft.teacher_state === 'accepted') return {
    kind: 'accepted', label: '已接受', title: '已创建题库草稿',
    description: '题目尚未发布给学生；请在题库中组卷后再发布作业。', primaryAction: null,
  }
  if (draft.teacher_state === 'rejected') return {
    kind: 'rejected', label: '已拒绝', title: '已拒绝这道候选题',
    description: '该候选题不会进入题库。', primaryAction: null,
  }
  if (!validation) return {
    kind: 'waiting', label: '待校验', title: '正在等待系统校验',
    description: '校验结果返回前不能接受这道题。', primaryAction: null,
  }
  if (validation.status === 'blocked') return {
    kind: 'needs_fix', label: '需修正', title: '暂不能接受',
    description: validation.findings[0] ? findingFeedback(validation.findings[0]).advice : '请修正题目后重新校验，或重新生成、拒绝这道题。',
    primaryAction: '修改并重新校验',
  }
  if (validation.status === 'warning') return {
    kind: 'needs_confirmation', label: '需确认', title: '需要教师确认',
    description: validation.findings[0]?.remediation ?? '请阅读系统提醒后决定是否接受。',
    primaryAction: '已阅读后接受为题库草稿',
  }
  return {
    kind: 'ready', label: '可以接受', title: '可以接受',
    description: '已通过系统校验；接受后只会创建题库草稿。', primaryAction: '接受为题库草稿',
  }
}
