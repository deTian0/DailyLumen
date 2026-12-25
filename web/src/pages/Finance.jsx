import { useEffect, useState } from 'react'
import { api } from '../lib/api'
import { hashQuery } from '../lib/route'
import { invalidateAsyncCache, useAsync } from '../lib/useAsync'
import { Markdown } from '../lib/markdown'
import { Card, CopyButton, Empty, ErrorBox, Loading } from '../components/Common.jsx'
import FinanceOverview from '../components/finance/FinanceOverview.jsx'
import FinanceTransactions from '../components/finance/FinanceTransactions.jsx'
import FinanceAssetsBudgets from '../components/finance/FinanceAssetsBudgets.jsx'
import FinanceImportPanel from '../components/finance/FinanceImportPanel.jsx'
import FinanceYearPanel from '../components/finance/FinanceYearPanel.jsx'

const TABS = [
  { id: 'overview', label: '总览' },
  { id: 'year', label: '年度与订阅' },
  { id: 'transactions', label: '流水明细' },
  { id: 'assets', label: '净资产与预算' },
  { id: 'import', label: '导入更新' },
  { id: 'markdown', label: '月报全文' },
]

const WRITE_TABS = new Set(['transactions', 'assets', 'import'])

export default function Finance({ toast, health }) {
  const readonly = health?.readonly !== false
  const [tab, setTab] = useState(() => {
    const q = hashQuery('tab')
    return TABS.some((t) => t.id === q) ? q : 'overview'
  })
  const [month, setMonth] = useState('')

  useEffect(() => {
    const nextHash = `#/finance?tab=${tab}`
    if (window.location.hash !== nextHash) {
      window.location.hash = nextHash
    }
  }, [tab])

  const monthsState = useAsync(
    (signal) => api.financeMonths({ signal }),
    [],
    { cacheKey: 'fin:months', ttlMs: 60_000 },
  )
  const months = monthsState.data?.months || []
  const activeMonth = month || monthsState.data?.latest || ''

  const monthlyState = useAsync(
    (signal) => (activeMonth ? api.financeMonthly(activeMonth, { signal }) : Promise.resolve({ month: null, summary: null, cross: null, markdown: '' })),
    [activeMonth],
    { cacheKey: activeMonth ? `fin:monthly:${activeMonth}` : undefined, ttlMs: 60_000 },
  )
  const coachState = useAsync(
    (signal) => (activeMonth && tab === 'markdown' ? api.financeCoachPrompt(activeMonth, { signal }) : Promise.resolve(null)),
    [activeMonth, tab],
    { cacheKey: activeMonth && tab === 'markdown' ? `fin:coach:${activeMonth}` : undefined, ttlMs: 60_000 },
  )
  const trendState = useAsync(
    (signal) => api.financeTrend({ months: 12 }, { signal }),
    [],
    { cacheKey: 'fin:trend:12', ttlMs: 60_000 },
  )

  function selectTab(id) {
    setTab(id)
  }

  function refreshAll() {
    invalidateAsyncCache('fin:')
    monthsState.reload(true)
    monthlyState.reload(true)
    trendState.reload(true)
  }

  const cat1Options = (monthlyState.data?.summary?.by_cat1 || []).map((c) => c.cat1)

  return (
    <div className="page">
      <div className="page-head" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 14 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
          <h1 style={{ margin: 0 }}>财务看板</h1>
          {months.length > 0 && (
            <select value={activeMonth} onChange={(e) => setMonth(e.target.value)} aria-label="选择财务月份">
              {months.map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
          )}
        </div>
        <div className="tabs" role="tablist" style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={tab === t.id}
              className={tab === t.id ? 'btn-primary' : 'btn-ghost'}
              onClick={() => selectTab(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {readonly && WRITE_TABS.has(tab) && (
        <div className="banner banner-warn" role="status" style={{ marginBottom: 12 }}>
          当前为只读模式，启动 <code>serve --enable-write</code> 后可保存修改或导入账本。
        </div>
      )}

      {monthsState.loading && <Loading label="正在加载财务数据…" />}
      {monthsState.error && <ErrorBox error={monthsState.error} onRetry={refreshAll} />}

      {!monthsState.loading && !monthsState.error && tab !== 'import' && !activeMonth && (
        <Empty
          action={(
            <button type="button" className="btn-primary" onClick={() => selectTab('import')}>
              前往导入账本
            </button>
          )}
        >
          库中暂无财务流水数据，请先上传随手记导出的 .xlsx 账本。
        </Empty>
      )}

      {!monthsState.loading && !monthsState.error && tab === 'import' && (
        <FinanceImportPanel
          imports={monthsState.data?.imports || []}
          readonly={readonly}
          toast={toast}
          onImported={refreshAll}
        />
      )}

      {!monthsState.loading && !monthsState.error && activeMonth && tab === 'overview' && (
        monthlyState.loading ? <Loading label="正在计算月度摘要…" /> :
          monthlyState.error ? <ErrorBox error={monthlyState.error} onRetry={refreshAll} /> : (
            <FinanceOverview
              summary={monthlyState.data?.summary}
              cross={monthlyState.data?.cross}
              trend={trendState.data?.items || []}
              onSelectMonth={(m) => setMonth(m)}
            />
          )
      )}

      {!monthsState.loading && !monthsState.error && activeMonth && tab === 'year' && (
        <FinanceYearPanel defaultYear={Number(activeMonth.slice(0, 4)) || undefined} />
      )}

      {!monthsState.loading && !monthsState.error && activeMonth && tab === 'transactions' && (
        <FinanceTransactions
          month={activeMonth}
          cat1Options={cat1Options}
          readonly={readonly}
          toast={toast}
          onChanged={refreshAll}
        />
      )}

      {!monthsState.loading && !monthsState.error && activeMonth && tab === 'assets' && (
        <FinanceAssetsBudgets
          month={activeMonth}
          readonly={readonly}
          toast={toast}
          onChanged={refreshAll}
        />
      )}

      {!monthsState.loading && !monthsState.error && activeMonth && tab === 'markdown' && (
        <Card
          title={`${activeMonth} 月报全文`}
          actions={(
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {coachState.data?.markdown && (
                <CopyButton text={coachState.data.markdown} toast={toast} label="复制月度 AI 教练包" />
              )}
              <CopyButton text={monthlyState.data?.markdown || ''} toast={toast} />
            </div>
          )}
        >
          {monthlyState.data?.markdown
            ? <Markdown source={monthlyState.data.markdown} />
            : <Empty>暂无可渲染的月报。</Empty>}
        </Card>
      )}
    </div>
  )
}
