// W11 / FR-I2 + P3.6：读图日流程
// 上传区 + IntakePreviewTable + 冲突/校验徽标；确认仍走 write/vision 双轨（legacy token）。
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import { useAsync } from '../lib/useAsync'
import { AuthImage } from './Common'
import { IntakePreviewTable } from './IntakePreviewTable'
import { PayloadPreviewModal } from './PayloadPreviewModal'
import { GateLine, WriteFlow, gateReason } from './WriteFlow'

const MAX_IMAGES = 6
const MAX_MB = 8
const ACCEPT = 'image/png,image/jpeg,image/webp'
const KINDS = [
  { id: 'auto', label: '自动识别' },
  { id: 'diet', label: '饮食（薄荷）' },
  { id: 'sleep', label: '睡眠' },
  { id: 'mi-sleep', label: '小米睡眠日' },
  { id: 'screen', label: '屏幕时间' },
  { id: 'screen-day', label: '屏幕日汇总' },
  { id: 'screen-apps', label: '应用列表' },
]

function readAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(r.result)
    r.onerror = () => reject(r.error)
    r.readAsDataURL(file)
  })
}

function VisionUploadZone({
  kind, setKind, uploads, setUploads, picked, togglePick,
  inbox, fileErr, disabled, addFiles, total,
}) {
  const [dragging, setDragging] = useState(false)
  async function onFiles(e) {
    await addFiles(e.target.files)
    e.target.value = ''
  }
  return (
    <fieldset
      className="vision-pick"
      disabled={disabled}
      onDragOver={(e) => { if (!disabled) { e.preventDefault(); setDragging(true) } }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault()
        setDragging(false)
        if (!disabled) addFiles(e.dataTransfer?.files)
      }}
      style={dragging ? { outline: '2px dashed var(--accent-strong)', outlineOffset: 2 } : undefined}
    >
      <legend className="visually-hidden">选择截图</legend>
      <div className="vision-row">
        <label>
          类型{' '}
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            {KINDS.map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}
          </select>
        </label>
        <label className="btn-ghost btn-sm file-btn">
          ＋ 上传截图
          <input type="file" accept={ACCEPT} multiple onChange={onFiles} className="visually-hidden" />
        </label>
        <span className="muted">已选 {total}/{MAX_IMAGES} 张 · 支持拖拽或 Ctrl+V 粘贴（≤ {MAX_MB} MB）</span>
      </div>
      {fileErr && <p className="hint hint-warn" role="alert">{fileErr}</p>}
      {uploads.length > 0 && (
        <ul className="chips" aria-label="已上传">
          {uploads.map((u, i) => (
            <li key={i}>
              <img className="thumb" src={u.data} alt="" />
              {u.name}
              <button type="button" className="chip-x" aria-label={`移除 ${u.name}`}
                onClick={() => setUploads((s) => s.filter((_, j) => j !== i))}>×</button>
            </li>
          ))}
        </ul>
      )}
      {inbox.data?.items?.length > 0 && (
        <div className="inbox-pick">
          <span className="muted">收件箱（local/每日复盘/收件箱/）：</span>
          {inbox.data.items.map((it) => (
            <label key={it.name} className="check">
              <input type="checkbox" checked={picked.includes(it.name)} onChange={() => togglePick(it.name)} />
              <AuthImage className="thumb" path={api.inboxImagePath(it.name)} />
              {it.name} <span className="muted">· {Math.round(it.size / 1024)} KB · {it.mtime.slice(5)}</span>
            </label>
          ))}
        </div>
      )}
    </fieldset>
  )
}

function VisionPreview(p) {
  return (
    <>
      <p className="muted">
        {p.date} · kind={p.kind} · 成功 {p.ok_images?.length ?? 0} 张
        {p.merge_strategy === 'later_wins' && ' · 多图合并：后图覆盖前图'}
      </p>
      {p.failed_images?.length > 0 && (
        <p className="hint hint-warn" role="alert">
          {p.failed_images.length} 张读图失败（已跳过）：{p.failed_images.map((x) => x.image).join('、')}
        </p>
      )}
      <IntakePreviewTable preview={p} />
      {p.diff_lines?.length > 0 ? (
        <details open>
          <summary>md 数据块将变化 {p.diff_lines.length} 行</summary>
          <pre className="diff">{p.diff_lines.join('\n')}</pre>
        </details>
      ) : <p className="muted">数据块无变化，无需写入。</p>}
      <p className="hint">确认后只写复盘 md 的 data 块并打「待人审」标记，不写库；入库在下方单独确认。</p>
    </>
  )
}

export function VisionDay({ date, health, toast, ai, onWritten }) {
  const [kind, setKind] = useState('auto')
  const [uploads, setUploads] = useState([])
  const [picked, setPicked] = useState([])
  const [fileErr, setFileErr] = useState(null)
  const [usedInbox, setUsedInbox] = useState([])
  const [payloadOpen, setPayloadOpen] = useState(false)
  const [payloadText, setPayloadText] = useState('')
  const payloadWaiterRef = useRef(null)
  const inbox = useAsync((signal) => (health?.readonly === false ? api.inbox({ signal }) : Promise.resolve(null)),
    [health?.readonly])
  const gate = ai && !ai.allowed ? ai.reason : undefined
  const total = uploads.length + picked.length
  const noImage = total === 0 ? '先选择至少一张截图（上传或收件箱）' : undefined

  const beforeVisionPreview = useCallback(() => new Promise((resolve) => {
    const names = [
      ...uploads.map((u) => u.name || 'upload'),
      ...picked,
    ]
    const text = [
      `purpose: vision-llm`,
      `date: ${date}`,
      `kind: ${kind}`,
      `image_count: ${names.length}`,
      `images: ${names.join(', ')}`,
      'note: 图片本体不在此预览中展示；确认后才会调用第三方读图 API。',
    ].join('\n')
    setPayloadText(text)
    setPayloadOpen(true)
    payloadWaiterRef.current = resolve
  }), [date, kind, uploads, picked])

  const settlePayload = useCallback((ok) => {
    const resolve = payloadWaiterRef.current
    payloadWaiterRef.current = null
    setPayloadOpen(false)
    resolve?.(ok)
  }, [])

  const addFiles = useCallback(async (rawFiles) => {
    const files = Array.from(rawFiles || []).filter(Boolean)
    if (!files.length) return
    setFileErr('')
    const bad = files.find((f) => !['image/png', 'image/jpeg', 'image/webp'].includes(f.type) || f.size > MAX_MB * 1024 * 1024)
    if (bad) {
      setFileErr(`「${bad.name || '剪贴板图片'}」不是 PNG / JPEG / WebP，或超过 ${MAX_MB} MB`)
      return
    }
    if (files.length + total > MAX_IMAGES) {
      setFileErr(`一次最多 ${MAX_IMAGES} 张`)
      return
    }
    const read = await Promise.all(files.map(async (f, i) => ({
      name: f.name || `paste-${Date.now()}-${i}.png`,
      data: await readAsDataUrl(f),
    })))
    setUploads((u) => [...u, ...read])
  }, [total])

  const togglePick = (n) => setPicked((s) => (s.includes(n) ? s.filter((x) => x !== n) : [...s, n]))
  const disabled = !!gate || health?.readonly !== false

  useEffect(() => {
    if (disabled) return undefined
    const onPaste = (e) => {
      const items = Array.from(e.clipboardData?.items || [])
      const imgs = items
        .filter((it) => it.kind === 'file' && it.type.startsWith('image/'))
        .map((it) => it.getAsFile())
        .filter(Boolean)
      if (imgs.length) {
        addFiles(imgs)
        toast?.(`已粘贴 ${imgs.length} 张截图`)
      }
    }
    window.addEventListener('paste', onPaste)
    return () => window.removeEventListener('paste', onPaste)
  }, [disabled, addFiles, toast])

  const hardGate = gateReason(health, gate)
  if (health && hardGate) return <GateLine title="读图日流程" reason={hardGate} />

  return (
    <>
      <VisionUploadZone
        kind={kind} setKind={setKind}
        uploads={uploads} setUploads={setUploads}
        picked={picked} togglePick={togglePick}
        inbox={inbox} fileErr={fileErr}
        disabled={disabled} addFiles={addFiles} total={total}
      />

      <WriteFlow action="vision" body={{ date, kind, uploads, inbox: picked }}
        health={health} toast={toast}
        title="① 读图 → ② 写入 md 数据块"
        desc="上传的截图只在预览期间存于临时目录、用完即删；确认写入的正是预览出的字段。reject 校验不可确认。发送前先过脱敏 payload 预览。"
        blockedReason={gate || noImage}
        confirmLabel="确认写入 md"
        canConfirm={(p) => p.changed && p.can_confirm !== false}
        beforePreview={beforeVisionPreview}
        onDone={() => {
          setUsedInbox(picked)
          setUploads([])
          setPicked([])
          onWritten?.()
        }}
        renderPreview={VisionPreview} />

      <PayloadPreviewModal
        open={payloadOpen}
        text={payloadText}
        purpose="vision"
        meta={{ date, kind, image_count: total }}
        onApproved={() => settlePayload(true)}
        onRejected={() => {
          toast?.('已拒绝发送读图请求', 'err')
          settlePayload(false)
        }}
        onClose={() => settlePayload(false)}
      />

      {usedInbox.length > 0 && (
        <WriteFlow action="inbox-archive" body={{ date, files: usedInbox }} health={health} toast={toast}
          title="可选：归档收件箱图片"
          desc={`把本次用到的 ${usedInbox.length} 张收件箱图片移到 收件箱/已处理/${date}/（移动，不删除，可还原）。`}
          confirmLabel="确认归档"
          canConfirm={(p) => p.planned.length > 0}
          onDone={() => { setUsedInbox([]); inbox.reload() }}
          renderPreview={(p) => (
            <>
              <p className="muted">目标：{p.dest}</p>
              <ul>
                {p.planned.map((x) => <li key={x.src}>{x.src} → {x.dest}</li>)}
                {p.skipped.map((x) => <li key={x.file} className="muted">{x.file}：跳过（{x.reason}）</li>)}
              </ul>
            </>
          )} />
      )}
    </>
  )
}
