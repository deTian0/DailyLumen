// 来源徽标：截图 / 导出文件 / 手填（含文字，不只靠颜色）

const SOURCES = {
  screenshot: { label: '截图', title: '来自截图抽取', className: 'src-badge src-badge--shot' },
  export_file: { label: '导出', title: '来自设备导出文件', className: 'src-badge src-badge--export' },
  manual: { label: '手填', title: '手填或已有 md 值', className: 'src-badge src-badge--manual' },
}

export function sourceMeta(kind) {
  return SOURCES[kind] || {
    label: kind || '未知',
    title: `来源：${kind || '未知'}`,
    className: 'src-badge',
  }
}

export function SourceBadge({ kind, className = '' }) {
  const m = sourceMeta(kind)
  return (
    <span className={`${m.className} ${className}`.trim()} title={m.title}>
      {m.label}
    </span>
  )
}
