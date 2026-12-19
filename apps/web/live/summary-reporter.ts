import type { Reporter, TestCase, TestError, TestResult, TestStep } from '@playwright/test/reporter'
import { basename } from 'node:path'

// Playwright's default error messages can include fill arguments, callback URLs,
// request headers and page snapshots. Only emit static scenario/step names and locations.
export default class SummaryReporter implements Reporter {
  printsToStdio() { return true }

  onStepBegin(_test: TestCase, _result: TestResult, step: TestStep) {
    if (step.category === 'test.step') console.log('  ' + step.title)
  }

  onTestEnd(test: TestCase, result: TestResult) {
    console.log(test.title, result.status, result.duration + 'ms')
    for (const error of result.errors) this.onError(error)
  }

  onError(error: TestError) {
    const at = error.location
    console.error(at ? basename(at.file) + ':' + at.line + ':' + at.column : 'Classroom check failed')
  }
}
