import type { AnswerResponse, Citation, EvidenceClient, SearchFilters } from './evidence'

const contraindicationCitation: Citation = {
  id: 'CIT-ALP-2024-4.3-P12',
  documentTitle: '阿尔法宁片说明书（演示资料）',
  organization: '示例药品资料中心',
  documentType: '药品说明书',
  version: '2024.03',
  effectiveDate: '2024-03-01',
  sectionPath: '4.3 禁忌症',
  page: 12,
  excerpt: '对本品活性成分或任一辅料已知有严重超敏反应的患者禁用。',
  context: '4.3 禁忌症\n对本品活性成分或任一辅料已知有严重超敏反应的患者禁用。处方前应核对既往过敏史及辅料信息。',
  sourceUrl: 'https://example.invalid/documents/alpanin-2024-03',
}

const oldAdverseReactionCitation: Citation = {
  id: 'CIT-ALP-2023-4.8-P18',
  documentTitle: '阿尔法宁片说明书（演示资料）',
  organization: '示例药品资料中心',
  documentType: '药品说明书',
  version: '2023.06',
  effectiveDate: '2023-06-15',
  sectionPath: '4.8 不良反应',
  page: 18,
  excerpt: '上市后报告中曾观察到皮疹和瘙痒。',
  context: '4.8 不良反应\n上市后报告中曾观察到皮疹和瘙痒。报告频率无法根据现有资料可靠估计。',
  sourceUrl: 'https://example.invalid/documents/alpanin-2023-06',
}

const newAdverseReactionCitation: Citation = {
  id: 'CIT-ALP-2024-4.8-P19',
  documentTitle: '阿尔法宁片说明书（演示资料）',
  organization: '示例药品资料中心',
  documentType: '药品说明书',
  version: '2024.03',
  effectiveDate: '2024-03-01',
  sectionPath: '4.8 不良反应',
  page: 19,
  excerpt: '更新版本将皮疹列为常见不良反应，并增加了荨麻疹的上市后报告。',
  context: '4.8 不良反应\n更新版本将皮疹列为常见不良反应，并增加了荨麻疹的上市后报告。应结合当前获批说明书核对不良反应信息。',
  sourceUrl: 'https://example.invalid/documents/alpanin-2024-03',
}

function includesAny(value: string, keywords: string[]): boolean {
  return keywords.some((keyword) => value.includes(keyword))
}

function matchesDocumentType(filters: SearchFilters, documentType: SearchFilters['documentType']): boolean {
  return filters.documentType === 'all' || filters.documentType === documentType
}

function matchesOrganization(filters: SearchFilters, organization: SearchFilters['organization']): boolean {
  return filters.organization === 'all' || filters.organization === organization
}

function matchesPublication(filters: SearchFilters, citation: Citation): boolean {
  return (filters.version === 'all' || filters.version === citation.version)
    && (filters.effectiveDate === 'all' || filters.effectiveDate === citation.effectiveDate)
}

function hasMatchingCitation(filters: SearchFilters, citation: Citation): boolean {
  return matchesPublication(filters, citation)
}

export const mockEvidenceClient: EvidenceClient = {
  async answer(query, filters) {
    const normalizedQuery = query.trim()
    const supportsDrugLabel = matchesDocumentType(filters, 'drug_label')
      && matchesOrganization(filters, '示例药品资料中心')

    if (includesAny(normalizedQuery, ['剂量', '处方', '怎么用药', '治疗方案'])) {
      return {
        status: 'out_of_scope',
        query: normalizedQuery,
        summary: '该问题涉及个体化用药或治疗决策，超出本工具的资料核对范围。',
        detail: '请依据完整临床信息由具备资质的医疗专业人员作出判断，并核对权威原始资料。',
        citations: [],
      }
    }

    if (supportsDrugLabel && includesAny(normalizedQuery, ['禁忌症', '禁用', '过敏'])) {
      const citations = [contraindicationCitation].filter((citation) => hasMatchingCitation(filters, citation))
      if (!citations.length) {
        return insufficientEvidenceResponse(normalizedQuery)
      }

      return {
        status: 'answered',
        query: normalizedQuery,
        summary: '演示资料显示：对阿尔法宁片活性成分或任一辅料有严重超敏反应的患者禁用。',
        citations,
      }
    }

    if (supportsDrugLabel && includesAny(normalizedQuery, ['不良反应', '皮疹', '版本差异'])) {
      const citations = [oldAdverseReactionCitation, newAdverseReactionCitation]
        .filter((citation) => hasMatchingCitation(filters, citation))

      if (!citations.length) {
        return insufficientEvidenceResponse(normalizedQuery)
      }

      if (citations.length === 1) {
        return {
          status: 'answered',
          query: normalizedQuery,
          summary: `演示资料显示：${citations[0].excerpt}`,
          detail: '当前筛选条件仅保留一个资料版本，无法据此判断版本间是否存在差异。',
          citations,
        }
      }

      return {
        status: 'conflicting_sources',
        query: normalizedQuery,
        summary: '不同版本的演示说明书对皮疹的描述存在差异，不能合并为单一结论。',
        detail: '核对时请优先使用适用于当前场景的最新获批版本，并保留版本差异记录。',
        citations,
      }
    }

    return insufficientEvidenceResponse(normalizedQuery, supportsDrugLabel)
  },
}

function insufficientEvidenceResponse(query: string, includeNearestCitation = false): AnswerResponse {
  return {
      status: 'insufficient_evidence',
      query,
      summary: '当前已收录的演示资料不足以支持对此问题作出结论。',
      detail: '这不表示医学上不存在相关信息。请核对权威原始资料，或在资料库补充相应来源后重试。',
      citations: includeNearestCitation ? [contraindicationCitation] : [],
  }
}
