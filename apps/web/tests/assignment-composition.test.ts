import { describe, expect, it } from 'vitest'

import {
  addQuestionToComposition,
  availableQuestionsForSubject,
  compositionSummary,
  moveQuestion,
  removeQuestion,
  variantPracticeDraft,
} from '../app/lib/assignment-composition'
import type { TeacherQuestionVersion } from '../app/lib/teacher-api'

const m1: TeacherQuestionVersion = {
  id: 'm1', question_id: 'question-m1', title: 'Addition', prompt: 'What is 2 + 3?',
  question_type: 'M1', policy_version: '1', status: 'published', max_score: 1,
}
const m2: TeacherQuestionVersion = {
  id: 'm2', question_id: 'question-m2', title: 'Expand', prompt: 'Expand (x + 1)^2.',
  question_type: 'M2', policy_version: '2', status: 'published', max_score: 2,
}
const e1: TeacherQuestionVersion = {
  id: 'e1', question_id: 'question-e1', title: 'Vocabulary', prompt: 'Choose the word.',
  question_type: 'E1', policy_version: '1', status: 'published', max_score: 1,
}
const draftM1 = { ...m1, id: 'draft-m1', status: 'draft' }

describe('assignment composition', () => {
  it('keeps one ordered published question for the selected subject', () => {
    expect(availableQuestionsForSubject([m1, m2, e1, draftM1], 'mathematics')).toEqual([m1, m2])
    expect(addQuestionToComposition([], m1, 'mathematics')).toEqual([m1])
    expect(addQuestionToComposition([m1], m1, 'mathematics')).toEqual([m1])
    expect(addQuestionToComposition([m1], e1, 'mathematics')).toEqual([m1])
  })

  it('moves, removes, and summarizes the ordered composition', () => {
    expect(moveQuestion([m1, m2], 1, -1)).toEqual([m2, m1])
    expect(moveQuestion([m1, m2], 0, -1)).toEqual([m1, m2])
    expect(removeQuestion([m1, m2], 'm1')).toEqual([m2])
    expect(compositionSummary([m1, m2])).toEqual({
      count: 2,
      totalScore: 3,
      types: { M1: 1, M2: 1 },
    })
  })
})

describe('variant practice', () => {
  const source = {
    assignment_item_id: 'item', question_version_id: 'original', position: 1, question_type: 'M1',
    prompt: 'Calculate 3 + 5', graded_count: 2, incorrect_count: 1,
  }
  const assignment = { title: '计算练习', subject: 'mathematics', class_id: 'A', status: 'published' }
  it('takes the source class and leaves the deadline to the teacher', () => {
    expect(variantPracticeDraft(assignment, source, m1)).toEqual({
      title: '计算练习 · 变式训练', classId: 'A', subject: 'mathematics', dueAt: '', allowLate: false,
    })
  })

  it('requires the current weak item and a different published version of its type', () => {
    expect(() => variantPracticeDraft(assignment, undefined, m1)).toThrow()
    expect(() => variantPracticeDraft(assignment, { ...source, incorrect_count: 0 }, m1)).toThrow()
    expect(() => variantPracticeDraft({ ...assignment, status: 'void' }, source, m1)).toThrow()
    expect(() => variantPracticeDraft({ ...assignment, subject: 'english' }, source, m1)).toThrow()
    for (const version of [m2, draftM1, { ...m1, id: 'original' }]) {
      expect(() => variantPracticeDraft(assignment, source, version)).toThrow()
    }
  })
})
