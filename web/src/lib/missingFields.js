/** 与 core/missing_fields.build_missing_prompts 对齐的前端纯函数。 */
export function buildMissingPrompts(completeness, focusDay) {
  const data = completeness || {}
  const metrics = data.metrics || []
  const cta = data.cta || '#/reports?tab=ctx'
  const end = data.end || focusDay || ''
  const focus = focusDay || end
  const ranked = []
  for (const m of metrics) {
    const missing = m.missing_days || []
    if (!missing.length) continue
    const todayMiss = focus && missing.includes(focus) ? 1 : 0
    ranked.push({ todayMiss, count: m.missing_count || missing.length, m })
  }
  ranked.sort((a, b) => b.todayMiss - a.todayMiss || b.count - a.count)
  return ranked.slice(0, 5).map(({ todayMiss, m }) => {
    const missing = m.missing_days || []
    const label = m.label || m.field
    const prompt = todayMiss
      ? `今天还缺「${label}」，请上传截图或手填`
      : `近窗缺「${label}」${missing.length} 天（如 ${missing.slice(0, 3).join(', ')}），可补录`
    return {
      field: m.field,
      label,
      missing_days: missing,
      today_missing: !!todayMiss,
      prompt,
      cta,
    }
  })
}
