import { describe, expect, it, vi } from 'vitest'
import { fetchClassResults, questionsForCopy, reviewLink, scoreLabel, submissionRate, type ItemResult, type StudentResult } from '../app/lib/class-results'
import type { TeacherQuestionVersion } from '../app/lib/teacher-api'

function question(id: string, status = 'published'): TeacherQuestionVersion {
  return { id, title: id, prompt: id, question_id: id, status, question_type: 'M1', policy_version: '1', max_score: 1 }
}
const bank = [question('A'), question('B'), question('C'), question('D', 'draft')]
function item(id: string, graded_count: number, incorrect_count: number): ItemResult {
  return { question_version_id: id, assignment_item_id: id, question_type: 'M1', position: 1, prompt: id, graded_count, incorrect_count }
}

describe('class results and follow-up work', () => {
  it('queries only the selected assignment', async () => {
    const api = vi.fn().mockResolvedValue({ students: [], items: [] })
    await fetchClassResults(api, 'work')
    expect(api).toHaveBeenCalledWith('/api/core/v1/assignments/work/results')
  })
  it('keeps the original order when creating a copy and rejects unavailable versions', () => {
    expect(questionsForCopy(['C','B','A'], bank, 'mathematics').map(v => v.id)).toEqual(['C','B','A'])
    for (const id of ['D','missing']) {
      expect(() => questionsForCopy(['A', id], bank, 'mathematics')).toThrow('不可用')
    }
    expect(() => questionsForCopy(['A'], bank, 'english')).toThrow('不可用')
  })
  it('offers only confirmed mistakes on the original assignment, once', () => {
    const selection = questionsForCopy(['B','A','B','C'], bank, 'mathematics',
      [item('A',1,0),item('B',1,1),item('C',0,0),item('other',1,1)])
    expect(selection.map(v => v.id)).toEqual(['B'])
    expect(questionsForCopy(['B'], bank, 'mathematics', [])).toEqual([])
  })
  it('distinguishes an unpublished score from zero and uses the right review filter', () => {
    const student = { score:0, max_score:5, manual_review_count:1, attempt_id:'submission' } as StudentResult
    expect(scoreLabel(student)).toBe('0 / 5')
    expect(scoreLabel({ ...student, score:null })).toBe('—')
    expect(reviewLink('work', student).query).toEqual({assignment_id:'work', attempt_id:'submission', reason:'needs_review'})
    expect(reviewLink('work', {...student, manual_review_count:0}).query.reason).toBe('auto_confirmation')
    expect(submissionRate(0,0)).toBe(0)
    expect(submissionRate(3,2)).toBe(67)
  })
})
