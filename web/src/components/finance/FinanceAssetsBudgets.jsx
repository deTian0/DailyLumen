import { useState } from 'react'
import { api, errText } from '../../lib/api'
import { invalidateAsyncCache, useAsync } from '../../lib/useAsync'
import { Card, Empty, ErrorBox, Loading } from '../Common.jsx'
import FinanceNetworthChart from './FinanceNetworthChart.jsx'

const fmtCny = (v) => (v == null ? '—' : `¥${Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`)

export default function FinanceAssetsBudgets({ month, readonly, toast, onChanged }) {
  const snapsState = useAsync((signal) => api.financeSnapshots(month, { signal }), [month])
  const budgetsState = useAsync((signal) => api.financeBudgets(month, { signal }), [month])

  const [snapRows, setSnapRows] = useState([
    { account: '', kind: 'asset', balance: '', currency: 'CNY', cny_amount: '', note: '' },
  ])
  const [snapBusy, setSnapBusy] = useState(false)

  const [budgetScope, setBudgetScope] = useState('default')
  const [budgetCat, setBudgetCat] = useState('_TOTAL_')
  const [budgetAmt, setBudgetAmt] = useState('')
  const [budgetBusy, setBudgetBusy] = useState(false)

  function copyFromExisting() {
    const items = snapsState.data?.items || []
    if (!items.length) {
      toast?.('暂无上一快照可复制')
      return
    }
    setSnapRows(items.map((r) => ({
      account: r.account,
      kind: r.kind,
      balance: String(r.balance),
      currency: r.currency || 'CNY',
      cny_amount: String(r.cny_amount),
      note: r.note || '',
    })))
    toast?.(`已预填 ${items.length} 个账户，修改金额后点击保存即可`)
  }

  async function saveSnapshots(e) {
    e.preventDefault()
    const valid = snapRows.filter((r) => r.account.trim() && r.balance !== '')
    if (!valid.length) {
      toast?.('请至少填写一个账户和金额')
      return
    }
    setSnapBusy(true)
    try {
      await api.financeSaveSnapshots({
        month,
        items: valid.map((r) => ({
          account: r.account.trim(),
          kind: r.kind,
          balance: Number(r.balance),
          currency: r.currency || 'CNY',
          cny_amount: r.cny_amount !== '' ? Number(r.cny_amount) : null,
          note: r.note || '',
        })),
      })
      toast?.('余额快照已保存')
      invalidateAsyncCache()
      snapsState.reload(true)
      onChanged?.()
    } catch (err) {
      toast?.(`保存失败：${errText(err)}`)
    } finally {
      setSnapBusy(false)
    }
  }

  async function saveBudget(e) {
    e.preventDefault()
    if (!budgetCat.trim() || budgetAmt === '') return
    setBudgetBusy(true)
    try {
      const targetMonth = budgetScope === 'month' ? month : 'default'
      await api.financeSaveBudgets({
        month: targetMonth,
        items: [{ cat1: budgetCat.trim(), amount: Number(budgetAmt) }],
      })
      toast?.('预算已保存')
      setBudgetAmt('')
      invalidateAsyncCache()
      budgetsState.reload(true)
      onChanged?.()
    } catch (err) {
      toast?.(`保存失败：${errText(err)}`)
    } finally {
      setBudgetBusy(false)
    }
  }

  const nw = snapsState.data?.net_worth
  const snapItems = snapsState.data?.items || []
  const bData = budgetsState.data

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <FinanceNetworthChart targetMonths={6} />
      <Card
        title={`月末账户余额快照（${snapsState.data?.month || month || '—'}）`}
        meta={nw
          ? `净资产 ${fmtCny(nw.net_worth)} · 应急金(总支出/刚性) ${nw.emergency_months_total ?? nw.emergency_months ?? '—'}/${nw.emergency_months_rigid ?? '—'} 个月`
          : '暂无快照'}
        actions={!readonly && snapItems.length > 0 && (
          <button type="button" className="btn-ghost" onClick={copyFromExisting}>
            从当前快照复制账户清单
          </button>
        )}
      >
        {snapsState.loading && <Loading label="加载余额快照…" />}
        {snapsState.error && <ErrorBox error={snapsState.error} onRetry={() => snapsState.reload(true)} />}
        {!snapsState.loading && !snapsState.error && (
          <>
            {nw && (
              <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', fontSize: 13, marginBottom: 12 }}>
                <span>总资产：<strong>{fmtCny(nw.total_asset)}</strong></span>
                <span>总负债：<strong>{fmtCny(nw.total_debt)}</strong></span>
                <span>净资产：<strong>{fmtCny(nw.net_worth)}</strong></span>
                <span>流动资产：<strong>{fmtCny(nw.liquid_asset)}</strong></span>
                <span>应急金（总支出）：<strong>{(nw.emergency_months_total ?? nw.emergency_months) != null ? `${nw.emergency_months_total ?? nw.emergency_months} 个月` : '—'}</strong></span>
                <span>应急金（刚性）：<strong>{nw.emergency_months_rigid != null ? `${nw.emergency_months_rigid} 个月` : '—'}</strong></span>
              </div>
            )}
            {snapItems.length === 0 ? (
              <Empty>暂无账户余额快照。</Empty>
            ) : (
              <div style={{ overflowX: 'auto', marginBottom: 12 }}>
                <table className="table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
                  <thead>
                    <tr>
                      <th style={{ textAlign: 'left', padding: '6px 8px' }}>类型</th>
                      <th style={{ textAlign: 'left', padding: '6px 8px' }}>账户</th>
                      <th style={{ textAlign: 'right', padding: '6px 8px' }}>原币余额</th>
                      <th style={{ textAlign: 'right', padding: '6px 8px' }}>折合 CNY</th>
                    </tr>
                  </thead>
                  <tbody>
                    {snapItems.map((r) => (
                      <tr key={r.account} style={{ borderTop: '1px solid var(--border, rgba(148,163,184,0.2))' }}>
                        <td style={{ padding: '6px 8px' }}>{r.kind === 'asset' ? '资产' : '负债'}</td>
                        <td style={{ padding: '6px 8px' }}>{r.account}</td>
                        <td style={{ padding: '6px 8px', textAlign: 'right' }}>{Number(r.balance).toLocaleString('zh-CN', { minimumFractionDigits: 2 })} {r.currency}</td>
                        <td style={{ padding: '6px 8px', textAlign: 'right' }}>{fmtCny(r.cny_amount)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <form onSubmit={saveSnapshots} style={{ display: 'grid', gap: 8 }}>
              <div style={{ fontSize: 13, fontWeight: 600 }}>录入 / 更新 {month} 余额快照</div>
              {snapRows.map((row, idx) => (
                <div key={idx} style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                  <input
                    placeholder="账户名"
                    value={row.account}
                    disabled={readonly}
                    onChange={(e) => {
                      const next = [...snapRows]
                      next[idx] = { ...row, account: e.target.value }
                      setSnapRows(next)
                    }}
                  />
                  <select
                    value={row.kind}
                    disabled={readonly}
                    onChange={(e) => {
                      const next = [...snapRows]
                      next[idx] = { ...row, kind: e.target.value }
                      setSnapRows(next)
                    }}
                  >
                    <option value="asset">资产</option>
                    <option value="debt">负债</option>
                  </select>
                  <input
                    type="number"
                    step="0.01"
                    placeholder="金额"
                    value={row.balance}
                    disabled={readonly}
                    onChange={(e) => {
                      const next = [...snapRows]
                      next[idx] = { ...row, balance: e.target.value }
                      setSnapRows(next)
                    }}
                    style={{ width: 120 }}
                  />
                  <input
                    placeholder="币种"
                    value={row.currency}
                    disabled={readonly}
                    onChange={(e) => {
                      const next = [...snapRows]
                      next[idx] = { ...row, currency: e.target.value }
                      setSnapRows(next)
                    }}
                    style={{ width: 70 }}
                  />
                  <input
                    type="number"
                    step="0.01"
                    placeholder="折合 CNY（可选）"
                    value={row.cny_amount}
                    disabled={readonly}
                    onChange={(e) => {
                      const next = [...snapRows]
                      next[idx] = { ...row, cny_amount: e.target.value }
                      setSnapRows(next)
                    }}
                    style={{ width: 130 }}
                  />
                </div>
              ))}
              <div style={{ display: 'flex', gap: 8 }}>
                <button
                  type="button"
                  className="btn-ghost"
                  disabled={readonly}
                  onClick={() => setSnapRows([...snapRows, { account: '', kind: 'asset', balance: '', currency: 'CNY', cny_amount: '', note: '' }])}
                >
                  + 添加一行
                </button>
                <button type="submit" className="btn-primary" disabled={readonly || snapBusy}>
                  {snapBusy ? '保存中…' : '保存快照'}
                </button>
              </div>
            </form>
          </>
        )}
      </Card>

      <Card title="月度预算设置">
        {budgetsState.loading && <Loading label="加载预算…" />}
        {budgetsState.error && <ErrorBox error={budgetsState.error} onRetry={() => budgetsState.reload(true)} />}
        {!budgetsState.loading && !budgetsState.error && (
          <>
            {!Object.keys(bData?.effective || {}).length ? (
              <Empty>暂无预算设置。</Empty>
            ) : (
              <div style={{ overflowX: 'auto', marginBottom: 12 }}>
                <table className="table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
                  <thead>
                    <tr>
                      <th style={{ textAlign: 'left', padding: '6px 8px' }}>分类</th>
                      <th style={{ textAlign: 'right', padding: '6px 8px' }}>生效预算</th>
                      <th style={{ textAlign: 'left', padding: '6px 8px' }}>来源</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(bData.effective).sort().map(([cat, amt]) => {
                      const isMonth = Object.prototype.hasOwnProperty.call(bData.month_budgets || {}, cat)
                      return (
                        <tr key={cat} style={{ borderTop: '1px solid var(--border, rgba(148,163,184,0.2))' }}>
                          <td style={{ padding: '6px 8px' }}>{cat === '_TOTAL_' ? '月总支出 (_TOTAL_)' : cat}</td>
                          <td style={{ padding: '6px 8px', textAlign: 'right' }}>{fmtCny(amt)}</td>
                          <td style={{ padding: '6px 8px' }}>{isMonth ? `${bData.month} 覆盖` : 'default 默认'}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}

            <form onSubmit={saveBudget} style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <select value={budgetScope} disabled={readonly} onChange={(e) => setBudgetScope(e.target.value)}>
                <option value="default">default 默认模板</option>
                <option value="month">仅 {month}</option>
              </select>
              <input placeholder="一级分类或 _TOTAL_" value={budgetCat} disabled={readonly} onChange={(e) => setBudgetCat(e.target.value)} />
              <input type="number" step="0.01" min="0" placeholder="预算金额" value={budgetAmt} disabled={readonly} onChange={(e) => setBudgetAmt(e.target.value)} style={{ width: 120 }} />
              <button type="submit" className="btn-primary" disabled={readonly || budgetBusy}>
                {budgetBusy ? '保存中…' : '保存预算'}
              </button>
            </form>
          </>
        )}
      </Card>
    </div>
  )
}
