<template>
  <section aria-labelledby="assignment-workspace-title">
    <header class="teacher-page-heading">
      <div><p class="eyebrow">作业管理</p><h1 id="assignment-workspace-title">创建作业</h1></div>
      <a href="#assignment-editor" class="button secondary" @click.prevent="focusEditor"><PencilLine :size="17" /> 编排作业</a>
    </header>
    <div class="workspace-split">
      <div class="workspace-main"><slot /></div>
      <aside class="workspace-list"><slot name="list" /></aside>
    </div>
  </section>
</template>
<script setup lang="ts">
import { PencilLine } from '@lucide/vue'
function focusEditor() { document.querySelector<HTMLInputElement>('#assignment-editor input')?.focus() }
</script>
