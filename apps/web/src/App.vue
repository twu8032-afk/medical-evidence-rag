<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import EvidenceCard from './components/EvidenceCard.vue'
import type { AnswerResponse, SearchFilters } from './api/evidence'
import { getHealthStatus } from './api/health'
import { httpEvidenceClient } from './api/httpEvidenceClient'

const query = ref('阿尔法宁片有哪些禁忌症？')
const filters = ref<SearchFilters>({
  retrievalStrategy: 'keyword',
  documentType: 'all',
  organization: 'all',
  version: 'all',
  effectiveDate: 'all',
})
const result = ref<AnswerResponse | null>(null)
const isSearching = ref(false)
const serviceStatus = ref<'checking' | 'connected' | 'unavailable'>('checking')

const statusLabel = computed(() => {
  const labels = {
    answered: '已检索到依据',
    insufficient_evidence: '证据不足',
    conflicting_sources: '资料版本并列',
    out_of_scope: '超出资料核对范围',
  }
  return result.value ? labels[result.value.status] : ''
})

const evidenceGroups = computed(() => {
  const groups = new Map<string, { label: string; citations: NonNullable<AnswerResponse['citations']> }>()
  for (const citation of result.value?.citations ?? []) {
    const key = [citation.documentTitle, citation.organization, citation.version, citation.effectiveDate].join('|')
    const group = groups.get(key)
    if (group) {
      group.citations.push(citation)
    } else {
      groups.set(key, {
        label: `${citation.documentTitle} / ${citation.organization} / ${citation.version} / 生效 ${citation.effectiveDate}`,
        citations: [citation],
      })
    }
  }
  return [...groups.values()]
})

async function submitSearch() {
  if (!query.value.trim()) {
    return
  }

  isSearching.value = true
  try {
    result.value = await httpEvidenceClient.answer(query.value, filters.value)
  } catch {
      result.value = {
        status: 'insufficient_evidence',
        query: query.value.trim(),
        retrievalStrategy: filters.value.retrievalStrategy,
        detail: '资料检索服务暂不可用，无法完成原文核对。',
        answer: null,
        claims: [],
      citations: [],
    }
  } finally {
    isSearching.value = false
  }
}

function loadScenario(scenarioQuery: string) {
  query.value = scenarioQuery
  void submitSearch()
}

onMounted(async () => {
  try {
    const health = await getHealthStatus()
    serviceStatus.value = health.status === 'ok' && health.database === 'connected' ? 'connected' : 'unavailable'
  } catch {
    serviceStatus.value = 'unavailable'
  }
})
</script>

<template>
  <main>
    <header class="topbar">
      <div class="brand">
        <p class="product-tag">资料核对工作台</p>
        <h1>医疗循证资料检索助手</h1>
      </div>
      <div class="topbar-status">
        <p class="service-status" :class="serviceStatus" aria-live="polite">
          {{ serviceStatus === 'connected' ? '服务已连接' : serviceStatus === 'checking' ? '正在检查服务' : '服务暂不可用' }}
        </p>
        <p class="demo-tag">MVP-0 演示资料</p>
      </div>
    </header>

    <section class="workspace" aria-label="资料检索">
      <form class="query-panel" @submit.prevent="submitSearch">
        <label for="query">核对问题</label>
        <div class="query-row">
          <input id="query" v-model="query" name="query" autocomplete="off" placeholder="输入药品资料或指南核对问题" />
          <button type="submit" :disabled="isSearching || !query.trim()">
            {{ isSearching ? '核对中...' : '核对资料' }}
          </button>
        </div>

        <div class="filters" aria-label="资料筛选">
          <label>
            检索方式
            <select v-model="filters.retrievalStrategy" name="retrieval-strategy">
              <option value="keyword">关键词核对</option>
              <option value="vector">语义核对</option>
            </select>
          </label>
          <label>
            资料类型
            <select v-model="filters.documentType">
              <option value="all">全部类型</option>
              <option value="drug_label">药品说明书</option>
              <option value="clinical_guideline">临床指南</option>
            </select>
          </label>
          <label>
            发布机构
            <select v-model="filters.organization">
              <option value="all">全部机构</option>
              <option value="示例药品资料中心">示例药品资料中心</option>
              <option value="示例临床指南协作组">示例临床指南协作组</option>
            </select>
          </label>
          <label>
            资料版本
            <select v-model="filters.version">
              <option value="all">全部版本</option>
              <option value="2024.03">2024.03</option>
              <option value="2023.06">2023.06</option>
            </select>
          </label>
          <label>
            生效日期
            <select v-model="filters.effectiveDate">
              <option value="all">全部日期</option>
              <option value="2024-03-01">2024-03-01</option>
              <option value="2023-06-01">2023-06-01</option>
            </select>
          </label>
        </div>

        <div class="scenarios" aria-label="演示场景">
          <span>演示场景</span>
          <button type="button" @click="loadScenario('阿尔法宁片有哪些禁忌症？')">禁忌症核对</button>
          <button type="button" @click="loadScenario('阿尔法宁片皮疹不良反应的版本差异？')">版本差异</button>
          <button type="button" @click="loadScenario('阿尔法宁片能否用于罕见病？')">证据不足</button>
          <button type="button" @click="loadScenario('患者肾功能不全，阿尔法宁片剂量如何调整？')">个体化剂量</button>
        </div>
      </form>

      <section v-if="result" class="results" aria-live="polite" aria-label="核对结果">
        <div class="result-heading">
          <div>
            <p class="result-query">{{ result.query }}</p>
            <h2>核对结果</h2>
          </div>
          <span class="status" :class="result.status">{{ statusLabel }}</span>
        </div>

        <section class="answer" :class="result.status" aria-label="检索状态">
          <p v-if="result.status === 'answered'">已从已发布资料中检索到{{ result.retrievalStrategy === 'vector' ? '语义相近的' : '匹配的' }}原文证据。</p>
          <p v-else-if="result.status === 'insufficient_evidence'">当前未检索到可回查的匹配原文。</p>
          <p v-else-if="result.status === 'conflicting_sources'">资料版本需要并列核对。</p>
          <p v-else>该问题超出资料核对范围。</p>
          <p v-if="result.detail" class="detail">{{ result.detail }}</p>
        </section>

        <section v-if="result.status === 'answered' && result.claims.length" class="answer-summary" aria-label="资料摘要">
          <p class="section-label">资料摘要</p>
          <ul>
            <li v-for="claim in result.claims" :key="claim.text">
              <span>{{ claim.text }}</span>
              <span v-for="citationId in claim.citationIds" :key="citationId" class="claim-citation">{{ citationId }}</span>
            </li>
          </ul>
        </section>

        <section v-if="result.citations.length" class="evidence-list" aria-labelledby="evidence-heading">
          <div class="evidence-heading">
            <div>
              <p class="section-label">可回查依据</p>
              <h2 id="evidence-heading">原文证据</h2>
            </div>
            <span>{{ result.citations.length }} 条</span>
          </div>
          <section v-for="group in evidenceGroups" :key="group.label" class="evidence-group" :aria-label="group.label">
            <p class="evidence-group-label">{{ group.label }}</p>
            <EvidenceCard
              v-for="citation in group.citations"
              :key="citation.id"
              :citation="citation"
              :load-detail="httpEvidenceClient.getCitation"
            />
          </section>
        </section>
      </section>

      <section v-else class="empty-state" aria-label="等待核对">
        <p class="section-label">资料范围</p>
        <h2>基于已收录资料核对医学事实</h2>
        <p>结果会显示可回查的资料版本、章节和页码。该演示使用虚构资料，不提供诊疗或处方建议。</p>
      </section>
    </section>
  </main>
</template>
