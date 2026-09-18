<script setup lang="ts">
import { computed, ref } from 'vue'

import EvidenceCard from './components/EvidenceCard.vue'
import type { AnswerResponse, SearchFilters } from './api/evidence'
import { mockEvidenceClient } from './api/mockEvidenceClient'

const query = ref('阿尔法宁片有哪些禁忌症？')
const filters = ref<SearchFilters>({ documentType: 'all', organization: 'all' })
const result = ref<AnswerResponse | null>(null)
const isSearching = ref(false)

const statusLabel = computed(() => {
  const labels = {
    answered: '已核对到依据',
    insufficient_evidence: '证据不足',
    conflicting_sources: '来源存在差异',
    out_of_scope: '超出资料核对范围',
  }
  return result.value ? labels[result.value.status] : ''
})

async function submitSearch() {
  if (!query.value.trim()) {
    return
  }

  isSearching.value = true
  result.value = await mockEvidenceClient.answer(query.value, filters.value)
  isSearching.value = false
}

function loadScenario(scenarioQuery: string) {
  query.value = scenarioQuery
  void submitSearch()
}
</script>

<template>
  <main>
    <header class="topbar">
      <div class="brand">
        <p class="product-tag">资料核对工作台</p>
        <h1>医疗循证资料检索助手</h1>
      </div>
      <p class="demo-tag">MVP-0 演示资料</p>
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

        <section class="answer" :class="result.status" aria-label="结论">
          <p>{{ result.summary }}</p>
          <p v-if="result.detail" class="detail">{{ result.detail }}</p>
        </section>

        <section v-if="result.citations.length" class="evidence-list" aria-labelledby="evidence-heading">
          <div class="evidence-heading">
            <div>
              <p class="section-label">可回查依据</p>
              <h2 id="evidence-heading">原文证据</h2>
            </div>
            <span>{{ result.citations.length }} 条</span>
          </div>
          <EvidenceCard
            v-for="citation in result.citations"
            :key="citation.id"
            :citation="citation"
            :highlighted="result.status === 'conflicting_sources'"
          />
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
