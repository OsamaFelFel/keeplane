import { api, action } from '@/app/api'

// The server's answers for the Cost screen, in one place: a change to the
// contract is one edit here.

export type Period = 'today' | 'this_month' | 'last_month'
export type Status = 'confirmed_by_answers' | 'confirmed_by_report' | 'partly_confirmed' | 'differs' | 'estimate_only'
export type Day = { first: string; last: string }

export type CostRow = {
  connection: { id: string; name: string }
  provider_model: string
  models: string[]
  estimate_usd: string | null
  estimate_partial: boolean
  no_price: boolean
  confirmed_usd: string | null
  confirmed_requests: number
  requests: number
  difference_usd: string | null
  differs: boolean
  status: Status
  report_received_at: string | null
}

export type CostConnection = {
  id: string
  name: string
  kind: string
  confirmed_by: 'answers' | 'uploaded_reports' | 'none'
  covers: Day | null
  received_at: string | null
}

export type CostAnswer = { period: Day; price_list_date: string | null; rows: CostRow[]; connections: CostConnection[] }

export type ReportAnswer = {
  days: { first: string; last: string; count: number }
  models: string[]
  rows: number
  unmatched_models: string[]
}

// The server takes the text of a report up to 60 KiB; a larger file is refused
// here, with the server's own reason for that case, before anything is sent.
export const MAX_REPORT_BYTES = 60 * 1024
export const TOO_LARGE_REASON = 'The file is too large; upload fewer days'
export const NOT_READ = "The report wasn't read"

export function readCost(period: Period, signal?: AbortSignal): Promise<CostAnswer> {
  return api<CostAnswer>(`/api/cost?${new URLSearchParams({ period })}`, { signal })
}

export function uploadReport(connection: string, text: string, signal?: AbortSignal): Promise<ReportAnswer> {
  return action<ReportAnswer>('/api/cost/reports', 'POST', { connection, text }, signal)
}
