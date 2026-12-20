<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { fetchCurrentPrincipal, formatPoints, type PracticeItem, type PracticeResult } from '../../lib/student-api'
import type { MathAnswer } from '../../lib/math-answer'

const props = defineProps<{ item: PracticeItem }>()
const emit = defineEmits<{ checked: [] }>()
const text = ref('')
const mathAnswer = ref<MathAnswer | null>(null)
const math = computed(() => props.item.question_type === 'M2' && props.item.can_check_math)
const checking = ref(false)
const failed = ref(false)
const result = ref<PracticeResult | null>(null)
const valid = computed(() => math.value ? !!mathAnswer.value : text.value.trim().length > 0 && text.value.length <= 500)
const controller = new AbortController()
onBeforeUnmount(() => controller.abort())
watch([text, mathAnswer], () => {
  failed.value = false
  result.value = null
})

async function check() {
  if (!valid.value || checking.value) return
  checking.value = true
  failed.value = false
  result.value = null
  try {
    const principal = await fetchCurrentPrincipal($fetch)
    if (!principal?.csrf_token) throw new Error('Missing CSRF token')
    if (controller.signal.aborted) return
    result.value = await $fetch<PracticeResult>(`/api/core/v1/student/practice/${encodeURIComponent(props.item.item_id)}/check`, {
      method: 'POST',
      headers: { 'X-CSRF-Token': principal.csrf_token },
      body: math.value ? mathAnswer.value : { text: text.value.trim() },
      cache: 'no-store',
      signal: controller.signal
    })
    if (result.value && !controller.signal.aborted) emit('checked')
  } catch {
    failed.value = true
  } finally {
    checking.value = false
  }
}
</script>

<template>
  <form autocomplete="off" @submit.prevent="check">
    <p id="practice-note">试做不计入正式成绩，收起或刷新后会清空答案。</p>
    <MathAnswerField v-if="math" v-model="mathAnswer" :disabled="checking" />
    <template v-else>
      <div class="answer-heading">
        <label for="practice-answer">试做答案</label>
        <span id="practice-length">{{ text.length }} / 500</span>
      </div>
      <textarea
        id="practice-answer" v-model="text" aria-describedby="practice-note practice-length" rows="3" maxlength="500" required
        autocomplete="off" spellcheck="false" :readonly="checking"
      />
    </template>
    <div class="actions">
      <button class="button primary" type="submit" :disabled="!valid || checking">{{ checking ? '检查中…' : '检查答案' }}</button>
      <p role="status">
        <template v-if="failed">暂时无法检查答案，请稍后重试。</template>
        <template v-else-if="result">
          <template v-if="item.question_type === 'E4' || result.requires_review || result.outcome === 'review'">
            暂得 {{ formatPoints(result.score) }} / {{ formatPoints(result.max_score) }} 分，仅供自查。正式作答需教师复核。
          </template>
          <strong v-else-if="result.outcome === 'correct'">回答正确！</strong>
          <template v-else>还没答对，检查后再试一次。</template>
        </template>
      </p>
    </div>
  </form>
</template>

<style scoped>
form { margin-top: 16px; border-top: 1px solid var(--line); padding-top: 14px; }
.answer-heading { display: flex; justify-content: space-between; font-size: 14px; font-weight: 600; margin: 10px 0 6px; }
.answer-heading span { font-size: 13px; color: var(--muted); font-weight: 400; }
form :deep(.math-answer-field) { margin-top: 10px; overflow: auto; }
form textarea { font-size: 16px; }
.actions { margin-top: 12px; }
.actions p { flex: 1 1 200px; color: #445273; }
strong { color: #04735a; }
</style>
