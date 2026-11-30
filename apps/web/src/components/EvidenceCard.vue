<script setup lang="ts">
import type { Citation } from '../api/evidence'

defineProps<{
  citation: Citation
}>()

function pageLabel(citation: Citation): string {
  if (citation.pageStart === null) return '页码未标注'
  return citation.pageEnd && citation.pageEnd !== citation.pageStart
    ? `第 ${citation.pageStart}-${citation.pageEnd} 页`
    : `第 ${citation.pageStart} 页`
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

    <div class="actions">
      <a :href="citation.sourceUrl" target="_blank" rel="noreferrer">打开官方来源</a>
    </div>
  </article>
</template>
