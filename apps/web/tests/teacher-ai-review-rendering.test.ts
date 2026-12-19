// @vitest-environment happy-dom

import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import TeacherAiCandidateReview from '../app/components/teacher/TeacherAiCandidateReview.vue'
import TeacherAiJobList from '../app/components/teacher/TeacherAiJobList.vue'
import TeacherAiReviewWorkspace from '../app/components/teacher/TeacherAiReviewWorkspace.vue'
import TeacherAiQuestionsPage from '../app/pages/teacher/ai-questions/index.vue'
import type { TeacherAiDraft, TeacherAiGenerationJob, TeacherAiValidationRun } from '../app/lib/teacher-ai-review'

const mocks = vi.hoisted(() => ({
  acceptAiCandidate: vi.fn(),
  bulkAcceptAiCandidates: vi.fn(),
  fetchAiGenerationDrafts: vi.fn(),
  fetchAiGenerationJobs: vi.fn(),
  fetchAiValidationRuns: vi.fn(),
  fetchCurrentPrincipal: vi.fn(),
  regenerateAiCandidate: vi.fn(),
  rejectAiCandidate: vi.fn(),
  saveAiCandidateRevision: vi.fn(),
}))

vi.mock('../app/lib/teacher-ai-review', async (importOriginal) => ({
  ...await importOriginal<typeof import('../app/lib/teacher-ai-review')>(),
  acceptAiCandidate: mocks.acceptAiCandidate,
  bulkAcceptAiCandidates: mocks.bulkAcceptAiCandidates,
  fetchAiGenerationDrafts: mocks.fetchAiGenerationDrafts,
  fetchAiGenerationJobs: mocks.fetchAiGenerationJobs,
  fetchAiValidationRuns: mocks.fetchAiValidationRuns,
  regenerateAiCandidate: mocks.regenerateAiCandidate,
  rejectAiCandidate: mocks.rejectAiCandidate,
  saveAiCandidateRevision: mocks.saveAiCandidateRevision,
}))

vi.mock('../app/lib/student-api', async (importOriginal) => ({
  ...await importOriginal<typeof import('../app/lib/student-api')>(),
  fetchCurrentPrincipal: mocks.fetchCurrentPrincipal,
}))

const warningValidation: TeacherAiValidationRun = {
  id: 'validation-1',
  draft_id: 'draft-1',
  revision_number: 1,
  run_number: 1,
  validator_version: 'validator@1',
  ruleset_version: 'rules@1',
  status: 'warning',
  feature_summary: {},
  findings: [{
    code: 'LOW_EVIDENCE',
    severity: 'warning',
    evidence: { matched_phrases: [] },
    remediation: 'Add a direct quotation from the passage.',
  }],
  created_at: '2026-07-22T00:00:00Z',
}

const warningE4Draft: TeacherAiDraft = {
  id: 'draft-1',
  ordinal: 1,
  teacher_state: 'pending_review',
  revision_number: 1,
  validation_errors: [],
  candidate: {
    objective_revision_id: 'objective-1',
    question_type: 'E4',
    policy_version: 'policy-1',
    prompt: 'Why was the bridge closed?',
    rule_json: { accepted_answers: ['flooding'] },
    explanation: 'The passage states the reason.',
    knowledge_point: 'Reading comprehension',
    difficulty: 0.6,
    reading_material: 'The bridge was closed. Heavy rain had flooded the river.',
  },
}

const blockedValidation: TeacherAiValidationRun = {
  ...warningValidation,
  id: 'validation-blocked',
  revision_number: 2,
  run_number: 2,
  status: 'blocked',
  findings: [{
    code: 'UNSAFE_CONTENT',
    severity: 'blocked',
    evidence: {},
    remediation: 'Resolve this validation finding and run validation again.',
  }],
}

const passedValidation: TeacherAiValidationRun = {
  ...warningValidation,
  id: 'validation-passed',
  status: 'passed',
  findings: [],
}

let route: { query: Record<string, string> }
let navigateTo: ReturnType<typeof vi.fn>

async function mountWorkspace(query: Record<string, string> = { job: 'job-1', draft: 'draft-1' }) {
  route.query = { ...query }
  const wrapper = mount(TeacherAiReviewWorkspace, {
    global: {
      stubs: {
        NuxtLink: { name: 'NuxtLink', props: ['to'], template: '<a :href="to"><slot /></a>' },
      },
    },
  })
  await flushPromises()
  return wrapper
}

describe('teacher AI review rendering', () => {
  beforeEach(() => {
    route = reactive({ query: {} })
    navigateTo = vi.fn(async (destination: { query?: Record<string, string> }) => {
      if (destination.query) route.query = { ...destination.query }
      await nextTick()
    })
    vi.stubGlobal('$fetch', vi.fn())
    vi.stubGlobal('navigateTo', navigateTo)
    vi.stubGlobal('useRoute', () => route)
    vi.stubGlobal('useHead', vi.fn())
    vi.stubGlobal('crypto', { randomUUID: vi.fn(() => 'operation-key') })
    mocks.fetchAiGenerationJobs.mockResolvedValue([
      { id: 'job-1', status: 'completed', succeeded_count: 1, failed_count: 0 },
    ])
    mocks.fetchAiGenerationDrafts.mockResolvedValue([warningE4Draft])
    mocks.fetchAiValidationRuns.mockResolvedValue([warningValidation])
    mocks.fetchCurrentPrincipal.mockResolvedValue({ id: 'teacher-1', tenant_id: 'tenant-1', csrf_token: 'csrf-token' })
    mocks.saveAiCandidateRevision.mockResolvedValue({
      draft_id: 'draft-1', revision_number: 2, validation_run: warningValidation,
    })
    mocks.rejectAiCandidate.mockResolvedValue({
      draft_id: 'draft-1', action: 'reject', revision_number: 1,
      validation_run: warningValidation, accepted_question_version_id: null,
    })
    mocks.acceptAiCandidate.mockResolvedValue({
      draft_id: 'draft-1', action: 'accept', revision_number: 1,
      validation_run: warningValidation, accepted_question_version_id: 'version-1',
    })
    mocks.bulkAcceptAiCandidates.mockResolvedValue({
      items: [{
        draft_id: 'draft-1', action: 'accept', reason: null, revision_number: 1,
        validation_run: warningValidation, accepted_question_version_id: 'version-1',
      }],
    })
    mocks.regenerateAiCandidate.mockResolvedValue({
      id: 'job-regenerated', status: 'ready_for_review',
    })
  })

  afterEach(() => {
    vi.clearAllMocks()
    vi.unstubAllGlobals()
  })

  it('renders jobs with their status and counts, and selects a job', async () => {
    const jobs: TeacherAiGenerationJob[] = [
      { id: 'job-1', subject: 'E2E AI review batch', status: 'completed', succeeded_count: 3, failed_count: 1 },
      { id: 'job-2', subject: 'English practice', status: 'running', succeeded_count: 1, failed_count: 0 },
    ]
    const wrapper = mount(TeacherAiJobList, { props: { jobs, selectedJobId: 'job-1' } })

    expect(wrapper.get('[data-testid="generation-job-job-1"]').text()).toContain('completed')
    expect(wrapper.get('[data-testid="generation-job-job-1"]').text()).toContain('E2E AI review batch')
    expect(wrapper.get('[data-testid="generation-job-job-1"]').text()).toContain('成功 3')
    expect(wrapper.get('[data-testid="generation-job-job-1"]').text()).toContain('失败 1')
    expect(wrapper.get('[data-testid="generation-job-job-1"]').attributes('aria-current')).toBe('true')

    await wrapper.get('[data-testid="generation-job-job-2"]').trigger('click')
    expect(wrapper.emitted('select-job')).toEqual([['job-2']])
  })

  it('keeps the results link and the accepted question version after reloading a variant batch', async () => {
    const source = { assignment_id: 'work', assignment_item_id: 'item' }
    mocks.fetchAiGenerationJobs.mockResolvedValueOnce([{
      id: 'job-1', status: 'completed', variant_source: source, failure_summary: ['variant_source_duplicate'],
    }])
    mocks.fetchAiGenerationDrafts.mockResolvedValueOnce([{
      ...warningE4Draft, teacher_state: 'accepted', accepted_question_version_id: 'version-1',
    }])
    const wrapper = await mountWorkspace()
    expect(wrapper.get('.source-link').attributes('href')).toBe('/teacher/results/work#item-item')
    expect(wrapper.text()).toContain('生成结果与原题重复')
    const link = wrapper.getComponent(TeacherAiCandidateReview).getComponent({ name: 'NuxtLink' })
    expect(link.props('to')).toEqual({
      path: '/teacher', query: { draft: 'version-1', assignment: 'work', item: 'item' }, hash: '#questions',
    })
  })

  it('renders a safe failed batch reason', () => {
    const wrapper = mount(TeacherAiJobList, {
      props: {
        jobs: [{
          id: 'job-failed',
          subject: 'english',
          status: 'failed',
          failed_count: 1,
          failure_summary: ['policy_rule_invalid'],
          failure_details: [{ path: '/', keyword: 'additionalProperties' }],
        }],
      },
    })

    expect(wrapper.get('[data-testid="generation-job-job-failed"]').text()).toContain(
      '原因：评分规则不符合平台要求',
    )
    expect(wrapper.get('[data-testid="generation-job-job-failed"]').text()).toContain(
      '规则：/ · 包含不允许字段',
    )
  })

  it.each([
    ['variant_math_incorrect', '参考答案与独立验算结果不一致', '重新列式'],
    ['variant_math_unverified', '无法根据题干可靠验算', '保留位数和舍入方式'],
    ['variant_reading_incomplete', '部分作答也能得满分', '原文依据和对应分值'],
    ['variant_reading_unverified', '提问与评分结构', '每问需要几条证据'],
    ['variant_reading_inconsistent', '示范答案与评分规则不一致', '证据短语、各项分值和总分'],
    ['variant_target_mismatch', '知识点或作答方向', '要求学生回答的内容'],
  ])('explains %s from current validation findings on a completed job', async (code, reason, advice) => {
    mocks.fetchAiValidationRuns.mockResolvedValueOnce([{
      ...blockedValidation, revision_number: 1,
      findings: [{ code, severity: 'blocked', evidence: {}, remediation: 'Technical detail' }],
    }])
    const wrapper = await mountWorkspace()
    const feedback = wrapper.get('[aria-label="变式题校验反馈"]').text()
    expect(feedback).toContain('不能采纳')
    expect(feedback).toContain(reason)
    expect(feedback).toContain(advice)
    expect(feedback).not.toContain(code)
    expect(wrapper.find('[data-testid="accept-candidate"]').exists()).toBe(false)
  })

  it('summarizes only current blocked drafts without disabling valid siblings', async () => {
    mocks.fetchAiGenerationDrafts.mockResolvedValueOnce([
      warningE4Draft, { ...warningE4Draft, id: 'draft-2', ordinal: 2, revision_number: 2 },
    ])
    const finding = (code: string) => ({ code, severity: 'blocked', evidence: {}, remediation: '' })
    mocks.fetchAiValidationRuns.mockResolvedValueOnce([passedValidation]).mockResolvedValueOnce([{
      ...blockedValidation, draft_id: 'draft-2',
      findings: ['variant_reading_incomplete', 'variant_reading_incomplete', 'unknown-private-code'].map(finding),
    }, {
      ...blockedValidation, draft_id: 'draft-2', revision_number: 1,
      findings: [finding('variant_target_mismatch')],
    }])
    const wrapper = await mountWorkspace()
    const feedback = wrapper.get('[aria-label="变式题校验反馈"]')
    expect(feedback.text()).toContain('其余候选题可以继续审核')
    expect(feedback.findAll('li')).toHaveLength(1)
    expect(feedback.text()).toContain('部分作答也能得满分')
    expect(wrapper.text()).not.toContain('unknown-private-code')
    expect(wrapper.get('[data-testid="accept-candidate"]').attributes('disabled')).toBeUndefined()
  })

  it('uses the same guidance for a blocked candidate and preserves the technical finding', () => {
    const wrapper = mount(TeacherAiCandidateReview, { props: {
      draft: warningE4Draft,
      validation: {
        ...blockedValidation, findings: [{
          code: 'variant_reading_inconsistent', severity: 'blocked', evidence: {}, remediation: 'Technical detail',
        }],
      },
    } })
    const decision = wrapper.get('[data-testid="review-decision"]').text()
    expect(decision).toContain('不能采纳')
    expect(decision).toContain('示范答案与评分规则不一致')
    expect(decision).toContain('证据短语、各项分值和总分')
    expect(decision).not.toContain('Technical detail')
    expect(wrapper.get('[data-testid="validation-finding"]').text()).toContain('variant_reading_inconsistent')
    expect(wrapper.find('[data-testid="accept-candidate"]').exists()).toBe(false)
  })

  it('renders E4 material and blocks acceptance until warning confirmation', async () => {
    const wrapper = mount(TeacherAiCandidateReview, {
      props: { draft: warningE4Draft, validation: warningValidation, busy: false },
    })

    expect(wrapper.get('[data-testid="reading-material"]').text()).toContain('The bridge was closed.')
    expect(wrapper.get('[data-testid="validation-finding"]').text()).toContain('LOW_EVIDENCE')
    expect(wrapper.get('[data-testid="validation-finding"]').text()).toContain('Add a direct quotation')
    expect(wrapper.get('[data-testid="accept-candidate"]').attributes('disabled')).toBeDefined()

    await wrapper.get('input[aria-label="确认 warning 后接受"]').setValue(true)
    expect(wrapper.get('[data-testid="accept-candidate"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="accept-candidate"]').trigger('click')
    expect(wrapper.emitted('accept')).toEqual([[{ confirmWarnings: true }]])
  })

  it('renders a decision-focused workbench with a readable warning conclusion', async () => {
    const wrapper = await mountWorkspace()

    expect(wrapper.get('[data-testid="ai-review-candidate-list"]')).toBeTruthy()
    expect(wrapper.get('[data-testid="ai-review-preview"]')).toBeTruthy()
    expect(wrapper.get('[data-testid="ai-review-decision"]')).toBeTruthy()
    expect(wrapper.get('[data-testid="review-decision-heading"]').text()).toBe('需要教师确认')
    expect(wrapper.get('[data-testid="review-decision-next-step"]').text()).toContain('勾选“我已阅读提醒”')
    expect(wrapper.get('[data-testid="advanced-review-information"]').attributes('open')).toBeUndefined()
  })

  it('shows the student preview, blocked reason, and corrective action before editable internals', () => {
    const wrapper = mount(TeacherAiCandidateReview, {
      props: { draft: warningE4Draft, validation: blockedValidation },
    })

    expect(wrapper.get('[data-testid="review-student-preview"]').text()).toContain('Why was the bridge closed?')
    expect(wrapper.get('[data-testid="review-decision"]').text()).toContain('暂不能接受')
    expect(wrapper.get('[data-testid="review-decision"]').text()).toContain('Resolve this validation finding')
    expect(wrapper.get('[data-testid="review-decision-next-step"]').text()).toContain('修改题目、重新生成或拒绝')
    expect(wrapper.get('[data-testid="blocked-primary-action"]').text()).toContain('修改并重新校验')
    expect(wrapper.get('[data-testid="edit-candidate-details"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="edit-candidate-details"]').text()).toContain('保存后会重新校验')
    expect(wrapper.get('[data-testid="save-revision"]').text()).toContain('保存并重新校验')
    expect(wrapper.get('[data-testid="technical-review-details"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="accept-candidate"]').exists()).toBe(false)
  })

  it('explains that acceptance creates a draft rather than publishing to students', () => {
    const wrapper = mount(TeacherAiCandidateReview, { props: { draft: warningE4Draft, validation: passedValidation } })

    expect(wrapper.get('[data-testid="review-decision"]').text()).toContain('创建题库草稿')
    expect(wrapper.get('[data-testid="review-decision"]').text()).toContain('发布')
    expect(wrapper.get('[data-testid="accept-candidate"]').text()).toBe('接受为题库草稿')
  })

  it('keeps blocked candidates from being accepted and emits a trimmed other rejection detail', async () => {
    const wrapper = mount(TeacherAiCandidateReview, {
      props: { draft: warningE4Draft, validation: { ...warningValidation, status: 'blocked' }, busy: false },
    })

    expect(wrapper.find('[data-testid="accept-candidate"]').exists()).toBe(false)
    expect(wrapper.find('textarea[aria-label="拒绝详情"]').exists()).toBe(false)
    await wrapper.get('select[aria-label="拒绝原因"]').setValue('other')
    await wrapper.get('textarea[aria-label="拒绝详情"]').setValue('  Question wording is ambiguous.  ')
    await wrapper.get('[data-testid="reject-candidate"]').trigger('click')
    expect(wrapper.emitted('reject')).toEqual([['other', 'Question wording is ambiguous.']])
  })

  it.each(['accepted', 'rejected'])('makes %s candidates read-only and hides write controls', async (teacherState) => {
    const wrapper = mount(TeacherAiCandidateReview, {
      props: {
        draft: { ...warningE4Draft, teacher_state: teacherState },
        validation: warningValidation,
        busy: false,
        acceptedQuestionVersionId: teacherState === 'accepted' ? 'version-1' : null,
      },
    })

    expect(wrapper.find('[data-testid="edit-candidate-details"]').exists()).toBe(false)
    expect(wrapper.find('input[aria-label="知识点"]').exists()).toBe(false)
    expect(wrapper.find('textarea[aria-label="题目提示"]').exists()).toBe(false)
    expect(wrapper.find('select[aria-label="拒绝原因"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="save-revision"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="reject-candidate"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="accept-candidate"]').exists()).toBe(false)

    expect(wrapper.emitted('save-revision')).toBeUndefined()
    expect(wrapper.emitted('reject')).toBeUndefined()
    expect(wrapper.emitted('accept')).toBeUndefined()
    expect(wrapper.get('[data-testid="technical-review-details"]').text()).toContain('题型：E4')
    expect(wrapper.get('[data-testid="technical-review-details"]').text()).toContain('目标修订：objective-1')
    expect(wrapper.get('[data-testid="technical-review-details"]').text()).toContain('策略版本：policy-1')

    if (teacherState === 'accepted') {
      expect(wrapper.get('[data-testid="accepted-notice"]').text()).toContain('已创建题库草稿')
      expect(wrapper.get('[data-testid="accepted-question-version-id"]').text()).toContain('version-1')
      expect(wrapper.get('[data-testid="question-bank-link"]').attributes('href')).toBe('/teacher#questions')
    } else {
      expect(wrapper.get('[data-testid="rejected-notice"]').text()).toContain('已拒绝')
    }
  })

  it('offers a rejected candidate regeneration while keeping it immutable', () => {
    const wrapper = mount(TeacherAiCandidateReview, {
      props: {
        draft: { ...warningE4Draft, teacher_state: 'rejected' },
        validation: warningValidation,
      },
    })

    expect(wrapper.get('[data-testid="rejected-notice"]').text()).toContain('已拒绝')
    expect(wrapper.get('[data-testid="regenerate-candidate"]').text()).toContain('重新生成同题型候选题')
    expect(wrapper.find('[data-testid="save-revision"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="accept-candidate"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="reject-candidate"]').exists()).toBe(false)
  })

  it('lets a rejected candidate continue to another pending review candidate', async () => {
    const wrapper = mount(TeacherAiCandidateReview, {
      props: {
        draft: { ...warningE4Draft, teacher_state: 'rejected' },
        validation: warningValidation,
        hasNextReviewCandidate: true,
      },
    })

    await wrapper.get('[data-testid="continue-review-next-candidate"]').trigger('click')

    expect(wrapper.emitted('continue-review')).toEqual([[]])
    expect(wrapper.find('[data-testid="generate-new-ai-batch"]').exists()).toBe(false)
  })

  it('treats an accepted QuestionVersion id as terminal when the draft state is stale', () => {
    const wrapper = mount(TeacherAiCandidateReview, {
      props: {
        draft: warningE4Draft,
        validation: warningValidation,
        acceptedQuestionVersionId: 'version-1',
      },
    })

    expect(wrapper.get('[data-testid="review-decision-heading"]').text()).toBe('已创建题库草稿')
    expect(wrapper.get('[data-testid="accepted-notice"]').text()).toContain('已创建题库草稿')
    expect(wrapper.find('[data-testid="edit-candidate-details"]').exists()).toBe(false)
    expect(wrapper.find('input[aria-label="确认 warning 后接受"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="accept-candidate"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="reject-candidate"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="regenerate-candidate"]').exists()).toBe(false)
  })

  it.each([
    ['blank', '   ', '选择“其他”时，请填写拒绝详情。'],
    ['overlong', 'x'.repeat(501), '拒绝详情不能超过 500 个字符。'],
  ])('validates %s other rejection detail before emitting', async (_caseName, detail, message) => {
    const wrapper = mount(TeacherAiCandidateReview, {
      props: { draft: warningE4Draft, validation: warningValidation, busy: false },
    })

    await wrapper.get('select[aria-label="拒绝原因"]').setValue('other')
    await wrapper.get('textarea[aria-label="拒绝详情"]').setValue(detail)
    await wrapper.get('[data-testid="reject-candidate"]').trigger('click')

    expect(wrapper.get('[data-testid="reject-detail-error"]').text()).toBe(message)
    expect(wrapper.emitted('reject')).toBeUndefined()
  })

  it('keeps malformed rule JSON visible and does not emit a revision', async () => {
    const wrapper = mount(TeacherAiCandidateReview, {
      props: { draft: warningE4Draft, validation: warningValidation, busy: false },
    })

    await wrapper.get('textarea[aria-label="评分规则 JSON"]').setValue('{not valid JSON')
    await wrapper.get('[data-testid="save-revision"]').trigger('click')

    expect(wrapper.get('[role="alert"]').text()).toContain('有效的 JSON 对象')
    expect(wrapper.emitted('save-revision')).toBeUndefined()
  })

  it('resets rejection controls when the selected draft changes', async () => {
    const wrapper = mount(TeacherAiCandidateReview, {
      props: { draft: warningE4Draft, validation: warningValidation, busy: false },
    })

    await wrapper.get('select[aria-label="拒绝原因"]').setValue('other')
    await wrapper.get('textarea[aria-label="拒绝详情"]').setValue('Question wording is ambiguous.')
    await wrapper.setProps({ draft: { ...warningE4Draft, id: 'draft-2' } })

    expect((wrapper.get('select[aria-label="拒绝原因"]').element as HTMLSelectElement).value).toBe('incorrect_answer')
    expect(wrapper.find('textarea[aria-label="拒绝详情"]').exists()).toBe(false)
    await wrapper.get('select[aria-label="拒绝原因"]').setValue('other')
    expect((wrapper.get('textarea[aria-label="拒绝详情"]').element as HTMLTextAreaElement).value).toBe('')
  })

  it('restores the selected job and draft from the route query and syncs draft selection through navigation', async () => {
    const secondDraft = { ...warningE4Draft, id: 'draft-2', ordinal: 2 }
    mocks.fetchAiGenerationDrafts.mockResolvedValue([warningE4Draft, secondDraft])

    const wrapper = await mountWorkspace()

    expect(mocks.fetchAiGenerationJobs).toHaveBeenCalledTimes(1)
    expect(mocks.fetchAiGenerationDrafts).toHaveBeenCalledWith(expect.any(Function), 'job-1')
    expect(wrapper.get('textarea[aria-label="题目提示"]').element).toHaveProperty('value', warningE4Draft.candidate.prompt)

    await wrapper.get('[data-testid="generation-draft-draft-2"]').trigger('click')

    expect(navigateTo).toHaveBeenCalledWith({ query: { job: 'job-1', draft: 'draft-2' } })
  })

  it('shows the lifecycle and a teacher-facing status for every draft in the selected batch', async () => {
    const secondDraft = { ...warningE4Draft, id: 'draft-2', ordinal: 2, teacher_state: 'accepted' as const }
    mocks.fetchAiGenerationDrafts.mockResolvedValue([warningE4Draft, secondDraft])
    mocks.fetchAiValidationRuns.mockImplementation((_request, draftId) => Promise.resolve([
      draftId === 'draft-1' ? warningValidation : { ...warningValidation, draft_id: draftId, status: 'passed' },
    ]))

    const wrapper = await mountWorkspace()

    expect(wrapper.get('[data-testid="ai-review-lifecycle"]').text()).toContain('教师审核')
    expect(wrapper.get('[data-testid="draft-status-draft-1"]').text()).toContain('需确认')
    expect(wrapper.get('[data-testid="draft-status-draft-2"]').text()).toContain('已接受')
  })

  it('uses the count in the bulk acceptance action without selecting blocked drafts', async () => {
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="batch-select-draft-1"]').setValue(true)
    await wrapper.get('[data-testid="batch-warning-draft-1"]').setValue(true)

    expect(wrapper.get('[data-testid="bulk-accept-candidates"]').text()).toContain('接受已选 1 题为题库草稿')
  })

  it('removes a non-current selected draft when its refreshed validation becomes blocked', async () => {
    let secondValidation: TeacherAiValidationRun = { ...passedValidation, draft_id: 'draft-2' }
    const secondDraft = { ...warningE4Draft, id: 'draft-2', ordinal: 2 }
    mocks.fetchAiGenerationDrafts.mockResolvedValue([warningE4Draft, secondDraft])
    mocks.fetchAiValidationRuns.mockImplementation((_request, draftId) => Promise.resolve([
      draftId === 'draft-2' ? secondValidation : passedValidation,
    ]))
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="batch-select-draft-1"]').setValue(true)
    await wrapper.get('[data-testid="generation-draft-draft-2"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="batch-select-draft-2"]').setValue(true)
    expect(wrapper.get('[data-testid="bulk-accept-candidates"]').attributes('disabled')).toBeUndefined()

    secondValidation = { ...blockedValidation, draft_id: 'draft-2', revision_number: 1 }
    await wrapper.get('[data-testid="generation-draft-draft-1"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('已选择 1 道候选题。')
    expect(wrapper.get('[data-testid="bulk-accept-candidates"]').text()).toContain('接受已选 1 题为题库草稿')
    await wrapper.get('[data-testid="bulk-accept-candidates"]').trigger('click')
    await flushPromises()

    expect(mocks.bulkAcceptAiCandidates).toHaveBeenCalledWith(
      expect.any(Function), 'csrf-token', 'job-1', 'operation-key', [{
        draft_id: 'draft-1', expected_revision_number: 1, confirm_warnings: false,
      }],
    )
  })

  it('requires acknowledgement when a non-current selected draft becomes a warning', async () => {
    let secondValidation: TeacherAiValidationRun = { ...passedValidation, draft_id: 'draft-2' }
    const secondDraft = { ...warningE4Draft, id: 'draft-2', ordinal: 2 }
    mocks.fetchAiGenerationDrafts.mockResolvedValue([warningE4Draft, secondDraft])
    mocks.fetchAiValidationRuns.mockImplementation((_request, draftId) => Promise.resolve([
      draftId === 'draft-2' ? secondValidation : passedValidation,
    ]))
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="batch-select-draft-1"]').setValue(true)
    await wrapper.get('[data-testid="generation-draft-draft-2"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="batch-select-draft-2"]').setValue(true)
    expect(wrapper.get('[data-testid="bulk-accept-candidates"]').attributes('disabled')).toBeUndefined()

    secondValidation = { ...warningValidation, draft_id: 'draft-2' }
    await wrapper.get('[data-testid="generation-draft-draft-1"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="bulk-accept-candidates"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="generation-draft-draft-2"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="batch-warning-draft-2"]').setValue(true)

    expect(wrapper.get('[data-testid="bulk-accept-candidates"]').attributes('disabled')).toBeUndefined()
  })

  it('requires a new acknowledgement when a warning has a newer validation run at the same revision', async () => {
    let secondValidation: TeacherAiValidationRun = {
      ...warningValidation, draft_id: 'draft-2', id: 'warning-run-a', revision_number: 1, run_number: 1,
    }
    const secondDraft = { ...warningE4Draft, id: 'draft-2', ordinal: 2 }
    mocks.fetchAiGenerationDrafts.mockResolvedValue([warningE4Draft, secondDraft])
    mocks.fetchAiValidationRuns.mockImplementation((_request, draftId) => Promise.resolve([
      draftId === 'draft-2' ? secondValidation : passedValidation,
    ]))
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="generation-draft-draft-2"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="batch-select-draft-2"]').setValue(true)
    await wrapper.get('[data-testid="batch-warning-draft-2"]').setValue(true)
    expect(wrapper.get('[data-testid="bulk-accept-candidates"]').attributes('disabled')).toBeUndefined()

    secondValidation = { ...secondValidation, id: 'warning-run-b', run_number: 2 }
    await wrapper.get('[data-testid="generation-draft-draft-1"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="bulk-accept-candidates"]').attributes('disabled')).toBeDefined()
  })

  it('loads an initial warning validation before enabling acceptance', async () => {
    const wrapper = await mountWorkspace()

    expect(mocks.fetchAiValidationRuns).toHaveBeenCalledWith(expect.any(Function), 'draft-1')
    expect(wrapper.get('[data-testid="validation-finding"]').text()).toContain('LOW_EVIDENCE')
    expect(wrapper.get('[data-testid="accept-candidate"]').attributes('disabled')).toBeDefined()

    await wrapper.get('input[aria-label="确认 warning 后接受"]').setValue(true)
    expect(wrapper.get('[data-testid="accept-candidate"]').attributes('disabled')).toBeUndefined()
  })

  it('loads an initial blocked validation and keeps acceptance disabled', async () => {
    mocks.fetchAiValidationRuns.mockResolvedValue([{ ...blockedValidation, revision_number: 1 }])

    const wrapper = await mountWorkspace()

    expect(wrapper.get('[data-testid="validation-finding"]').text()).toContain('UNSAFE_CONTENT')
    expect(wrapper.find('[data-testid="accept-candidate"]').exists()).toBe(false)
  })

  it('never allows a blocked draft to enter the batch selection', async () => {
    mocks.fetchAiValidationRuns.mockResolvedValue([{ ...blockedValidation, revision_number: 1 }])

    const wrapper = await mountWorkspace()
    const selection = wrapper.get('[data-testid="batch-select-draft-1"]')

    expect(selection.attributes('disabled')).toBeDefined()
    await selection.setValue(true)
    await wrapper.get('[data-testid="bulk-accept-candidates"]').trigger('click')
    await flushPromises()

    expect(mocks.bulkAcceptAiCandidates).not.toHaveBeenCalled()
  })

  it('requires an explicit per-draft warning acknowledgement before bulk acceptance', async () => {
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="batch-select-draft-1"]').setValue(true)
    expect(wrapper.get('[data-testid="bulk-accept-candidates"]').attributes('disabled')).toBeDefined()

    await wrapper.get('[data-testid="batch-warning-draft-1"]').setValue(true)
    expect(wrapper.get('[data-testid="bulk-accept-candidates"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-testid="bulk-accept-candidates"]').trigger('click')
    await flushPromises()

    expect(mocks.bulkAcceptAiCandidates).toHaveBeenCalledWith(
      expect.any(Function),
      'csrf-token',
      'job-1',
      'operation-key',
      [{
        draft_id: 'draft-1',
        expected_revision_number: 1,
        confirm_warnings: true,
      }],
    )
  })

  it('changes accepted state only after a successful bulk response', async () => {
    let resolveBulk!: (result: {
      items: Array<{
        draft_id: string
        action: 'accept'
        reason: null
        revision_number: number
        validation_run: TeacherAiValidationRun
        accepted_question_version_id: string
      }>
    }) => void
    mocks.bulkAcceptAiCandidates.mockReturnValue(new Promise((resolve) => { resolveBulk = resolve }))
    mocks.fetchAiGenerationDrafts
      .mockResolvedValueOnce([warningE4Draft])
      .mockResolvedValueOnce([{ ...warningE4Draft, teacher_state: 'accepted' }])
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="batch-select-draft-1"]').setValue(true)
    await wrapper.get('[data-testid="batch-warning-draft-1"]').setValue(true)
    await wrapper.get('[data-testid="bulk-accept-candidates"]').trigger('click')
    await nextTick()

    expect(wrapper.find('[data-testid="accepted-notice"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="bulk-accept-candidates"]').attributes('disabled')).toBeDefined()

    resolveBulk({
      items: [{
        draft_id: 'draft-1',
        action: 'accept',
        reason: null,
        revision_number: 1,
        validation_run: warningValidation,
        accepted_question_version_id: 'version-batch-1',
      }],
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="accepted-notice"]').text()).toContain('已创建题库草稿')
    expect(wrapper.get('[data-testid="accepted-question-version-id"]').text()).toContain('version-batch-1')
  })

  it('keeps confirmed batch success and retry recovery across same-job draft navigation', async () => {
    const secondDraft = {
      ...warningE4Draft,
      id: 'draft-2',
      ordinal: 2,
      candidate: { ...warningE4Draft.candidate, prompt: 'Second prompt' },
    }
    let resolveBulk!: (result: {
      items: Array<{
        draft_id: string
        action: 'accept'
        reason: null
        revision_number: number
        validation_run: TeacherAiValidationRun
        accepted_question_version_id: string
      }>
    }) => void
    let resolveNavigationDrafts!: (drafts: TeacherAiDraft[]) => void
    let draftFetchCount = 0
    mocks.bulkAcceptAiCandidates.mockReturnValue(new Promise((resolve) => { resolveBulk = resolve }))
    mocks.fetchAiGenerationDrafts.mockImplementation(() => {
      draftFetchCount += 1
      if (draftFetchCount === 1) return Promise.resolve([warningE4Draft, secondDraft])
      if (draftFetchCount === 2) {
        return new Promise((resolve) => { resolveNavigationDrafts = resolve })
      }
      return Promise.resolve([warningE4Draft, secondDraft])
    })
    mocks.fetchAiValidationRuns.mockImplementation((_request, draftId: string) => Promise.resolve([{
      ...warningValidation,
      draft_id: draftId,
    }]))
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="batch-select-draft-1"]').setValue(true)
    await wrapper.get('[data-testid="batch-warning-draft-1"]').setValue(true)
    await wrapper.get('[data-testid="bulk-accept-candidates"]').trigger('click')
    await wrapper.get('[data-testid="generation-draft-draft-2"]').trigger('click')
    await flushPromises()

    resolveBulk({
      items: [{
        draft_id: 'draft-1',
        action: 'accept',
        reason: null,
        revision_number: 1,
        validation_run: warningValidation,
        accepted_question_version_id: 'version-batch-1',
      }],
    })
    await flushPromises()
    resolveNavigationDrafts([warningE4Draft, secondDraft])
    await flushPromises()

    await wrapper.get('[data-testid="generation-draft-draft-1"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="accepted-notice"]').text()).toContain('已创建题库草稿')
    expect(wrapper.get('[data-testid="accepted-question-version-id"]').text()).toContain('version-batch-1')
    expect(wrapper.find('[data-testid="regenerate-candidate"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="retry-refresh"]').exists()).toBe(true)
  })

  it('reuses the batch idempotency key while selection, revision, and confirmation intent is unchanged', async () => {
    vi.mocked(crypto.randomUUID)
      .mockReturnValueOnce('batch-key-1')
      .mockReturnValueOnce('batch-key-2')
    mocks.bulkAcceptAiCandidates.mockRejectedValue({ statusCode: 503 })
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="batch-select-draft-1"]').setValue(true)
    await wrapper.get('[data-testid="batch-warning-draft-1"]').setValue(true)
    await wrapper.get('[data-testid="bulk-accept-candidates"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="bulk-accept-candidates"]').trigger('click')
    await flushPromises()

    expect(mocks.bulkAcceptAiCandidates).toHaveBeenCalledTimes(2)
    expect(mocks.bulkAcceptAiCandidates.mock.calls.map(call => call[3])).toEqual([
      'batch-key-1',
      'batch-key-1',
    ])
    expect(wrapper.get('[role="alert"]').text()).toBe('AI 出题审核服务暂时不可用，请稍后重试。')
  })

  it('regenerates only pending review candidates and routes to the returned job', async () => {
    const wrapper = await mountWorkspace()

    expect(wrapper.get('[data-testid="regenerate-candidate"]').exists()).toBe(true)
    await wrapper.get('[data-testid="regenerate-candidate"]').trigger('click')
    await flushPromises()

    expect(mocks.regenerateAiCandidate).toHaveBeenCalledWith(
      expect.any(Function), 'csrf-token', 'draft-1', 'operation-key',
    )
    expect(navigateTo).toHaveBeenCalledWith({ query: { job: 'job-regenerated' } })

    const terminal = mount(TeacherAiCandidateReview, {
      props: {
        draft: { ...warningE4Draft, teacher_state: 'accepted' },
        validation: warningValidation,
      },
    })
    expect(terminal.find('[data-testid="regenerate-candidate"]').exists()).toBe(false)
  })

  it('regenerates a rejected source draft and preserves its audit state', async () => {
    mocks.fetchAiGenerationDrafts.mockResolvedValue([
      { ...warningE4Draft, teacher_state: 'rejected' },
    ])
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="regenerate-candidate"]').trigger('click')
    await flushPromises()

    expect(mocks.regenerateAiCandidate).toHaveBeenCalledWith(
      expect.any(Function), 'csrf-token', 'draft-1', 'operation-key',
    )
    expect(navigateTo).toHaveBeenCalledWith({ query: { job: 'job-regenerated' } })
    expect(wrapper.get('[data-testid="rejected-notice"]').text()).toContain('已拒绝')
  })

  it('continues from a rejected draft to the next pending review candidate without a write', async () => {
    const nextDraft = {
      ...warningE4Draft,
      id: 'draft-2',
      ordinal: 2,
      candidate: { ...warningE4Draft.candidate, prompt: 'Second prompt' },
    }
    mocks.fetchAiGenerationDrafts.mockResolvedValue([
      { ...warningE4Draft, teacher_state: 'rejected' },
      nextDraft,
    ])
    mocks.fetchAiValidationRuns.mockImplementation((_request, draftId: string) => Promise.resolve([{
      ...warningValidation,
      draft_id: draftId,
    }]))
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="continue-review-next-candidate"]').trigger('click')
    await flushPromises()

    expect(navigateTo).toHaveBeenCalledWith({ query: { job: 'job-1', draft: 'draft-2' } })
    expect(mocks.regenerateAiCandidate).not.toHaveBeenCalled()
  })

  it('offers a new batch when a rejected batch has no pending review candidate', async () => {
    mocks.fetchAiGenerationDrafts.mockResolvedValue([
      { ...warningE4Draft, teacher_state: 'rejected' },
    ])
    const wrapper = await mountWorkspace()

    expect(wrapper.get('[data-testid="generate-new-ai-batch"]').attributes('href')).toBe('/teacher/ai-questions/new')
    expect(wrapper.find('[data-testid="continue-review-next-candidate"]').exists()).toBe(false)
  })

  it('uses a fresh regeneration key after returning to the source draft from a successful job', async () => {
    vi.mocked(crypto.randomUUID)
      .mockReturnValueOnce('regeneration-key-1')
      .mockReturnValueOnce('regeneration-key-2')
    mocks.fetchAiGenerationJobs.mockResolvedValue([
      { id: 'job-1', status: 'completed', succeeded_count: 1, failed_count: 0 },
      { id: 'job-regenerated-1', status: 'completed', succeeded_count: 0, failed_count: 0 },
      { id: 'job-regenerated-2', status: 'completed', succeeded_count: 0, failed_count: 0 },
    ])
    mocks.fetchAiGenerationDrafts.mockImplementation((_request, jobId) => (
      jobId === 'job-1' ? Promise.resolve([warningE4Draft]) : Promise.resolve([])
    ))
    mocks.regenerateAiCandidate
      .mockResolvedValueOnce({ id: 'job-regenerated-1', status: 'ready_for_review' })
      .mockResolvedValueOnce({ id: 'job-regenerated-2', status: 'ready_for_review' })
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="regenerate-candidate"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="generation-job-job-1"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="regenerate-candidate"]').trigger('click')
    await flushPromises()

    expect(mocks.regenerateAiCandidate.mock.calls.map(call => [call[2], call[3]])).toEqual([
      ['draft-1', 'regeneration-key-1'],
      ['draft-1', 'regeneration-key-2'],
    ])
    expect(navigateTo).toHaveBeenCalledWith({ query: { job: 'job-regenerated-1' } })
    expect(navigateTo).toHaveBeenCalledWith({ query: { job: 'job-regenerated-2' } })
  })

  it('retains a regeneration key only while the request outcome is unknown', async () => {
    vi.mocked(crypto.randomUUID)
      .mockReturnValueOnce('regeneration-key-1')
      .mockReturnValueOnce('regeneration-key-2')
    mocks.regenerateAiCandidate
      .mockRejectedValueOnce(new TypeError('fetch failed'))
      .mockRejectedValueOnce({ statusCode: 409 })
      .mockResolvedValueOnce({ id: 'job-regenerated', status: 'ready_for_review' })
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="regenerate-candidate"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="regenerate-candidate"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="regenerate-candidate"]').trigger('click')
    await flushPromises()

    expect(mocks.regenerateAiCandidate.mock.calls.map(call => call[3])).toEqual([
      'regeneration-key-1',
      'regeneration-key-1',
      'regeneration-key-2',
    ])
  })

  it.each(['accepted', 'rejected'])('enforces pending review again in workspace handlers for %s drafts', async (teacherState) => {
    mocks.fetchAiGenerationDrafts.mockResolvedValue([{ ...warningE4Draft, teacher_state: teacherState }])
    const wrapper = await mountWorkspace()
    const review = wrapper.getComponent(TeacherAiCandidateReview)

    review.vm.$emit('save-revision', warningE4Draft.candidate)
    review.vm.$emit('reject', 'duplicate', '')
    review.vm.$emit('accept', { confirmWarnings: true })
    await flushPromises()

    expect(mocks.saveAiCandidateRevision).not.toHaveBeenCalled()
    expect(mocks.rejectAiCandidate).not.toHaveBeenCalled()
    expect(mocks.acceptAiCandidate).not.toHaveBeenCalled()
    expect(crypto.randomUUID).not.toHaveBeenCalled()
  })

  it('preserves the accepted QuestionVersion id through refresh and links to the question bank', async () => {
    mocks.fetchAiGenerationDrafts
      .mockResolvedValueOnce([warningE4Draft])
      .mockResolvedValueOnce([{ ...warningE4Draft, teacher_state: 'accepted' }])
    const wrapper = await mountWorkspace()

    await wrapper.get('input[aria-label="确认 warning 后接受"]').setValue(true)
    await wrapper.get('[data-testid="accept-candidate"]').trigger('click')
    await flushPromises()

    expect(mocks.acceptAiCandidate).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[data-testid="accepted-notice"]').text()).toContain('已创建题库草稿')
    expect(wrapper.get('[data-testid="accepted-question-version-id"]').text()).toContain('version-1')
    expect(wrapper.get('[data-testid="question-bank-link"]').attributes('href')).toBe('/teacher#questions')
  })

  it('maps rejection_detail_required to an owned validation message instead of a conflict', async () => {
    mocks.rejectAiCandidate.mockRejectedValue({
      statusCode: 409,
      data: { detail: { code: 'rejection_detail_required' } },
    })
    const wrapper = await mountWorkspace()

    wrapper.getComponent(TeacherAiCandidateReview).vm.$emit('reject', 'other', '')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toBe('选择“其他”时，请填写拒绝详情。')
    expect(wrapper.text()).not.toContain('候选题状态已变更')
  })

  it('reloads the selected draft after a revision conflict instead of retaining stale edits', async () => {
    mocks.saveAiCandidateRevision.mockRejectedValue({ data: { detail: { code: 'review_revision_conflict' } } })
    mocks.fetchAiGenerationDrafts
      .mockResolvedValueOnce([warningE4Draft])
      .mockResolvedValueOnce([{ ...warningE4Draft, revision_number: 2, candidate: { ...warningE4Draft.candidate, prompt: 'Latest server prompt' } }])
    mocks.fetchAiValidationRuns
      .mockResolvedValueOnce([warningValidation])
      .mockResolvedValueOnce([blockedValidation, warningValidation])
    const wrapper = await mountWorkspace()

    await wrapper.get('textarea[aria-label="题目提示"]').setValue('Stale local prompt')
    await wrapper.get('[data-testid="save-revision"]').trigger('click')
    await flushPromises()

    expect(mocks.fetchAiGenerationDrafts).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('候选已被更新，已加载最新修订。')
    expect(wrapper.get('textarea[aria-label="题目提示"]').element).toHaveProperty('value', 'Latest server prompt')
    expect(wrapper.get('[data-testid="validation-finding"]').text()).toContain('UNSAFE_CONTENT')
    expect(wrapper.text()).not.toContain('LOW_EVIDENCE')
  })

  it('keeps a confirmed revision when the immediate refresh still returns the prior revision', async () => {
    const blockedRevisionOne = { ...blockedValidation, revision_number: 1 }
    const passedRevisionTwo = {
      ...warningValidation,
      id: 'validation-passed',
      revision_number: 2,
      run_number: 2,
      status: 'passed' as const,
      findings: [],
    }
    mocks.fetchAiGenerationDrafts
      .mockResolvedValueOnce([warningE4Draft])
      .mockResolvedValueOnce([warningE4Draft])
    mocks.fetchAiValidationRuns.mockResolvedValue([blockedRevisionOne])
    mocks.saveAiCandidateRevision.mockResolvedValue({
      draft_id: 'draft-1', revision_number: 2, validation_run: passedRevisionTwo,
    })
    const wrapper = await mountWorkspace()

    await wrapper.get('textarea[aria-label="评分规则 JSON"]').setValue('{"expected":6}')
    await wrapper.get('[data-testid="save-revision"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('校验状态：passed')
    expect(wrapper.text()).toContain('操作已成功，但最新审核状态暂时无法刷新。请重试刷新。')
    expect(wrapper.get('textarea[aria-label="评分规则 JSON"]').element).toHaveProperty('value', '{\n  "expected": 6\n}')
  })

  it('locks writes while obtaining CSRF, uses one idempotency key, and refreshes after success', async () => {
    let resolvePrincipal!: (principal: { id: string; tenant_id: string; csrf_token: string }) => void
    mocks.fetchCurrentPrincipal.mockReturnValue(new Promise((resolve) => { resolvePrincipal = resolve }))
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="save-revision"]').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="save-revision"]').attributes('disabled')).toBeDefined()

    resolvePrincipal({ id: 'teacher-1', tenant_id: 'tenant-1', csrf_token: 'csrf-token' })
    await flushPromises()

    expect(mocks.saveAiCandidateRevision).toHaveBeenCalledWith(
      expect.any(Function), 'csrf-token', 'draft-1', 'operation-key', 1, warningE4Draft.candidate,
    )
    expect(crypto.randomUUID).toHaveBeenCalledTimes(1)
    expect(mocks.fetchAiGenerationDrafts).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[data-testid="save-revision"]').attributes('disabled')).toBeUndefined()
  })

  it('lets newer URL navigation win over an older write refresh', async () => {
    let resolveOldRefresh!: (drafts: TeacherAiDraft[]) => void
    const jobBDraft = {
      ...warningE4Draft,
      id: 'draft-b',
      candidate: { ...warningE4Draft.candidate, prompt: 'Job B prompt' },
    }
    let jobACalls = 0
    mocks.fetchAiGenerationJobs.mockResolvedValue([
      { id: 'job-1', status: 'completed' },
      { id: 'job-2', status: 'completed' },
    ])
    mocks.fetchAiGenerationDrafts.mockImplementation((_request, jobId: string) => {
      if (jobId === 'job-2') return Promise.resolve([jobBDraft])
      jobACalls += 1
      return jobACalls === 1
        ? Promise.resolve([warningE4Draft])
        : new Promise((resolve) => { resolveOldRefresh = resolve })
    })
    mocks.fetchAiValidationRuns.mockImplementation((_request, draftId: string) => Promise.resolve([
      { ...warningValidation, draft_id: draftId },
    ]))
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="save-revision"]').trigger('click')
    await flushPromises()
    await navigateTo({ query: { job: 'job-2', draft: 'draft-b' } })
    await flushPromises()

    expect(wrapper.get('textarea[aria-label="题目提示"]').element).toHaveProperty('value', 'Job B prompt')
    resolveOldRefresh([warningE4Draft])
    await flushPromises()

    expect(route.query).toEqual({ job: 'job-2', draft: 'draft-b' })
    expect(wrapper.get('textarea[aria-label="题目提示"]').element).toHaveProperty('value', 'Job B prompt')
  })

  it('does not let an older write completion cancel a newer deep-link load', async () => {
    let resolveMutation!: (result: {
      draft_id: string
      revision_number: number
      validation_run: TeacherAiValidationRun
    }) => void
    let resolveJobBDrafts!: (drafts: TeacherAiDraft[]) => void
    const jobBDraft = {
      ...warningE4Draft,
      id: 'draft-b',
      candidate: { ...warningE4Draft.candidate, prompt: 'Newest Job B prompt' },
    }
    mocks.fetchAiGenerationJobs.mockResolvedValue([
      { id: 'job-1', status: 'completed' },
      { id: 'job-2', status: 'completed' },
    ])
    mocks.fetchAiGenerationDrafts.mockImplementation((_request, jobId: string) => jobId === 'job-2'
      ? new Promise((resolve) => { resolveJobBDrafts = resolve })
      : Promise.resolve([warningE4Draft]))
    mocks.fetchAiValidationRuns.mockImplementation((_request, draftId: string) => Promise.resolve([
      { ...warningValidation, draft_id: draftId },
    ]))
    mocks.saveAiCandidateRevision.mockReturnValue(new Promise((resolve) => { resolveMutation = resolve }))
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="save-revision"]').trigger('click')
    await flushPromises()
    await navigateTo({ query: { job: 'job-2', draft: 'draft-b' } })
    await flushPromises()

    resolveMutation({ draft_id: 'draft-1', revision_number: 2, validation_run: warningValidation })
    await flushPromises()
    resolveJobBDrafts([jobBDraft])
    await flushPromises()

    expect(route.query).toEqual({ job: 'job-2', draft: 'draft-b' })
    expect(wrapper.get('textarea[aria-label="题目提示"]').element).toHaveProperty('value', 'Newest Job B prompt')
    expect(wrapper.text()).not.toContain('正在加载 AI 出题审核数据')
  })

  it('keeps mutation success and retries only refresh after a 503', async () => {
    mocks.fetchAiGenerationDrafts
      .mockResolvedValueOnce([warningE4Draft])
      .mockRejectedValueOnce({ statusCode: 503 })
      .mockResolvedValueOnce([{ ...warningE4Draft, revision_number: 2 }])
    mocks.fetchAiValidationRuns
      .mockResolvedValueOnce([warningValidation])
      .mockResolvedValueOnce([{ ...warningValidation, revision_number: 2 }])
    const wrapper = await mountWorkspace()

    await wrapper.get('[data-testid="save-revision"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('候选修订已保存。')
    expect(wrapper.text()).toContain('操作已成功，但最新审核状态暂时无法刷新。')
    expect(wrapper.get('[data-testid="retry-refresh"]').exists()).toBe(true)
    expect(mocks.saveAiCandidateRevision).toHaveBeenCalledTimes(1)
    expect(crypto.randomUUID).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[data-testid="save-revision"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="accept-candidate"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="reject-candidate"]').attributes('disabled')).toBeDefined()

    await wrapper.get('[data-testid="save-revision"]').trigger('click')
    await flushPromises()
    expect(mocks.saveAiCandidateRevision).toHaveBeenCalledTimes(1)
    expect(crypto.randomUUID).toHaveBeenCalledTimes(1)

    await wrapper.get('[data-testid="retry-refresh"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="retry-refresh"]').exists()).toBe(false)
    expect(mocks.saveAiCandidateRevision).toHaveBeenCalledTimes(1)
    expect(crypto.randomUUID).toHaveBeenCalledTimes(1)
  })

  it.each([
    [{ statusCode: 404 }, '未找到所选的 AI 出题批次或候选题。'],
    [{ status: 429 }, '请求过于频繁，请稍后重试。'],
    [{ response: { status: 503 } }, 'AI 出题审核服务暂时不可用，请稍后重试。'],
    [new TypeError('fetch failed'), '网络连接异常，请检查网络后重试。'],
  ])('keeps the last successful data when refresh fails with a public error', async (error, publicMessage) => {
    const wrapper = await mountWorkspace()
    mocks.fetchAiGenerationJobs.mockRejectedValueOnce(error)

    route.query = { ...route.query }
    await flushPromises()

    expect(wrapper.get('textarea[aria-label="题目提示"]').element).toHaveProperty(
      'value', warningE4Draft.candidate.prompt,
    )
    expect(wrapper.get('[role="alert"]').text()).toContain(publicMessage)
  })

  it.each([
    [{ statusCode: 401, message: 'GET /private/session bearer-secret' }, '登录会话已过期，请重新登录。'],
    [{ statusCode: 409, message: 'database revision internals' }, '候选题状态已变更，请刷新后重试。'],
    [{ statusCode: 500, message: 'postgres password=secret' }, '暂时无法读取 AI 出题审核数据，请稍后重试。'],
    [new Error('internal signing key: secret'), '暂时无法读取 AI 出题审核数据，请稍后重试。'],
  ])('maps unexpected failures to owned localized messages', async (error, publicMessage) => {
    mocks.fetchAiGenerationJobs.mockRejectedValue(error)

    const wrapper = await mountWorkspace()

    expect(wrapper.get('[role="alert"]').text()).toBe(publicMessage)
    expect(wrapper.text()).not.toContain('secret')
    expect(wrapper.text()).not.toContain('database revision internals')
  })

  it('renders the dedicated teacher route shell and page title', () => {
    const wrapper = mount(TeacherAiQuestionsPage, {
      global: {
        stubs: {
          LogoutButton: true,
          NuxtLink: { template: '<a><slot /></a>' },
          TeacherWorkbenchNav: true,
        },
      },
    })

    expect(wrapper.get('main').classes()).toContain('teacher-workbench')
    expect(wrapper.get('aside').classes()).toContain('teacher-workbench__sidebar')
    expect(wrapper.get('.teacher-workbench__content').exists()).toBe(true)
    expect(wrapper.text()).toContain('AI 出题审核')
    expect(useHead).toHaveBeenCalledWith({ title: 'AI 出题审核' })
  })
})
