// P9.1：发送前展示脱敏后的 LLM payload，确认才继续；拒绝 → payload_rejected。
import { useEffect, useId, useState } from 'react'
import { api } from '../lib/api'
import { ErrorBox } from './Common'

export function PayloadPreviewModal({
  open,
  text,
  purpose = 'llm',
  meta = {},
  onApproved,
  onRejected,
  onClose,
  title = '发送内容预览（已脱敏）',
}) {
  const titleId = useId()
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [preview, setPreview] = useState(null)

  useEffect(() => {
    if (!open) {
      setPreview(null)
      setErr(null)
      return undefined
    }
    let cancelled = false
    setBusy(true)
    setErr(null)
    api.llmPayloadPreview({ text, purpose, meta })
      .then((p) => { if (!cancelled) setPreview(p) })
      .catch((e) => { if (!cancelled) setErr(e) })
      .finally(() => { if (!cancelled) setBusy(false) })
    return () => { cancelled = true }
  }, [open, text, purpose, JSON.stringify(meta)])

  useEffect(() => {
    if (!open) return undefined
    const onKey = (e) => {
      if (e.key === 'Escape' && !busy) onClose?.()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, busy, onClose])

  if (!open) return null

  async function decide(approve) {
    if (!preview?.token) return
    setBusy(true)
    setErr(null)
    try {
      if (!approve) {
        try {
          await api.llmPayloadDecide({ token: preview.token, approve: false })
        } catch (e) {
          // 403 payload_rejected 是预期
          if (e?.code !== 'payload_rejected') throw e
        }
        onRejected?.(preview)
        onClose?.()
        return
      }
      const r = await api.llmPayloadDecide({ token: preview.token, approve: true })
      onApproved?.(r, preview)
      onClose?.()
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="modal-backdrop" role="presentation" onClick={() => !busy && onClose?.()}>
      <div
        className="modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onClick={(e) => e.stopPropagation()}
      >
        <header className="modal-head">
          <h2 id={titleId}>{title}</h2>
          <button type="button" className="btn-ghost btn-sm" disabled={busy} onClick={() => onClose?.()} aria-label="关闭">×</button>
        </header>
        <p className="hint">{preview?.note || '确认后才会发往第三方；可拒绝取消本次发送。'}</p>
        {err && <ErrorBox error={err} />}
        {busy && !preview && <p className="muted">正在脱敏预览…</p>}
        {preview && (
          <pre className="payload-pre" aria-label="脱敏后的发送内容">{preview.redacted}</pre>
        )}
        <footer className="modal-actions">
          <button type="button" className="btn-ghost" disabled={busy || !preview} onClick={() => decide(false)}>
            拒绝发送
          </button>
          <button type="button" className="btn-primary" disabled={busy || !preview} onClick={() => decide(true)}>
            确认发送
          </button>
        </footer>
      </div>
    </div>
  )
}
