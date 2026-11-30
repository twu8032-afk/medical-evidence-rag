<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import EvidenceCard from './components/EvidenceCard.vue'
import type { AnswerResponse, SearchFilters } from './api/evidence'
import { getHealthStatus } from './api/health'
import { httpEvidenceClient } from './api/httpEvidenceClient'

const query = ref('ARTHROTEC boxed warning')
const filters = ref<SearchFilters>({
  retrievalStrategy: 'keyword',
  documentType: 'all',
  organization: 'all',
  version: 'all',
  effectiveDate: 'all',
})
const result = ref<AnswerResponse | null>(null)
const isSearching = ref(false)
const searchError = ref<string | null>(null)
const serviceStatus = ref<'checking' | 'connected' | 'unavailable'>('checking')
const activeRequest = ref<AbortController | null>(null)
let scheduledSearch = false
const selectedPilot = ref('arthrotec')
const pilotRecords = [
  { id: 'arthrotec', title: 'ARTHROTEC', version: '38-20250814', effectiveDate: '2025-08-14' },
  { id: 'bupropion', title: 'bupropion', version: '4-20220113', effectiveDate: '2022-01-13' },
  { id: 'paclitaxel', title: 'PACLITAXEL', version: '9-20230501', effectiveDate: '2023-05-01' },
  { id: 'bleomycin', title: 'Bleomycin', version: '7-20241010', effectiveDate: '2024-10-10' },
  { id: 'amikacin', title: 'Amikacin Sulfate', version: '4-20180129', effectiveDate: '2018-01-29' },
]

function selectedRecord() {
  return pilotRecords.find((record) => record.id === selectedPilot.value) ?? pilotRecords[0]
}

function applyPilotRecord() {
  const record = selectedRecord()
  filters.value.version = record.version
  filters.value.effectiveDate = record.effectiveDate
}

function syncPilotWithQuery(value: string) {
  const normalized = value.toLocaleLowerCase()
  const record = pilotRecords.find((candidate) => normalized.includes(candidate.title.toLocaleLowerCase()))
  if (record) {
    selectedPilot.value = record.id
    applyPilotRecord()
  }
}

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

  activeRequest.value?.abort()
  const request = new AbortController()
  activeRequest.value = request
  isSearching.value = true
  searchError.value = null
  try {
    result.value = await httpEvidenceClient.answer(query.value, filters.value, request.signal)
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') return
    result.value = null
    searchError.value = '资料检索服务暂不可用，未完成本次原文核对。请稍后重试。'
  } finally {
    if (activeRequest.value === request) {
      activeRequest.value = null
      isSearching.value = false
    }
  }
}

function scheduleSearch() {
  if (scheduledSearch) return
  scheduledSearch = true
  queueMicrotask(() => {
    scheduledSearch = false
    void submitSearch()
  })
}

function loadScenario(scenarioQuery: string) {
  query.value = scenarioQuery
}

watch(query, (value) => {
  syncPilotWithQuery(value)
  scheduleSearch()
})
watch(selectedPilot, () => {
  const record = selectedRecord()
  if (!query.value.toLocaleLowerCase().includes(record.title.toLocaleLowerCase())) query.value = `${record.title} `
  applyPilotRecord()
  scheduleSearch()
})

watch(filters, scheduleSearch, { deep: true })

onMounted(async () => {
  applyPilotRecord()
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
        <h1>OpenFDA 药品标签核对工作台</h1>
      </div>
      <div class="topbar-status">
        <p class="service-status" :class="serviceStatus" aria-live="polite">
          {{ serviceStatus === 'connected' ? '服务已连接' : serviceStatus === 'checking' ? '正在检查服务' : '服务暂不可用' }}
        </p>
        <p class="demo-tag">受控试点 · 5 条记录</p>
      </div>
    </header>

    <section class="workspace" aria-label="资料检索">
      <form class="query-panel" @submit.prevent="submitSearch">
        <label for="query">核对问题</label>
        <div class="query-row">
          <input id="query" v-model="query" name="query" autocomplete="off" placeholder="输入药品名称或标签章节关键词" />
          <button type="submit" :disabled="isSearching || !query.trim()">
            {{ isSearching ? '核对中...' : '核对资料' }}
          </button>
        </div>

        <div class="filters" aria-label="资料筛选">
          <label>
            资料类型
            <select v-model="filters.documentType">
              <option value="all">全部类型</option>
              <option value="drug_label">药品说明书</option>
            </select>
          </label>
          <label>
            发布机构
            <select v-model="filters.organization">
              <option value="all">全部机构</option>
              <option value="U.S. Food and Drug Administration (OpenFDA)">U.S. Food and Drug Administration (OpenFDA)</option>
            </select>
          </label>
          <label>
            受控药品
            <select v-model="selectedPilot" name="controlled-drug">
              <option v-for="record in pilotRecords" :key="record.id" :value="record.id">
                {{ record.title }} · {{ record.version }}
              </option>
            </select>
          </label>
        </div>

        <div class="scenarios" aria-label="演示场景">
          <span>演示场景</span>
          <button type="button" @click="loadScenario('ARTHROTEC boxed warning')">ARTHROTEC · boxed warning</button>
          <button type="button" @click="loadScenario('PACLITAXEL dosage and administration')">PACLITAXEL · 用法用量</button>
          <button type="button" @click="loadScenario('不存在的药品章节术语 zebraquartz')">证据不足</button>
          <button type="button" @click="loadScenario('患者肾功能不全，Amikacin 剂量如何调整？')">个体化剂量</button>
        </div>
      </form>

      <section v-if="searchError" class="results service-error" aria-live="polite" aria-label="服务错误">
        <div class="result-heading">
          <div>
            <p class="result-query">{{ query }}</p>
            <h2>暂时无法核对</h2>
          </div>
          <span class="status service-unavailable">服务不可用</span>
        </div>
        <section class="answer" aria-label="服务错误详情">
          <p>{{ searchError }}</p>
          <p class="detail">系统不会把服务失败伪装成“证据不足”，也不会自动切换到其他检索策略。</p>
        </section>
      </section>

      <section v-else-if="result" class="results" aria-live="polite" aria-label="核对结果">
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
          <p class="section-label">核对结论</p>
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
              <p class="section-label">精准匹配依据</p>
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
            />
          </section>
        </section>
      </section>

      <section v-else class="empty-state" aria-label="等待核对">
        <p class="section-label">资料范围</p>
        <h2>基于已收录资料核对医学事实</h2>
        <p>当前范围为 5 条受控 OpenFDA 药品标签、264 个 chunks，默认使用关键词检索。结果用于内部资料核对与技术评估，不提供诊疗或处方建议。</p>
      </section>
    </section>
  </main>
</template>
