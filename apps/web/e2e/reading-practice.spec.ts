import { expect, test, type Page } from '@playwright/test'

async function signIn(page: Page, role: 'student' | 'teacher') {
  const response = await page.request.post('/api/auth/e2e-session', {
    headers: { 'X-E2E-Token': `e2e-${role}-token` },
  })
  expect(response.ok()).toBe(true)
}

test('reading assistance is opt-in, flags uncertainty and keeps the teacher decision intact', async ({ page }) => {
  await signIn(page, 'teacher')
  const task = {
    id: 'task-one', question_type: 'E4', reason: 'needs_review', student_name: '学生甲',
    assignment_title: '阅读理解 · 细节辨析', position: 3, submitted_late: false, assignment_id: 'assignment-one',
  }
  await page.route('**/api/core/v1/review-tasks', route => route.fulfill({ json: { review_tasks: [task] } }))
  const detail = {
    ...task, status: 'open', version: 4, reading_assist_available: true,
    reading_material: 'Mia borrowed two books on Monday. Leo borrowed five books on Tuesday.',
    prompt: 'How many books did Mia and Leo each borrow?',
    grading: { score: 0, max_score: 1 }, answer: { text: 'Mia got two books. Leo borrowed four.' },
  }
  await page.route('**/api/core/v1/review-tasks/task-one', route => route.fulfill({ json: detail }))
  const context = {
    focus: 'quantity', action: 'borrowed', condition: null, cause: null,
  }
  let analyses = 0
  await page.route('**/api/core/v1/review-tasks/task-one/reading-assistance', route => {
    analyses++
    expect(route.request().method()).toBe('POST')
    expect(route.request().headers()['x-csrf-token']).toBeTruthy()
    expect(route.request().postDataJSON()).toEqual({ version: 4 })
    return route.fulfill({ json: {
      schema_version: 'reading-evidence-v2', task_id: task.id, version: 4, requires_review: true, model: 'cross-encoder/nli-deberta-v3-small',
      points: [
        {
          code: 'a', subject: 'Mia', evidence: 'two books', reason: 'supported_paraphrase', risks: [],
          context: { ...context, source: 'Mia borrowed two books on Monday.', anchor: 'two books',
            subject: 'Mia', object: 'two books', time: 'on Monday' },
        },
        {
          code: 'b', subject: 'Leo', evidence: 'five books', reason: 'needs_check', risks: ['quantity'],
          context: { ...context, source: 'Leo borrowed five books on Tuesday.', anchor: 'five books',
            subject: 'Leo', object: 'five books', time: 'on Tuesday' },
        },
      ],
    } })
  })
  await page.goto('/teacher/reviews')
  const open = page.getByRole('button', { name: '查看证据' })
  await open.click()
  await page.getByLabel('处理方式').selectOption('adjust_score')
  await page.getByLabel('最终分数').fill('0.5')
  await page.getByLabel('处理理由').fill('我核对了两人各自借书的数量。')
  expect(analyses).toBe(0)
  await page.getByRole('button', { name: '分析阅读答案' }).click()
  const assist = page.getByRole('region', { name: '阅读复核辅助' })
  await expect(assist).toContainText('题目要求 · 说明数量和单位')
  await expect(assist.locator('.quote').last()).toContainText('Leo borrowed five books on Tuesday.')
  await expect(assist.locator('li').last().locator('dd')).toHaveText(['Leo', 'borrowed', 'five books', 'on Tuesday'])
  await expect(assist).toContainText('核对数量和单位')
  await expect(assist).toContainText('找到相近表达，请逐项核实')
  await expect(assist).toContainText('时间条件和事实归属')
  await expect(assist).not.toContainText(/分|建议|正确|一致|符合|[0-9] *\//)
  await expect(page.locator('#review-detail .evidence')).toContainText('系统暂分')
  await expect(page.getByLabel('处理方式')).toHaveValue('adjust_score')
  await expect(page.getByLabel('最终分数')).toHaveValue('0.5')
  await expect(page.getByLabel('处理理由')).toHaveValue('我核对了两人各自借书的数量。')
  await page.setViewportSize({ width: 390, height: 844 })
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)

  detail.reading_assist_available = false
  await open.click()
  await expect(page.getByLabel('处理方式')).toHaveValue('confirm')
  await expect(assist).toHaveCount(0)
  expect(analyses).toBe(1)
})

test('semantic review contrasts source and response without changing the teacher decision', async ({ page }) => {
  await signIn(page, 'teacher')
  const task = {
    id: 'joint', question_type: 'E4', reason: 'needs_review', student_name: '学生乙',
    assignment_title: '阅读理解 · 活动顺序', position: 2, submitted_late: false, assignment_id: 'event',
  }
  const lines = [
    'Eli put up the timetable.', 'He did this before the gates opened.',
    'Nora rang the bell after the gates opened.',
  ]
  const claims = ['Eli posted the timetable before the gates opened', 'Nora rang the bell before they opened']
  const answer = claims.join('. ') + '.'
  await page.route('**/api/core/v1/review-tasks', route => route.fulfill({ json: { review_tasks: [task] } }))
  await page.route('**/api/core/v1/review-tasks/joint', route => route.fulfill({ json: {
    ...task, status: 'open', version: 1, reading_assist_available: true,
    reading_material: lines.join(' '), prompt: 'Did Eli put up the timetable and Nora ring the bell before or after the gates opened?',
    grading: { score: 0.5, max_score: 1 }, answer: { text: answer },
  } }))
  const context = { focus: 'sequence', condition: null, cause: null }
  const checks = { actor: 'aligned', action: 'aligned', object: 'aligned', relation: 'aligned', quantity: 'irrelevant' }
  let requests = 0
  await page.route('**/api/core/v1/review-tasks/joint/reading-assistance', route => {
    requests++
    expect(route.request().method()).toBe('POST')
    expect(route.request().postDataJSON()).toEqual({ version: 1 })
    return route.fulfill({ json: {
      schema_version: 'reading-evidence-v3', task_id: task.id, version: 1, requires_review: true,
      model: 'cross-encoder/nli-deberta-v3-small',
      points: [
        {
          code: 'a', subject: 'Eli', evidence: 'put up the timetable', reason: 'semantic_support', risks: [],
          context: { ...context, source: lines[0], anchor: 'put up the timetable', subject: 'Eli',
            object: 'the timetable', action: 'put', time: null },
          semantic: { status: 'supported', source_quotes: lines.slice(0, 2), answer_quote: requests === 1 ? claims[0] : answer,
            previous_risks: ['entity'], checks },
        },
        {
          code: 'b', subject: 'Nora', evidence: 'rang the bell', reason: 'needs_check', risks: ['context'],
          context: { ...context, source: lines[2], anchor: 'rang the bell', subject: 'Nora',
            object: 'the bell', action: 'rang', time: 'after the gates opened' },
          semantic: { status: 'contradicted', source_quotes: [lines[2]], answer_quote: requests === 1 ? claims[1] : answer,
            previous_risks: [], checks: { ...checks, relation: 'conflict' } },
        },
      ],
    } })
  })
  await page.goto('/teacher/reviews')
  await page.getByRole('button', { name: '查看证据' }).click()
  await page.getByLabel('处理方式').selectOption('adjust_score')
  await page.getByLabel('最终分数').fill('0')
  await page.getByLabel('处理理由').fill('等待核对事件发生的时间。')
  expect(requests).toBe(0)
  await page.getByRole('button', { name: '分析阅读答案' }).click()
  const assist = page.getByRole('region', { name: '阅读复核辅助' })
  await expect(assist).toContainText('本地语义复核')
  const first = assist.locator('li').first()
  const second = assist.locator('li').last()
  await expect(first.locator('.excerpt')).toHaveText([lines[0], lines[1], claims[0]])
  await expect(first.locator('.citation-role')).toHaveText(['含关键短语', '关联原文'])
  await first.locator('summary').click()
  await expect(first.locator('.passage-text')).toHaveText(lines.join(' '))
  await expect(first.locator('mark')).toHaveText(lines.slice(0, 2))
  await second.locator('summary').click()
  await expect(second.locator('mark')).toHaveText(lines[2])
  await second.locator('summary').click()
  await expect(first.locator('.previous')).toContainText('人物或事物')
  await expect(first.locator('.alert')).toHaveCount(0)
  await expect(second.locator('.conflict')).toContainText('事实关系')
  await expect(second.locator('.alert')).toContainText('核对关系、时序和条件')
  await expect(assist).not.toContainText(/分|建议|正确|一致|符合|[0-9] *\//)
  await expect(page.getByLabel('最终分数')).toHaveValue('0')
  await expect(page.getByLabel('处理理由')).toHaveValue('等待核对事件发生的时间。')
  await page.setViewportSize({ width: 390, height: 844 })
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await expect(second.locator('.excerpt').last()).toHaveText(claims[1])
  await expect(assist.getByText('作答摘录', { exact: true })).toHaveCount(2)
  expect(requests).toBe(1)

  // When attribution is ambiguous, the service returns the entire response.
  await page.getByRole('button', { name: '查看证据' }).click()
  await page.getByRole('button', { name: '分析阅读答案' }).click()
  await expect(assist.getByText('完整作答', { exact: true })).toHaveCount(2)
  await expect(first.locator('.excerpt').last()).toHaveText(answer)
  await expect(second.locator('.excerpt').last()).toHaveText(answer)
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  expect(requests).toBe(2)
})

test('student sees review priorities, limited evidence and the exact assigned objective on mobile', async ({ page }) => {
  await signIn(page, 'student')
  const record = {
    model_version: 'practice-mastery-v3', evidence_level: 'moderate', class_name: '初一（2）班',
    correction_count: 1, review_in_days: null,
    subject: 'mathematics', attempt_count: 5, review_due: false, days_since_last: 1,
  }
  const followUp = {
    version: 'practice-follow-up-v1',
    source: { assignment_id: 'source', item_id: 'original', assignment_title: '整式与运算', position: 3 },
    correction: 'full',
    new_question: { assignment_id: 'later', item_id: 'q1', assignment_title: '单元练习', position: 1, full_score: true },
    retest: null, retest_in_days: 0,
    next_step: { version: 'practice-next-step-v1', action: 'take_retest', reason: 'retest_due', focus: 'new_question' },
    target: { assignment_id: 'next', item_id: 'next-item', assignment_title: '整式化简专练', position: 2 },
  }
  await page.route('**/api/core/v1/student/practice', route => route.fulfill({ json: {
    mastery: [
      { ...record, knowledge_point: '合并同类项', follow_up: followUp, level: 'weak', mastery_percent: 42, review_due: true, days_since_last: 3, review_in_days: 0 },
      { ...record, knowledge_point: '有理数乘除法', level: 'secure', evidence_level: 'strong', mastery_percent: 87, attempt_count: 8, review_in_days: 6 },
      { ...record, knowledge_point: '阅读理解 · 细节', subject: 'english', level: 'insufficient', evidence_level: 'limited', mastery_percent: null, attempt_count: 2 },
    ],
    items: [{
      assignment_id: 'source', item_id: 'original', assignment_title: '整式与运算', position: 3,
      practice_rank: 1, practice_reason: 'due',
      knowledge_point: '合并同类项', subject: 'mathematics', question_type: 'M2', review_due: true,
      prompt: '化简 3x + 2y − x + y。', miss_count: 2, can_check: false,
      target: { assignment_id: 'next', item_id: 'next-item', assignment_title: '整式化简专练', position: 2, kind: 'objective' },
    }, {
      assignment_id: 'old', item_id: 'essay', assignment_title: '阅读练习', position: 2,
      practice_rank: null, practice_reason: null, subject: 'english', question_type: 'E4',
      prompt: 'Where was Mia?', miss_count: 1, can_check: false, target: null,
    }],
  } }))
  await page.goto('/student')
  const practice = page.getByRole('region', { name: '我的错题' })
  await expect(practice).toContainText('证据有限')
  await expect(practice).toContainText('证据适中')
  await expect(practice).toContainText('证据较充分')
  await expect(practice.locator('li').last()).not.toContainText('%')
  await practice.getByText('掌握度如何估算？').click()
  await expect(practice.getByText(/数学记录每过 45 天/)).toBeVisible()
  await expect(practice).toContainText('42%')
  await practice.getByText('掌握度如何估算？').click()
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(practice.locator('li').first()).toContainText('其中 1 题为订正')
  const follow = practice.getByRole('group', { name: '错题跟进记录' })
  await expect(follow).toContainText('订正满分')
  await expect(follow).toContainText('新题首次作答满分')
  await expect(follow).toContainText('已可复测')
  await expect(follow).toContainText('下一步')
  await expect(follow).toContainText('新题首次满分公布已满 14 天')
  await expect(follow).not.toContainText('已掌握')
  await expect(follow.getByRole('link', { name: /去做复测题/ })).toHaveAttribute('href', '/student/assignments/next?item=next-item')
  await expect(follow.getByRole('link', { name: '新题首次作答满分' })).toHaveAttribute('href', '/student/assignments/later?item=q1')
  await expect(practice.getByText('6 天后复习')).toBeVisible()
  await expect(practice.getByRole('article')).toContainText('推荐 1 · 该复习了')
  await expect(practice.getByRole('status')).toHaveText('1 题需在作业中提交。')
  await expect(practice.getByRole('link', { name: '练习同知识点' })).toHaveAttribute('href', '/student/assignments/next?item=next-item')
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await practice.getByRole('button', { name: /查看错题列表/ }).click()
  await expect(practice).toContainText('列表最多显示 20 题。')
  await expect(practice.getByText('Where was Mia?')).toBeVisible()
  await practice.getByRole('button', { name: '返回本轮推荐' }).click()
  await expect(practice.getByText('Where was Mia?')).toHaveCount(0)
})
