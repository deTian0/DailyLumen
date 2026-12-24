import { useState } from 'react'
import { api, errText } from '../../lib/api'
import { invalidateAsyncCache, useAsync } from '../../lib/useAsync'
import { Card, Empty, ErrorBox, Loading } from '../Common.jsx'

const TYPE_OPTIONS = [
  { value: '', label: '全部类型' },
  { value: 'expense', label: '支出' },
  { value: 'income', label: '收入' },
  { value: 'refund', label: '退款' },
  { value: 'transfer', label: '转账' },
  { value: 'adjust', label: '余额/负债调整' },
]

const PAGE_SIZE = 50

export default function FinanceTransactions({ month, cat1Options = [], readonly, toast, onChanged }) {
  const [cat1, setCat1] = useState('')
  const [txnType, setTxnType] = useState('')
  const [q, setQ] = useState('')
  const [offset, setOffset] = useState(0)
  const [editing, setEditing] = useState(null)
  const [saving, setSaving] = useState(false)

  const state = useAsync(
    (signal) => api.financeTransactions({ month, cat1, txn_type: txnType, q, limit: PAGE_SIZE, offset }, { signal }),
    [month, cat1, txnType, q, offset],
  )

  async function saveEdit(e) {
    e.preventDefault()
    if (!editing) return
    setSaving(true)
    try {
      await api.financeSaveOverride({
        txn_hash: editing.txn_hash,
        cat1: editing.cat1 || null,
        cat2: editing.cat2 || null,
        tag: editing.tag || '',
        note_extra: editing.note_extra || '',
      })
      toast?.('已保存人工标注')
      setEditing(null)
      invalidateAsyncCache()
      state.reload(true)
      onChanged?.()
    } catch (err) {
      toast?.(`保存失败：${errText(err)}`)
    } finally {
      setSaving(false)
    }
  }

  const data = state.data
  const items = data?.items || []
  const total = data?.total || 0

  return (
    <Card
      title="流水明细"
      meta={`共 ${total} 笔`}
    >
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 12 }}>
        <select value={cat1} onChange={(e) => { setCat1(e.target.value); setOffset(0) }} aria-label="按一级分类筛选">
          <option value="">全部分类</option>
          {cat1Options.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
        <select value={txnType} onChange={(e) => { setTxnType(e.target.value); setOffset(0) }} aria-label="按交易类型筛选">
          {TYPE_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
        <input
          type="search"
          placeholder="搜索备注 / 商家 / 分类 / 账户"
          value={q}
          onChange={(e) => { setQ(e.target.value); setOffset(0) }}
          style={{ minWidth: 220 }}
        />
      </div>

      {state.loading && <Loading label="加载流水明细…" />}
      {state.error && <ErrorBox error={state.error} onRetry={() => state.reload(true)} />}
      {!state.loading && !state.error && !items.length && <Empty>无匹配的流水记录。</Empty>}

      {!state.loading && !state.error && items.length > 0 && (
        <>
          <div style={{ overflowX: 'auto' }}>
            <table className="table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
              <thead>
                <tr>
                  <th style={{ textAlign: 'left', padding: '6px 8px' }}>时间</th>
                  <th style={{ textAlign: 'left', padding: '6px 8px' }}>类型</th>
                  <th style={{ textAlign: 'left', padding: '6px 8px' }}>分类</th>
                  <th style={{ textAlign: 'left', padding: '6px 8px' }}>账户</th>
                  <th style={{ textAlign: 'right', padding: '6px 8px' }}>金额</th>
                  <th style={{ textAlign: 'left', padding: '6px 8px' }}>备注 / 标签</th>
                  {!readonly && <th style={{ textAlign: 'right', padding: '6px 8px' }}>操作</th>}
                </tr>
              </thead>
              <tbody>
                {items.map((row) => (
                  <tr key={row.txn_hash} style={{ borderTop: '1px solid var(--border, rgba(148,163,184,0.2))' }}>
                    <td style={{ padding: '6px 8px', whiteSpace: 'nowrap' }}>{row.occurred_at}</td>
                    <td style={{ padding: '6px 8px', whiteSpace: 'nowrap' }}>{row.txn_type}</td>
                    <td style={{ padding: '6px 8px', whiteSpace: 'nowrap' }}>
                      {row.cat2 ? `${row.cat1}>${row.cat2}` : (row.cat1 || '—')}
                      {row.has_override && (
                        <span style={{ marginLeft: 6, fontSize: 11, padding: '1px 5px', borderRadius: 4, background: 'rgba(21,128,61,0.15)', color: '#15803d' }}>
                          已标注
                        </span>
                      )}
                    </td>
                    <td style={{ padding: '6px 8px', whiteSpace: 'nowrap' }}>
                      {row.account_to ? `${row.account} → ${row.account_to}` : row.account}
                    </td>
                    <td style={{ padding: '6px 8px', textAlign: 'right', whiteSpace: 'nowrap' }}>
                      ¥{Number(row.amount).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                    </td>
                    <td style={{ padding: '6px 8px' }}>
                      {row.note}
                      {row.tag && <span style={{ marginLeft: 6, fontSize: 11, opacity: 0.85 }}>[{row.tag}]</span>}
                      {row.note_extra && <span style={{ marginLeft: 6, fontSize: 11, opacity: 0.75 }}>{row.note_extra}</span>}
                    </td>
                    {!readonly && (
                      <td style={{ padding: '6px 8px', textAlign: 'right', whiteSpace: 'nowrap' }}>
                        <button
                          type="button"
                          className="btn-ghost"
                          style={{ fontSize: 12, padding: '2px 8px' }}
                          onClick={() => setEditing({
                            txn_hash: row.txn_hash,
                            cat1: row.cat1,
                            cat2: row.cat2,
                            tag: row.tag,
                            note_extra: row.note_extra,
                          })}
                        >
                          标注
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {editing && !readonly && (
            <form onSubmit={saveEdit} style={{ marginTop: 12, padding: 12, borderRadius: 8, border: '1px solid var(--border, rgba(148,163,184,0.3))', display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <span style={{ fontSize: 12, opacity: 0.8 }}>覆盖标注：</span>
              <input placeholder="一级分类" value={editing.cat1} onChange={(e) => setEditing({ ...editing, cat1: e.target.value })} />
              <input placeholder="二级分类" value={editing.cat2} onChange={(e) => setEditing({ ...editing, cat2: e.target.value })} />
              <input placeholder="标签（如 自我投资）" value={editing.tag} onChange={(e) => setEditing({ ...editing, tag: e.target.value })} />
              <input placeholder="补充说明" value={editing.note_extra} onChange={(e) => setEditing({ ...editing, note_extra: e.target.value })} />
              <button type="submit" className="btn-primary" disabled={saving}>{saving ? '保存中…' : '保存'}</button>
              <button type="button" className="btn-ghost" onClick={() => setEditing(null)}>取消</button>
            </form>
          )}

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 12, fontSize: 13 }}>
            <span>显示 {offset + 1}–{Math.min(offset + items.length, total)} / 共 {total} 条</span>
            <div style={{ display: 'flex', gap: 8 }}>
              <button type="button" className="btn-ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>上一页</button>
              <button type="button" className="btn-ghost" disabled={offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)}>下一页</button>
            </div>
          </div>
        </>
      )}
    </Card>
  )
}
