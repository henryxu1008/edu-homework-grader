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

test('student sees review priorities, limited evidence and the exact assigned objective on mobile', async ({ page }) => {
  await signIn(page, 'student')
  const record = {
    model_version: 'practice-mastery-v2', evidence_level: 'moderate', class_name: '初一（2）班',
    subject: 'mathematics', attempt_count: 5, review_due: false, days_since_last: 1,
  }
  await page.route('**/api/core/v1/student/practice', route => route.fulfill({ json: {
    mastery: [
      { ...record, knowledge_point: '合并同类项', level: 'weak', mastery_percent: 42, review_due: true, days_since_last: 3 },
      { ...record, knowledge_point: '有理数乘除法', level: 'secure', evidence_level: 'strong', mastery_percent: 87, attempt_count: 8 },
      { ...record, knowledge_point: '阅读理解 · 细节', subject: 'english', level: 'insufficient', evidence_level: 'limited', mastery_percent: null, attempt_count: 2 },
    ],
    items: [{
      assignment_id: 'source', item_id: 'original', assignment_title: '整式与运算', position: 3,
      knowledge_point: '合并同类项', subject: 'mathematics', question_type: 'M2', review_due: true,
      prompt: '化简 3x + 2y − x + y。', miss_count: 2, can_check: false,
      target: { assignment_id: 'next', item_id: 'next-item', assignment_title: '整式化简专练', position: 2, kind: 'objective' },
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
  await expect(practice.getByRole('link', { name: '练习同知识点' })).toHaveAttribute('href', '/student/assignments/next?item=next-item')
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})
