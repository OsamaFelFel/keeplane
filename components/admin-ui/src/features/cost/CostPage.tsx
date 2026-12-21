import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { readCost, type CostAnswer, type CostConnection, type CostRow, type Period, type Status } from './cost'
import { dollars, longDate } from './format'
import { UploadReportDialog } from './UploadReportDialog'

const periods: { value: Period; label: string }[] = [
  { value: 'this_month', label: 'This month' }, { value: 'last_month', label: 'Last month' }, { value: 'today', label: 'Today' },
]

// The status marks of the design: filled, half, outlined circle and a triangle, so the
// state never rests on colour alone.
function StatusMark({ status }: { status: Status }) {
  const common = { width: 14, height: 14, viewBox: '0 0 14 14', 'aria-hidden': true, className: 'mt-1 shrink-0' } as const
  if (status === 'partly_confirmed') return <svg {...common}><circle cx="7" cy="7" r="6" fill="none" stroke="currentColor" strokeWidth="2" /><path d="M7 1 A6 6 0 0 0 7 13 Z" fill="currentColor" /></svg>
  if (status === 'differs') return <svg {...common}><polygon points="7,1 13,13 1,13" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" /></svg>
  if (status === 'estimate_only') return <svg {...common}><circle cx="7" cy="7" r="6" fill="none" stroke="currentColor" strokeWidth="2" /></svg>
  return <svg {...common}><circle cx="7" cy="7" r="6" fill="currentColor" /></svg>
}

function statusText(row: CostRow): string {
  switch (row.status) {
    case 'confirmed_by_answers': return "Confirmed by the provider's answers"
    case 'confirmed_by_report': return `Confirmed by the provider's report of ${row.report_received_at ? longDate(row.report_received_at) : ''}`.trimEnd()
    case 'partly_confirmed': return 'Partly confirmed'
    case 'differs': return 'Differs'
    default: return 'Estimate only'
  }
}

const modelLabel = (row: CostRow) => row.models.length ? row.models.join(', ') : row.provider_model

function EstimateCell({ row }: { row: CostRow }) {
  const estimate = row.no_price ? null : dollars(row.estimate_usd)
  if (estimate === null) return <>no list price</>
  return <>{estimate}
    {row.estimate_partial && <span className="mt-1 block text-[14px] leading-5 text-muted-foreground">{modelLabel(row)}: some of its tokens couldn't be priced, so its cost may be low.</span>}</>
}

function confirmedText(row: CostRow): ReactNode {
  const amount = row.status === 'estimate_only' ? null : dollars(row.confirmed_usd)
  if (amount === null) return 'Not confirmed'
  return row.confirmed_requests < row.requests ? `${amount} (${row.confirmed_requests} of ${row.requests} requests)` : amount
}

function differenceText(row: CostRow): ReactNode {
  if (row.status === 'partly_confirmed') return 'Not known yet'
  if (row.status === 'estimate_only') return 'Not known'
  if (row.status !== 'differs') return 'None'
  if (typeof row.difference_usd !== 'string') return 'Not known'
  const negative = row.difference_usd.startsWith('-')
  const amount = dollars(negative ? row.difference_usd.slice(1) : row.difference_usd)
  return amount === null ? 'Not known' : `${amount} ${negative ? 'less' : 'more'}`
}

function confirmedBy(connection: CostConnection): { by: string; latest: string } {
  if (connection.confirmed_by === 'answers') return { by: 'Each answer states its charge', latest: 'Nothing to do' }
  if (connection.confirmed_by === 'uploaded_reports' && connection.covers)
    return { by: 'Uploaded reports', latest: `Covers ${longDate(connection.covers.first)} to ${longDate(connection.covers.last)}` }
  return { by: 'Nothing yet, so its cost stays an estimate', latest: 'No report' }
}

export function CostPage() {
  const [period, setPeriod] = useState<Period>('this_month')
  const [answer, setAnswer] = useState<CostAnswer | null>(null)
  const [error, setError] = useState('')
  const [uploading, setUploading] = useState<CostConnection | null>(null)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    readCost(period, controller.signal).then(value => { setAnswer(value); setError('') })
      .catch(cause => { if (!controller.signal.aborted) { setAnswer(null); setError((cause as Error).message) } })
    return () => controller.abort()
  }, [period, reload])

  const uploaded = useCallback(() => { setUploading(null); setAnswer(null); setError(''); setReload(value => value + 1) }, [])
  const cells = 'align-top'
  const bodyRow = (colSpan: number, text: string) => <TableRow><TableCell colSpan={colSpan}>{text}</TableCell></TableRow>

  return <>
    <div className="keeplane-page-heading"><div><h1>Cost</h1>
      <p>Every figure is an estimate until the provider confirms it. Confirmed is filled only where the provider said what it charged.</p></div></div>
    {error && <p className="mt-6 text-[15px]" role="alert">Cost could not load. {error}</p>}
    <section className="mt-6">
      <h2 className="text-[18px] font-semibold">Cost by connection and model</h2>
      <div className="mt-4 max-w-[240px]"><Label htmlFor="period" className="keeplane-field-label">Show</Label>
        <select id="period" value={period} onChange={event => { setAnswer(null); setError(''); setPeriod(event.target.value as Period) }}
          className="h-11 w-full rounded-[6px] border border-input bg-card px-3 text-[15px] focus-visible:outline-2 focus-visible:outline-ring">
          {periods.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
        </select></div>
      <div className="keeplane-table-frame mt-4" role="region" aria-label="Cost by connection and model" tabIndex={0}>
        <Table><TableHeader><TableRow>
          {['Connection', 'Model', 'Estimate', 'Confirmed', 'Difference', 'Status'].map(name => <TableHead key={name}>{name}</TableHead>)}
        </TableRow></TableHeader><TableBody>
          {answer === null ? bodyRow(6, error ? 'Cost unavailable' : 'Loading…')
            : answer.rows.length === 0 ? bodyRow(6, 'No records found.')
              : answer.rows.map((row, index) => <TableRow key={`${row.connection.id}-${row.provider_model}-${index}`}>
                <TableCell className="wrap-anywhere">{row.connection.name}</TableCell>
                <TableCell className="wrap-anywhere">{modelLabel(row)}</TableCell>
                <TableCell><EstimateCell row={row} /></TableCell>
                <TableCell>{confirmedText(row)}</TableCell>
                <TableCell>{differenceText(row)}</TableCell>
                <TableCell><span className="flex items-start gap-2"><StatusMark status={row.status} /><span>{statusText(row)}</span></span></TableCell>
              </TableRow>)}
        </TableBody></Table>
      </div>
      <p className="mt-4 text-[14px] leading-5 text-muted-foreground">
        {answer?.price_list_date ? `Estimates use the price list of ${longDate(answer.price_list_date)}. ` : ''}A row differs when its two figures are more than one cent and more than 5% apart. Totals only: nobody's own usage is shown here.</p>
    </section>
    <section className="mt-8">
      <h2 className="text-[18px] font-semibold">How each connection is confirmed</h2>
      <p className="mt-3 text-[15px] leading-6 text-muted-foreground">A provider that states no charge in its answers is confirmed from its own cost report. Upload the report.</p>
      <div className="keeplane-table-frame mt-4" role="region" aria-label="How each connection is confirmed" tabIndex={0}>
        <Table><TableHeader><TableRow>
          <TableHead>Connection</TableHead><TableHead>Confirmed by</TableHead><TableHead>Latest</TableHead><TableHead><span className="sr-only">Actions</span></TableHead>
        </TableRow></TableHeader><TableBody>
          {answer === null ? bodyRow(4, error ? 'Connections unavailable' : 'Loading…')
            : answer.connections.length === 0 ? bodyRow(4, 'No connections yet')
              : answer.connections.map(connection => {
                const { by, latest } = confirmedBy(connection)
                return <TableRow key={connection.id}>
                  <TableCell className={`wrap-anywhere ${cells}`}>{connection.name}</TableCell>
                  <TableCell>{by}</TableCell><TableCell>{latest}</TableCell>
                  <TableCell>{connection.confirmed_by !== 'answers' &&
                    <Button variant="link" className="h-6 min-h-6 px-0 text-[15px]" aria-label={`Upload report for ${connection.name}`}
                      onClick={() => setUploading(connection)}>Upload report</Button>}</TableCell>
                </TableRow>
              })}
        </TableBody></Table>
      </div>
    </section>
    <UploadReportDialog key={uploading?.id ?? 'none'} connection={uploading} onClose={() => setUploading(null)} onUploaded={uploaded} />
  </>
}
