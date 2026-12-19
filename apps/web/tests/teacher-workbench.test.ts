import { readFileSync } from 'node:fs'

import { describe, expect, it } from 'vitest'

import {
  getTeacherModule,
  isAssignmentDraftReady,
  isQuestionDraftReady,
  teacherModules
} from '../app/lib/teacher-workbench'

describe('teacher workbench UI contract', () => {
  it('renders desktop navigation inside the workbench sidebar shell', () => {
    const teacherPage = readFileSync(new URL('../app/pages/teacher/index.vue', import.meta.url), 'utf8')

    expect(teacherPage).toContain('<aside class="teacher-workbench__sidebar">')
    expect(teacherPage).toContain('<section class="teacher-workbench__content">')
    expect(teacherPage).toContain('<TeacherWorkbenchNav :active-module="activeModule" />')
  })

  it('keeps the review queue inside the teacher workbench shell', () => {
    const reviewPage = readFileSync(new URL('../app/pages/teacher/reviews.vue', import.meta.url), 'utf8')

    expect(reviewPage).toContain('<main class="teacher-workbench">')
    expect(reviewPage).toContain('<aside class="teacher-workbench__sidebar">')
    expect(reviewPage).toContain('<section class="teacher-workbench__content">')
    expect(reviewPage).toContain('<TeacherWorkbenchNav active-module="reviews" />')
  })

  it('keeps the student appeals queue inside the teacher workbench shell', () => {
    const appealsPage = readFileSync(new URL('../app/pages/teacher/appeals.vue', import.meta.url), 'utf8')

    expect(appealsPage).toContain('<main class="teacher-workbench">')
    expect(appealsPage).toContain('<aside class="teacher-workbench__sidebar">')
    expect(appealsPage).toContain('<section class="teacher-workbench__content">')
    expect(appealsPage).toContain('<TeacherWorkbenchNav active-module="requests" />')
    expect(appealsPage).toContain('<div class="shell teacher-page">')
  })

  it('renders the selected class roster with an empty state', () => {
    const teacherPage = readFileSync(new URL('../app/pages/teacher/index.vue', import.meta.url), 'utf8')

    expect(teacherPage).toContain('@click="selectRosterClass(classroom.id)"')
    expect(teacherPage).toContain('班级学生')
    expect(teacherPage).toContain('v-for="student in rosterStudents"')
    expect(teacherPage).toContain('该班暂未录入学生。')
  })

  it('offers editing and confirmed removal for roster students', () => {
    const teacherPage = readFileSync(new URL('../app/pages/teacher/index.vue', import.meta.url), 'utf8')

    expect(teacherPage).toContain('编辑姓名')
    expect(teacherPage).toContain('移出班级')
    expect(teacherPage).toContain('window.confirm')
    expect(teacherPage).toContain('updateTeacherRosterStudent')
    expect(teacherPage).toContain('removeTeacherRosterStudent')
  })

  it('offers secure per-student and batch activation-code downloads only in the roster', () => {
    const teacherPage = readFileSync(new URL('../app/pages/teacher/index.vue', import.meta.url), 'utf8')

    expect(teacherPage).toContain('为全部未激活学生生成激活码')
    expect(teacherPage).toContain('issueRosterActivations([student])')
    expect(teacherPage).toContain('激活码仅可下载一次')
  })

  it('mounts the workbench navigation and live workspace modules on the teacher route', () => {
    const teacherPage = readFileSync(new URL('../app/pages/teacher/index.vue', import.meta.url), 'utf8')
    const overview = readFileSync(new URL('../app/components/teacher/TeacherOverview.vue', import.meta.url), 'utf8')
    const navigation = readFileSync(new URL('../app/components/teacher/TeacherWorkbenchNav.vue', import.meta.url), 'utf8')

    expect(teacherPage).toContain('<TeacherWorkbenchNav')
    expect(teacherPage).toContain('<TeacherOverview')
    expect(teacherPage).toContain('<TeacherQuestionWorkspace')
    expect(teacherPage).toContain('<TeacherAssignmentWorkspace')
    expect(teacherPage).toContain("activeModule === 'roster'")
    expect(teacherPage).toContain("watch(() => route.hash, syncModuleFromHash, { immediate: true })")
    expect(teacherPage).not.toContain("addEventListener('hashchange'")
    expect(teacherPage).toContain(':review-count="reviewCount"')
    expect(teacherPage).toContain('aria-label="作业学科"')
    expect(teacherPage).toContain('作业题目编排')
    expect(teacherPage).toContain('student-preview-heading')
    expect(teacherPage).toContain('question_version_ids')
    expect(teacherPage).toContain('updateAssignment')
    expect(teacherPage).not.toContain('addAssignmentItem')
    expect(overview).toContain('reviewCount: number')
    expect(overview).toContain("emit('open-module', 'roster')")
    expect(overview).not.toContain("value: '36'")
    expect(navigation).toContain("module === 'reviews'")
    expect(navigation).toContain("return '/teacher/reviews'")
  })

  it('exposes the AI review module in the stable teacher navigation order', () => {
    expect(teacherModules.map((module) => module.id)).toEqual([
      'overview', 'reviews', 'ai_questions', 'questions', 'assignments', 'roster', 'requests'
    ])
  })

  it('routes AI review navigation to its dedicated teacher page', () => {
    const navigation = readFileSync(new URL('../app/components/teacher/TeacherWorkbenchNav.vue', import.meta.url), 'utf8')

    expect(navigation).toContain("module === 'ai_questions'")
    expect(navigation).toContain("return '/teacher/ai-questions'")
  })

  it('routes hash-based workbench modules back to the teacher route', () => {
    const navigation = readFileSync(new URL('../app/components/teacher/TeacherWorkbenchNav.vue', import.meta.url), 'utf8')

    expect(navigation).toContain('return `/teacher#${module}`')
    expect(navigation).not.toContain('return { hash: `#${module}` }')
  })

  it('requires the visible question creation fields', () => {
    expect(isQuestionDraftReady({ title: '', prompt: '计算 2 + 3', questionType: 'math', answer: '5' })).toBe(false)
    expect(isQuestionDraftReady({ title: '加法练习', prompt: '   ', questionType: 'math', answer: '5' })).toBe(false)
    expect(isQuestionDraftReady({ title: '加法练习', prompt: '计算 2 + 3', questionType: '', answer: '5' })).toBe(false)
    expect(isQuestionDraftReady({ title: '加法练习', prompt: '计算 2 + 3', questionType: 'math', answer: '5' })).toBe(true)
  })

  it('guides English question authoring and keeps raw JSON behind an explicit advanced mode', () => {
    const teacherPage = readFileSync(new URL('../app/pages/teacher/index.vue', import.meta.url), 'utf8')

    expect(teacherPage).toContain('可接受答案')
    expect(teacherPage).toContain('词元')
    expect(teacherPage).toContain('启用语法反馈')
    expect(teacherPage).toContain('评分点')
    expect(teacherPage).toContain('高级 JSON 模式')
    expect(teacherPage).toContain('fetchQuestionPolicyCatalog')
    expect(teacherPage).toContain('buildEnglishQuestionRule')
    expect(teacherPage).toContain('加载建议测试')
    expect(teacherPage).toContain('刷新测试预览')
    expect(teacherPage).toContain('使用高级 JSON 输入')
    expect(teacherPage).toContain('学生答案协议（JSON）')
    expect(teacherPage).toContain('系统生成的判定证据')
    expect(teacherPage).toContain('answerText')
    expect(teacherPage).toContain("question_type === 'M2'")
    expect(teacherPage).toContain("policy_version === '2'")
    expect(teacherPage).toContain('value="invalid_ast"')
    expect(teacherPage).toContain('value="invalid_mathjson"')
    expect(teacherPage).toContain('value="resource_limit"')
    expect(teacherPage).toContain("question_type === 'E3'")
    expect(teacherPage).toContain("question_type === 'E4'")
    expect(teacherPage).not.toContain('aria-label="学生答案 JSON"')
    expect(teacherPage).not.toContain('aria-label="预期证据 JSON"')
    expect(teacherPage).toMatch(/<div class="actions">\s+<button class="button secondary" :disabled="saving" type="button" @click="refreshTestCasePreview\(\)">/)
    expect(teacherPage).toContain('watch(() => selectedVersionId.value')
    expect(teacherPage).toContain('suggestedTestCases.value = []')
    expect(teacherPage).toContain('clearTestCasePreview()')
    expect(teacherPage).toContain('previewedVersionId')
    expect(teacherPage).toContain('const versionId = selectedVersionId.value')
    expect(teacherPage).toContain('if (selectedVersionId.value !== versionId) return')
  })

  it('requires the visible assignment creation fields', () => {
    expect(isAssignmentDraftReady({ title: '周末练习', className: '', dueAt: '2026-07-21T18:00', allowLate: false })).toBe(false)
    expect(isAssignmentDraftReady({ title: '周末练习', className: '三年级 2 班', dueAt: '', allowLate: false })).toBe(false)
    expect(isAssignmentDraftReady({ title: '周末练习', className: '三年级 2 班', dueAt: '2026-07-21T18:00', allowLate: true })).toBe(true)
  })

  it('resolves overview actions to a visible navigation module without sample queue counts', () => {
    expect(getTeacherModule('reviews')).toMatchObject({ label: '复核队列' })
    expect(getTeacherModule('questions')).toMatchObject({ label: '题库' })
    expect(getTeacherModule('assignments')).toMatchObject({ label: '作业' })
    expect(getTeacherModule('requests')).toMatchObject({ label: '学生申请' })
    expect(getTeacherModule('ai_questions')).toMatchObject({ label: 'AI 出题审核' })
  })

  it('rejects whitespace-only question answers', () => {
    expect(isQuestionDraftReady({
      title: '加法练习', prompt: '计算 2 + 3', questionType: 'math', answer: '   '
    })).toBe(false)
  })

  it('does not make late-submission choice a prerequisite for an assignment draft', () => {
    const base = { title: '周末练习', className: '三年级 2 班', dueAt: '2026-07-21T18:00' }
    expect(isAssignmentDraftReady({ ...base, allowLate: false })).toBe(true)
    expect(isAssignmentDraftReady({ ...base, allowLate: true })).toBe(true)
  })
})
