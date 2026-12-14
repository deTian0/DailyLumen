// 截图/结构化 intake 预览与确认封装（含缓存失效）。
import { api } from './api'
import { invalidateAsyncCache } from './useAsync'

export function intakePreview(body, o = {}) {
  return api.intakePreview(body, o)
}

export async function intakeConfirm(body, o = {}) {
  const out = await api.intakeConfirm(body, o)
  invalidateAsyncCache()
  return out
}
