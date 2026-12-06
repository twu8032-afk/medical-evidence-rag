<script setup lang="ts">
import { ref } from 'vue'

import type { CitationPresentation } from '../api/evidence'

withDefaults(defineProps<{
  citation: CitationPresentation
  highlighted?: boolean
  cardId?: string
}>(), {
  highlighted: false,
  cardId: undefined,
})

const isExcerptExpanded = ref(false)

function pageLabel(citation: CitationPresentation): string {
  if (citation.pageStart === null) return '页码未标注'
  return citation.pageEnd && citation.pageEnd !== citation.pageStart
    ? `第 ${citation.pageStart}-${citation.pageEnd} 页`
    : `第 ${citation.pageStart} 页`
}
</script>

<template>
  <article :id="cardId" class="evidence-card" :class="{ highlighted }">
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

    <section class="excerpt-panel" aria-label="原文摘录">
      <p class="section-label">原文摘录</p>
      <p class="evidence-excerpt" :class="{ expanded: isExcerptExpanded }">{{ citation.excerpt }}</p>
      <button
        type="button"
        class="text-button excerpt-toggle"
        :aria-expanded="isExcerptExpanded"
        @click="isExcerptExpanded = !isExcerptExpanded"
      >
        {{ isExcerptExpanded ? '收起原文' : '展开原文' }}
      </button>
    </section>

    <div class="actions">
      <a :href="citation.sourceUrl" target="_blank" rel="noreferrer">打开官方来源</a>
    </div>
  </article>
</template>
