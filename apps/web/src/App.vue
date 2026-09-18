<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { getHealthStatus, type HealthStatus } from './api/health'

const health = ref<HealthStatus | null>(null)
const loadError = ref(false)

onMounted(async () => {
  try {
    health.value = await getHealthStatus()
  } catch {
    loadError.value = true
  }
})
</script>

<template>
  <main class="shell">
    <section aria-labelledby="page-title">
      <p class="eyebrow">MVP-0</p>
      <h1 id="page-title">医疗循证资料检索助手</h1>
      <p class="summary">运行环境已就绪，正在准备可追溯的资料检索闭环。</p>

      <dl v-if="health" class="health" aria-label="系统状态">
        <div>
          <dt>API</dt>
          <dd>{{ health.service }}</dd>
        </div>
        <div>
          <dt>数据库</dt>
          <dd>{{ health.database === 'connected' ? '已连接' : '不可用' }}</dd>
        </div>
        <div>
          <dt>请求状态</dt>
          <dd>正常</dd>
        </div>
      </dl>

      <p v-else-if="loadError" class="error" role="alert">暂时无法连接服务，请稍后重试。</p>
      <p v-else class="loading" aria-live="polite">正在确认服务状态...</p>
    </section>
  </main>
</template>
