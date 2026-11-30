<script setup lang="ts">
import { ref } from 'vue'

import type { Citation, CitationDetail } from '../api/evidence'

const props = defineProps<{
  citation: Citation
  loadDetail: (citationId: string) => Promise<CitationDetail>
}>()

const expanded = ref(false)
const detail = ref<CitationDetail | null>(null)
const isLoading = ref(false)
const detailError = ref(false)

function pageLabel(citation: Citation): string {
  if (citation.pageStart === null) return '页码未标注'
  return citation.pageEnd && citation.pageEnd !== citation.pageStart
    ? `第 ${citation.pageStart}-${citation.pageEnd} 页`
    : `第 ${citation.pageStart} 页`
}

async function toggleContext() {
  expanded.value = !expanded.value
  if (!expanded.value || detail.value || isLoading.value) return

  isLoading.value = true
  detailError.value = false
  try {
    detail.value = await props.loadDetail(props.citation.id)
  } catch {
    detailError.value = true
  } finally {
    isLoading.value = false
  }
}
</script>

<template>
  <article class="evidence-card">
    <header>
      <div>
        <p class="citation-id">{{ citation.id }}</p>
        <h3>{{ citation.documentTitle }}</h3>
      </div>
      <span class="document-type">{{ citation.documentType }}</span>
    </header>

    <dl class="metadata">
      <div>
        <dt>版本</dt>
        <dd>{{ citation.version }}</dd>
      </div>
      <div>
        <dt>生效日期</dt>
        <dd>{{ citation.effectiveDate }}</dd>
      </div>
      <div>
        <dt>位置</dt>
        <dd>{{ citation.sectionPath }}，{{ pageLabel(citation) }}</dd>
      </div>
    </dl>

    <p class="excerpt-label">匹配原文摘录（英文）</p>
    <blockquote>{{ citation.excerpt }}</blockquote>

    <div class="actions">
      <button type="button" class="text-button" :aria-expanded="expanded" @click="toggleContext">
        {{ expanded ? '收起原文上下文' : '查看原文上下文' }}
      </button>
      <a :href="citation.sourceUrl" target="_blank" rel="noreferrer">查看原始资料</a>
    </div>

    <p v-if="expanded && isLoading" class="context">正在加载原文上下文...</p>
    <p v-else-if="expanded && detail" class="context" data-testid="citation-context">{{ detail.sectionText }}</p>
    <p v-else-if="expanded && detailError" class="context">原文上下文暂不可用。</p>
  </article>
</template>
