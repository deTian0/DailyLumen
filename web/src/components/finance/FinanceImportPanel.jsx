import { useState } from 'react'
import { api, errText } from '../../lib/api'
import { invalidateAsyncCache } from '../../lib/useAsync'
import { Card, Empty } from '../Common.jsx'

function readFileBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(new Error('读取文件失败'))
    reader.readAsDataURL(file)
  })
}

export default function FinanceImportPanel({ imports = [], readonly, toast, onImported }) {
  const [file, setFile] = useState(null)
  const [preview, setPreview] = useState(null)
  const [force, setForce] = useState(false)
  const [busy, setBusy] = useState(false)

  async function doPreview() {
    if (!file) {
      toast?.('请先选择随手记导出的 .xlsx 文件')
      return
    }
    setBusy(true)
    setPreview(null)
    try {
      const dataBase64 = await readFileBase64(file)
      const res = await api.financeImportPreview({ file_name: file.name, data_base64: dataBase64 })
      setPreview(res)
      setForce(false)
      toast?.('预览完成，确认无误后点击写入')
    } catch (err) {
      toast?.(`预览失败：${errText(err)}`)
    } finally {
      setBusy(false)
    }
  }

  async function doConfirm() {
    if (!preview?.preview_token) return
    setBusy(true)
    try {
      const res = await api.financeImportConfirm({ preview_token: preview.preview_token, force })
      if (res.status === 'skipped_duplicate') {
        toast?.('该文件已导入过，已跳过（勾选强制重导可覆盖）')
      } else {
        toast?.(`导入成功：写入 ${res.record_count} 笔，替换删除 ${res.deleted} 笔`)
      }
      setPreview(null)
      invalidateAsyncCache()
      onImported?.()
    } catch (err) {
      toast?.(`导入失败：${errText(err)}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <Card title="导入随手记账本 (.xlsx)" meta="两段式：先预览，确认后写入">
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center', marginBottom: 12 }}>
          <input
            type="file"
            accept=".xlsx"
            aria-label="选择随手记 .xlsx 文件"
            onChange={(e) => {
              setFile(e.target.files?.[0] || null)
              setPreview(null)
            }}
          />
          <button type="button" className="btn-ghost" disabled={!file || busy} onClick={doPreview}>
            {busy ? '处理中…' : '预览导入'}
          </button>
        </div>

        {preview && (
          <div style={{ padding: 12, borderRadius: 8, border: '1px solid var(--border, rgba(148,163,184,0.3))', fontSize: 13 }}>
            <div style={{ marginBottom: 6 }}>
              <strong>{preview.file_name}</strong> · 覆盖区间：{preview.date_range?.[0] || '—'} ~ {preview.date_range?.[1] || '—'}
            </div>
            <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', marginBottom: 8 }}>
              <span>总行数：{preview.total_rows}</span>
              <span>新增：<strong>{preview.to_insert}</strong></span>
              <span>窗口待删：<strong>{preview.to_delete}</strong></span>
              <span>未变：{preview.unchanged}</span>
              <span>受保护人工标注：{preview.overrides_preserved}</span>
            </div>
            {preview.by_type && (
              <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', opacity: 0.85, marginBottom: 10 }}>
                {Object.entries(preview.by_type).map(([t, info]) => (
                  <span key={t}>{t}: {info.count} 笔（¥{Number(info.amount).toLocaleString('zh-CN', { minimumFractionDigits: 2 })}）</span>
                ))}
              </div>
            )}
            {preview.already_imported && (
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginRight: 12 }}>
                <input type="checkbox" checked={force} disabled={readonly} onChange={(e) => setForce(e.target.checked)} />
                文件已导入过，强制重导（--force）
              </label>
            )}
            <button type="button" className="btn-primary" disabled={readonly || busy} onClick={doConfirm}>
              {busy ? '写入中…' : '确认写入数据库'}
            </button>
          </div>
        )}
      </Card>

      <Card title="最近导入历史">
        {!imports.length ? (
          <Empty>暂无随手记导入记录。</Empty>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
              <thead>
                <tr>
                  <th style={{ textAlign: 'left', padding: '6px 8px' }}>时间</th>
                  <th style={{ textAlign: 'left', padding: '6px 8px' }}>文件名</th>
                  <th style={{ textAlign: 'right', padding: '6px 8px' }}>笔数</th>
                  <th style={{ textAlign: 'left', padding: '6px 8px' }}>状态</th>
                </tr>
              </thead>
              <tbody>
                {imports.map((imp) => (
                  <tr key={imp.id} style={{ borderTop: '1px solid var(--border, rgba(148,163,184,0.2))' }}>
                    <td style={{ padding: '6px 8px', whiteSpace: 'nowrap' }}>{imp.imported_at}</td>
                    <td style={{ padding: '6px 8px' }}>{imp.file_name}</td>
                    <td style={{ padding: '6px 8px', textAlign: 'right' }}>{imp.record_count}</td>
                    <td style={{ padding: '6px 8px' }}>{imp.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  )
}
