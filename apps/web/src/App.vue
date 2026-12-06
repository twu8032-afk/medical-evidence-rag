<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import EvidenceCard from './components/EvidenceCard.vue'
import type { AnswerResponse, SearchFilters } from './api/evidence'
import type { GenerationResponse } from './api/generation'
import { GenerationApiError, httpGenerationClient } from './api/generation'
import { getHealthStatus } from './api/health'
import { httpEvidenceClient } from './api/httpEvidenceClient'

type AnswerMode = 'deterministic' | 'generation'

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
const answerMode = ref<AnswerMode>('deterministic')
const generationResult = ref<GenerationResponse | null>(null)
const isGenerating = ref(false)
const generationError = ref<string | null>(null)
const highlightedGenerationCitationId = ref<string | null>(null)
const submittedQuery = ref('')
const serviceStatus = ref<'checking' | 'connected' | 'unavailable'>('checking')
const activeRequest = ref<AbortController | null>(null)
const activeGenerationRequest = ref<AbortController | null>(null)
let citationHighlightTimeout: number | undefined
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
  if (answerMode.value !== 'deterministic' || !query.value.trim()) {
    return
  }

  activeRequest.value?.abort()
  const request = new AbortController()
  activeRequest.value = request
  isSearching.value = true
  searchError.value = null
  result.value = null
  submittedQuery.value = query.value.trim()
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

async function submitGeneration() {
  if (!query.value.trim() || isGenerating.value) return

  const request = new AbortController()
  activeGenerationRequest.value = request
  isGenerating.value = true
  generationError.value = null
  generationResult.value = null
  submittedQuery.value = query.value.trim()
  try {
    generationResult.value = await httpGenerationClient.generate(query.value, filters.value, request.signal)
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') return
    generationResult.value = null
    if (error instanceof GenerationApiError) {
      generationError.value = error.code === 'generation_unavailable'
        ? '生成功能当前未开启'
        : error.status === 503
          ? 'AI 受控生成功能暂不可用，本次未生成结果。'
          : 'AI 受控生成请求未完成。'
    } else {
      generationError.value = '网络连接异常，AI 受控生成请求未完成。'
    }
  } finally {
    if (activeGenerationRequest.value === request) {
      activeGenerationRequest.value = null
      isGenerating.value = false
    }
  }
}

async function submitCurrentMode() {
  if (answerMode.value === 'generation') {
    await submitGeneration()
    return
  }
  await submitSearch()
}

function loadScenario(scenarioQuery: string) {
  query.value = scenarioQuery
  syncPilotWithQuery(scenarioQuery)
}

function focusGenerationCitation(citationId: string) {
  highlightedGenerationCitationId.value = citationId
  document.getElementById(`generation-evidence-${citationId}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  if (citationHighlightTimeout !== undefined) window.clearTimeout(citationHighlightTimeout)
  citationHighlightTimeout = window.setTimeout(() => {
    highlightedGenerationCitationId.value = null
    citationHighlightTimeout = undefined
  }, 1600)
}

watch(query, (value) => {
  syncPilotWithQuery(value)
})
watch(selectedPilot, () => {
  const record = selectedRecord()
  if (!query.value.toLocaleLowerCase().includes(record.title.toLocaleLowerCase())) query.value = `${record.title} `
  applyPilotRecord()
})

watch(answerMode, () => {
  activeRequest.value?.abort()
  activeGenerationRequest.value?.abort()
  result.value = null
  generationResult.value = null
  searchError.value = null
  generationError.value = null
  highlightedGenerationCitationId.value = null
  submittedQuery.value = ''
})

onBeforeUnmount(() => {
  if (citationHighlightTimeout !== undefined) window.clearTimeout(citationHighlightTimeout)
})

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
      <form class="query-panel" @submit.prevent="submitCurrentMode">
        <label for="query">核对问题</label>
        <div class="mode-switch" role="group" aria-label="结果模式">
          <button
            type="button"
            class="mode-button"
            :class="{ active: answerMode === 'deterministic' }"
            :aria-pressed="answerMode === 'deterministic'"
            :disabled="isSearching || isGenerating"
            @click="answerMode = 'deterministic'"
          >确定性证据摘要</button>
          <button
            type="button"
            class="mode-button"
            :class="{ active: answerMode === 'generation' }"
            :aria-pressed="answerMode === 'generation'"
            :disabled="isSearching || isGenerating"
            @click="answerMode = 'generation'"
          >AI 受控生成</button>
        </div>
        <div class="query-row">
          <input id="query" v-model="query" name="query" autocomplete="off" placeholder="输入药品名称或标签章节关键词" />
          <button type="submit" :disabled="isSearching || isGenerating || !query.trim()">
            {{ isSearching ? '核对中...' : isGenerating ? '生成中...' : answerMode === 'generation' ? '生成回答' : '核对资料' }}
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
        <p class="query-guidance">
          提问提示：单次核对仅基于有限证据切片，请尽量聚焦单个药品与具体章节（如“ARTHROTEC 黑框警告”、“PACLITAXEL 用法用量”、“Amikacin 肾功能不全患者注意事项”），避免一次要求列出整份说明书全部章节。
        </p>
      </form>

      <section v-if="answerMode === 'deterministic' && searchError" class="results service-error" aria-live="polite" aria-label="服务错误">
        <div class="result-heading">
          <div>
            <p class="result-query">{{ submittedQuery }}</p>
            <h2>暂时无法核对</h2>
          </div>
          <span class="status service-unavailable">服务不可用</span>
        </div>
        <section class="answer" aria-label="服务错误详情">
          <p>{{ searchError }}</p>
          <p class="detail">系统不会把服务失败伪装成“证据不足”，也不会自动切换到其他检索策略。</p>
        </section>
      </section>

      <section v-else-if="answerMode === 'deterministic' && result" class="results" aria-live="polite" aria-label="核对结果">
        <div class="result-heading">
          <div>
            <p class="result-query">{{ submittedQuery }}</p>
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

      <section v-else-if="answerMode === 'generation' && generationError" class="results service-error" aria-live="polite" aria-label="生成服务错误">
        <div class="result-heading">
          <div>
            <p class="result-query">{{ submittedQuery }}</p>
            <h2>AI 受控生成暂不可用</h2>
          </div>
          <span class="status service-unavailable">服务不可用</span>
        </div>
        <section class="answer" aria-label="生成服务错误详情">
          <p>{{ generationError }}</p>
        </section>
      </section>

      <section v-else-if="answerMode === 'generation' && generationResult" class="results generation-result" aria-live="polite" aria-label="AI 受控生成结果">
        <div class="result-heading">
          <div>
            <p class="result-query">{{ submittedQuery }}</p>
            <h2>AI 受控生成结果</h2>
          </div>
          <span class="status" :class="generationResult.status">
            {{ generationResult.status === 'answered' ? '已生成受控结论' : '证据不足' }}
          </span>
        </div>

        <section class="answer" :class="generationResult.status" aria-label="生成状态">
          <p>{{ generationResult.status === 'answered' ? '以下内容由受控生成链路依据本次已授权证据生成。' : '当前证据不足以生成可验证结论。' }}</p>
        </section>

        <section v-if="generationResult.status === 'answered'" class="answer-summary" aria-label="AI 受控生成结论">
          <p class="section-label">受控生成结论</p>
          <ul>
            <li v-for="claim in generationResult.claims" :key="claim.text">
              <span>{{ claim.text }}</span>
              <a
                v-for="citationId in claim.citationIds"
                :key="citationId"
                class="claim-citation"
                :href="`#generation-evidence-${citationId}`"
                @click.prevent="focusGenerationCitation(citationId)"
              >{{ citationId }}</a>
            </li>
          </ul>
        </section>

        <section
          v-if="generationResult.status === 'answered' && generationResult.evidence.length"
          class="evidence-list generation-evidence-list"
          aria-labelledby="generation-evidence-heading"
        >
          <div class="evidence-heading">
            <div>
              <p class="section-label">已验证引用依据</p>
              <h2 id="generation-evidence-heading">原文证据</h2>
            </div>
            <span>{{ generationResult.evidence.length }} 条</span>
          </div>
          <EvidenceCard
            v-for="citation in generationResult.evidence"
            :key="citation.id"
            :citation="citation"
            :card-id="`generation-evidence-${citation.id}`"
            :highlighted="highlightedGenerationCitationId === citation.id"
          />
        </section>

        <section v-if="generationResult.limitations.length" class="generation-limitations" aria-label="生成限制">
          <p class="section-label">限制</p>
          <ul>
            <li v-for="limitation in generationResult.limitations" :key="limitation">{{ limitation }}</li>
          </ul>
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
