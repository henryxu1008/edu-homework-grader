<template>
  <nav class="teacher-nav" aria-label="教师工作区" :inert="!ready" :aria-busy="!ready">
    <NuxtLink v-for="module in teacherModules" :key="module.id" class="teacher-nav__item"
      :class="{ 'teacher-nav__item--active': activeModule === module.id }"
      :to="destination(module.id)" :aria-current="activeModule === module.id ? 'page' : undefined">
      <component :is="icons[module.id]" :size="19" :stroke-width="1.8" aria-hidden="true" />
      <span>{{ module.label }}</span>
    </NuxtLink>
  </nav>
</template>

<script setup lang="ts">
import { LayoutDashboard, ClipboardCheck, Sparkles, LibraryBig, NotebookText, UsersRound, MessagesSquare } from '@lucide/vue'
import { teacherModules, type TeacherModule } from '../../lib/teacher-workbench'

defineProps<{ activeModule: TeacherModule }>()
// Nuxt can replace a native hash navigation while resolving the initial auth guard.
const ready = ref(false)
onMounted(() => { ready.value = true })
const icons = { overview: LayoutDashboard, reviews: ClipboardCheck, ai_questions: Sparkles, questions: LibraryBig, assignments: NotebookText, roster: UsersRound, requests: MessagesSquare }
function destination(module: TeacherModule) {
  if (module === 'reviews') return '/teacher/reviews'
  if (module === 'ai_questions') return '/teacher/ai-questions'
  if (module === 'requests') return '/teacher/appeals'
  return `/teacher#${module}`
}
</script>
