<template>
  <button type="button" class="sign-out" @click="signOut"><LogOut :size="16" aria-hidden="true" />退出登录</button>
</template>
<script setup lang="ts">
import { LogOut } from '@lucide/vue'
import { logout } from '../lib/auth-client'

async function signOut() {
  await logout($fetch)
  return navigateTo('/')
}
</script>
<style scoped>
.sign-out { display:inline-flex; gap:7px; align-items:center; background:none; border:0; font-size:13px; color:#58657b; min-height:38px; cursor:pointer; padding:4px; white-space:nowrap }
.sign-out:hover {color:var(--accent)}
</style>
