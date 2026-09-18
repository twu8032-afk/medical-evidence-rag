<script setup lang="ts">
import { ref } from 'vue'

import type { Citation } from '../api/evidence'

defineProps<{
  citation: Citation
  highlighted?: boolean
}>()

const expanded = ref(false)
</script>

<template>
  <article class="evidence-card" :class="{ highlighted }">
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
        <dd>{{ citation.sectionPath }}，第 {{ citation.page }} 页</dd>
      </div>
    </dl>

    <blockquote>{{ citation.excerpt }}</blockquote>

    <div class="actions">
      <button type="button" class="text-button" :aria-expanded="expanded" @click="expanded = !expanded">
        {{ expanded ? '收起原文上下文' : '查看原文上下文' }}
      </button>
      <a :href="citation.sourceUrl" target="_blank" rel="noreferrer">查看原始资料</a>
    </div>

    <p v-if="expanded" class="context" data-testid="citation-context">{{ citation.context }}</p>
  </article>
</template>
