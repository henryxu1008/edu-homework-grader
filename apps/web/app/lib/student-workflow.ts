export function previousQuestionIndex(current: number): number {
  return Math.max(0, current - 1)
}

export function nextQuestionIndex(current: number, count: number): number {
  return Math.min(Math.max(0, count - 1), current + 1)
}

export function isAnswered({ answer }: { answer: Record<string, unknown> | null }): boolean {
  if (!answer) return false
  if (answer.format === 'mathjson-v1') {
    return typeof answer.latex === 'string' && answer.latex.trim() !== ''
      && answer.mathjson !== null && answer.mathjson !== undefined
  }
  return answer.format === 'text-v1' && typeof answer.text === 'string' && answer.text.trim() !== ''
}

export function getUnansweredCount(items: Array<{ answer: Record<string, unknown> | null }>): number {
  return items.filter(item => !isAnswered(item)).length
}

export function isAssignmentWritable(status: string | undefined): boolean {
  return status === 'pending' || status === 'late_allowed' || status === 'correction_required'
}

export function studentTaskGroup(status: string) {
  if (status === 'submitted_pending_review' || status === 'correction_pending_review') return 'review'
  if (status === 'correction_required') return 'correction'
  if (status === 'completed') return 'completed'
  if (status === 'overdue') return 'overdue'
  return 'pending'
}

export function studentTaskAction(status: string) {
  switch (studentTaskGroup(status)) {
    case 'pending': return '进入作答'
    case 'correction': return '开始订正'
    case 'completed': return '查看成绩'
    case 'overdue': return '查看作业'
    case 'review': return '查看作答'
  }
}

export function editorStateForItem(item: { answer: Record<string, unknown> | null } | undefined): {
  text: string
  mathAnswer: Record<string, unknown> | null
} {
  const answer = item?.answer
  if (answer?.format === 'mathjson-v1') return { text: '', mathAnswer: answer }
  return {
    text: answer?.format === 'text-v1' && typeof answer.text === 'string' ? answer.text : '',
    mathAnswer: null
  }
}
