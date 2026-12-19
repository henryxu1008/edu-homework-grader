import { describe, expect, it } from 'vitest'

import {
  editorStateForItem,
  getUnansweredCount,
  isAssignmentWritable,
  nextQuestionIndex,
  previousQuestionIndex,
  studentTaskAction,
  studentTaskGroup
} from '../app/lib/student-workflow'

describe('student question workflow', () => {
  it('separates outstanding work and review from published results', () => {
    expect(studentTaskGroup('submitted_pending_review')).toBe('review')
    expect(studentTaskGroup('correction_pending_review')).toBe('review')
    expect(studentTaskGroup('overdue')).toBe('overdue')
    expect(studentTaskAction('completed')).toBe('查看成绩')
    expect(studentTaskAction('correction_required')).toBe('开始订正')
    expect(studentTaskAction('pending')).toBe('进入作答')
    expect(studentTaskAction('late_allowed')).toBe('进入作答')
    expect(isAssignmentWritable(undefined)).toBe(false)
  })
  it('prevents edits only after a non-late overdue deadline', () => {
    expect(isAssignmentWritable('pending')).toBe(true)
    expect(isAssignmentWritable('late_allowed')).toBe(true)
    expect(isAssignmentWritable('overdue')).toBe(false)
    expect(isAssignmentWritable('submitted_pending_review')).toBe(false)
    expect(isAssignmentWritable('correction_required')).toBe(true)
    expect(isAssignmentWritable('correction_pending_review')).toBe(false)
  })

  it('keeps navigation in range and counts unanswered items', () => {
    expect(previousQuestionIndex(0)).toBe(0)
    expect(nextQuestionIndex(1, 2)).toBe(1)
    expect(nextQuestionIndex(0, 2)).toBe(1)
    expect(getUnansweredCount([
      { answer: null },
      { answer: { format: 'text-v1', text: '5' } },
      { answer: { format: 'text-v1', text: '' } },
    ])).toBe(2)
  })

  it('counts a structured MathJSON response as answered', () => {
    expect(getUnansweredCount([
      { answer: { format: 'mathjson-v1', latex: 'x+1', mathjson: ['Add', 'x', 1] } },
      { answer: { format: 'mathjson-v1', latex: ' ', mathjson: ['Add', 'x', 1] } },
      { answer: { format: 'mathjson-v1', latex: 'x+1', mathjson: null } }
    ])).toBe(2)
  })

  it('loads each item into an isolated editor state when switching questions', () => {
    expect(editorStateForItem({ answer: { format: 'text-v1', text: 'first answer' } })).toEqual({
      text: 'first answer',
      mathAnswer: null
    })
    expect(editorStateForItem({
      answer: { format: 'mathjson-v1', latex: 'x+1', mathjson: ['Add', 'x', 1] }
    })).toEqual({
      text: '',
      mathAnswer: { format: 'mathjson-v1', latex: 'x+1', mathjson: ['Add', 'x', 1] }
    })
  })
})
