import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '@/app/api'
import { Button } from '@/components/ui/button'

import { copyText, datesText, encryptionText, linkProblemText, type LinkReport } from './link'

const date = (value: string) => new Date(value).toLocaleDateString()
const portText = {
  open: 'Port 3000 is still open to the gateway.',
  closed: 'Port 3000 is closed to the gateway.',
  unknown: 'Not known: port 3000 did not answer the check.',
}

// Read when the page opens and on request only; nothing polls.
export function LinkSection({ customerRun }: { customerRun: boolean }) {
  const [report, setReport] = useState<LinkReport | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  // The page load may get an answer up to 30 seconds old; the button asks anew.
  const read = useCallback(async (fresh = false) => {
    setBusy(true)
    try {
      setReport(await api<LinkReport>(`/api/gateway-link${fresh ? '?fresh=1' : ''}`))
      setError('')
    } catch (cause) {
      setReport(null)
      setError((cause as Error).message)
    }
    setBusy(false)
  }, [])
  // oxlint-disable-next-line react/set-state-in-effect -- Reading updates state after a remote API request.
  useEffect(() => { if (!customerRun) void read() }, [customerRun, read])

  // Another reader's first read is still running: ask again, a few times.
  const retries = useRef(0)
  useEffect(() => {
    if (report?.state !== 'reading' || retries.current >= 10) return
    const timer = setTimeout(() => { retries.current += 1; void read() }, 2000)
    return () => clearTimeout(timer)
  }, [report, read])

  return <section className="mt-6 rounded-[8px] border border-border bg-card p-5 md:p-6" aria-labelledby="link-heading">
    <h2 id="link-heading" className="text-[18px] font-semibold">Gateway connection</h2>
    <div className="mt-4 flex flex-wrap items-center justify-between gap-4">
      <p className="text-[15px] text-muted-foreground">How the gateway's checks reach Keeplane.</p>
      {!customerRun && <Button variant="outline" disabled={busy} onClick={() => void read(true)}>{busy ? 'Checking…' : 'Check connection'}</Button>}
    </div>
    {error && <p className="mt-3 text-[15px]" role="alert">{error}</p>}
    {customerRun && <p className="mt-3 text-[15px]">Does not apply: you run the gateway yourself.</p>}
    {report?.state === 'reading' && <p className="mt-3 text-[15px]">Keeplane is reading the connection. Check again in a few seconds.</p>}
    {report?.applies && report.state !== 'reading' && <div className="mt-3 space-y-1 text-[15px]" data-state={report.state}>
      <p>{encryptionText(report)}</p>
      {report.copies?.map(copy => <p key={copy.name}>{copyText(copy)}</p>)}
      {report.plain_port && <p>{portText[report.plain_port]}</p>}
      {report.records_off && <p>{report.records_off}</p>}
      {report.app_certificate && <p>{datesText("The app's certificate", report.app_certificate, date)}</p>}
      {report.authority && <p>{datesText('The certificate authority', report.authority, date)}</p>}
      {report.problems?.map(problem => <p key={problem} role="alert">{linkProblemText(problem)}</p>)}
      {report.state === 'warning' && <p role="alert">A certificate expires within 30 days.</p>}
      {report.state !== 'ok' && <p className="text-muted-foreground">{report.off_reason === 'not_set_up'
        ? 'The Docker preview turns it on when you run up.py. On Kubernetes, set the chart values gatewayLink.certificateSecret and gatewayLink.ca, then gatewayLink.gatewayCalls; see the certificate operations guide.'
        : 'The certificate operations guide in the documentation says what to do.'}</p>}
      {report.read_at && <p className="text-muted-foreground">Read at {new Date(report.read_at).toLocaleTimeString()}.</p>}
    </div>}
  </section>
}
