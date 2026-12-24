import { useCallback, useEffect, useState } from 'react'
import { api } from '@/app/api'
import { Button } from '@/components/ui/button'

import { copyText, datesText, encryptionText, linkProblemText, type LinkReport } from './link'

const date = (value: string) => new Date(value).toLocaleDateString()

// Read when the page opens and on request only; nothing polls.
export function LinkSection({ customerRun }: { customerRun: boolean }) {
  const [report, setReport] = useState<LinkReport | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const read = useCallback(async () => {
    setBusy(true)
    try {
      setReport(await api<LinkReport>('/api/gateway-link'))
      setError('')
    } catch (cause) {
      setReport(null)
      setError((cause as Error).message)
    }
    setBusy(false)
  }, [])
  // oxlint-disable-next-line react/set-state-in-effect -- Reading updates state after a remote API request.
  useEffect(() => { if (!customerRun) void read() }, [customerRun, read])

  return <section className="mt-6 rounded-[8px] border border-border bg-card p-5 md:p-6" aria-labelledby="link-heading">
    <h2 id="link-heading" className="text-[18px] font-semibold">Gateway connection</h2>
    <div className="mt-4 flex flex-wrap items-center justify-between gap-4">
      <p className="text-[15px] text-muted-foreground">How the gateway's checks reach Keeplane.</p>
      {!customerRun && <Button variant="outline" disabled={busy} onClick={() => void read()}>{busy ? 'Checking…' : 'Check connection'}</Button>}
    </div>
    {error && <p className="mt-3 text-[15px]" role="alert">{error}</p>}
    {customerRun && <p className="mt-3 text-[15px]">Does not apply: you run the gateway yourself.</p>}
    {report?.applies && <div className="mt-3 space-y-1 text-[15px]" data-state={report.state}>
      <p>{encryptionText(report)}</p>
      {report.copies?.map(copy => <p key={copy.name}>{copyText(copy)}</p>)}
      <p>{report.plain_port === 'closed' ? 'Port 3000 is closed to the gateway.' : 'Port 3000 is still open to the gateway.'}</p>
      {report.app_certificate && <p>{datesText("The app's certificate", report.app_certificate, date)}</p>}
      {report.authority && <p>{datesText('The certificate authority', report.authority, date)}</p>}
      {report.problems?.map(problem => <p key={problem} role="alert">{linkProblemText(problem)}</p>)}
      {report.state === 'warning' && <p role="alert">A certificate expires within 30 days.</p>}
      {report.state !== 'ok' && <p className="text-muted-foreground">The certificate operations guide in the documentation says what to do.</p>}
    </div>}
  </section>
}
