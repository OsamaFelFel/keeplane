import { useCallback, useEffect, useState } from 'react'
import { api } from '@/app/api'
import { Button } from '@/components/ui/button'

import { advice, changeText, problemText, stateNames, type CopiesReport } from './copies'

const time = (since: string) => new Date(since).toLocaleString()

// Read when the page opens and on request only; nothing polls.
export function CopiesSection() {
  const [report, setReport] = useState<CopiesReport | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(true)

  const read = useCallback(async () => {
    setBusy(true)
    try {
      setReport(await api<CopiesReport>('/api/gateway-copies'))
      setError('')
    } catch (cause) {
      setReport(null)
      setError((cause as Error).message)
    }
    setBusy(false)
  }, [])
  // oxlint-disable-next-line react/set-state-in-effect -- Reading updates state after a remote API request.
  useEffect(() => { void read() }, [read])

  return <section className="mt-6 rounded-[8px] border border-border bg-card p-5 md:p-6" aria-labelledby="copies-heading">
    <h2 id="copies-heading" className="text-[18px] font-semibold">Gateway copies</h2>
    <div className="mt-4 flex flex-wrap items-center justify-between gap-4">
      <p className="text-[15px] text-muted-foreground">What each gateway copy shows now. Ask uses a model only when every copy shows it.</p>
      <Button variant="outline" disabled={busy} onClick={() => void read()}>{busy ? 'Checking…' : 'Check again'}</Button>
    </div>
    {error && <p className="mt-3 text-[15px]" role="alert">{error}</p>}
    {report?.copies && (report.copies.length === 0
      ? <p className="mt-3 text-[15px]" role="alert">No gateway copy can be read, so no model is shown as ready. Check the gateway's list of copies.</p>
      : <ul className="mt-4 space-y-3">{report.copies.map(copy => <li key={copy.name} className="text-[15px]" data-state={copy.state}>
        <p><span className="font-medium">{copy.name}</span>: {stateNames[copy.state]}</p>
        {copy.problems.map(problem => <p key={`${problem.kind}-${problem.model ?? ''}`}>{problemText(problem)}</p>)}
        {copy.changes.map(change => <p key={change.model ?? ''}>{changeText(change, time)}</p>)}
        {advice(copy.state) && <p className="text-muted-foreground">{advice(copy.state)}</p>}
      </li>)}</ul>)}
    {!!report?.shown?.length && <p className="mt-4 text-[15px]">Every copy has shown: {report.shown.map(change => `${change.model} (${change.kind}, ${time(change.since)})`).join('; ')}.</p>}
    {!!report?.never_enrolled?.length && <p className="mt-4 text-[15px]">Never enrolled, so no copy will show them: {report.never_enrolled.join(', ')}. The gateway guard cannot protect their format or name.</p>}
    {!!report?.leftover_checks?.length && <p className="mt-4 text-[15px]">Temporary key check models in the gateway: {report.leftover_checks.join(', ')}. One may belong to a key replacement still running; a later replacement removes any that is over 15 minutes old.</p>}
    <p className="mt-4 text-[14px] leading-5 text-muted-foreground">The gateway copies guide and the recovery guide in the documentation say what each state means and what to do.</p>
  </section>
}
