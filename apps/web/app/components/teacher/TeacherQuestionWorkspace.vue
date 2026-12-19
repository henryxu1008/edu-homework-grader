<template>
  <section aria-labelledby="question-workspace-title">
    <header class="teacher-page-heading">
      <div><p class="eyebrow">教学资源</p><h1 id="question-workspace-title">创建题目</h1></div>
      <NuxtLink to="/teacher/ai-questions/new" class="button secondary"><Sparkles :size="17" /> AI 辅助出题</NuxtLink>
    </header>
    <div class="workspace-split">
      <div class="workspace-main"><slot /></div>
      <aside class="workspace-list"><slot name="list" /></aside>
    </div>
  </section>
</template>
<script setup lang="ts">
import { Sparkles } from '@lucide/vue'
</script>
