import { useRef, useState } from 'react'
import { UpdateIcon } from '@radix-ui/react-icons'
import { ApiError, definiteRefusal } from '@/app/api'
import { FailureAlert } from '@/components/FailureAlert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { kindNames, type ConnectionKind } from '@/features/models/connections'
import { MAX_REPORT_BYTES, NOT_READ, TOO_LARGE_REASON, uploadReport, type CostConnection } from './cost'

const sentence = (text: string) => /[.!?]$/.test(text) ? text : `${text}.`

function readText(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(file)
  })
}

type Failure = { kind: 'refused'; reason: string } | { kind: 'unclear'; reason: string }

export function UploadReportDialog({ connection, onClose, onUploaded }: {
  connection: CostConnection | null; onClose: () => void; onUploaded: () => void
}) {
  const [file, setFile] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<Failure | null>(null)
  const input = useRef<HTMLInputElement>(null)

  async function send() {
    if (!connection || !file || busy) return
    if (file.size > MAX_REPORT_BYTES) { setFailure({ kind: 'refused', reason: TOO_LARGE_REASON }); return }
    setBusy(true); setFailure(null)
    try {
      const text = await readText(file)
      await uploadReport(connection.id, text)
      onUploaded()
    } catch (cause) {
      if (definiteRefusal(cause)) {
        const reason = typeof cause.body.reason === 'string' && cause.body.reason ? cause.body.reason : cause.message
        setFailure({ kind: 'refused', reason })
      } else setFailure({ kind: 'unclear', reason: cause instanceof ApiError ? cause.message : "Keeplane couldn't read the file." })
    } finally { setBusy(false) }
  }

  const provider = connection ? kindNames[connection.kind as ConnectionKind] ?? connection.kind : ''
  return <Dialog open={!!connection} onOpenChange={open => { if (!open && !busy) onClose() }}>
    <DialogContent showCloseButton={false} onEscapeKeyDown={event => { if (busy) event.preventDefault() }}>
      <DialogHeader><DialogTitle className="text-[22px] font-semibold">Upload report</DialogTitle></DialogHeader>
      <p className="text-[15px] leading-6 wrap-anywhere">For {connection?.name}. The newest figures replace older ones for the same days.</p>
      <div><Label htmlFor="report-file" className="keeplane-field-label">Report file</Label>
        <Input id="report-file" ref={input} type="file" autoComplete="off" aria-describedby="report-file-hint" disabled={busy}
          className="h-auto min-h-11 py-2" onChange={event => { setFile(event.target.files?.[0] ?? null); setFailure(null) }} />
        <p id="report-file-hint" className="mt-1.5 text-[14px] leading-5 text-muted-foreground">The cost report as you downloaded it from {provider}, or Keeplane's CSV: day, model, cost in US dollars.</p></div>
      {failure?.kind === 'refused' && <FailureAlert title={NOT_READ}>{sentence(failure.reason)} Nothing was saved. Check the details and try again.</FailureAlert>}
      {failure?.kind === 'unclear' && <FailureAlert title="It isn't clear whether the report was saved">{sentence(failure.reason)}</FailureAlert>}
      <span className="sr-only" role="status">{busy ? 'Saving' : ''}</span>
      <div className="flex justify-end gap-3">
        <Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
        <Button onClick={() => void send()} disabled={busy || !file} aria-busy={busy}>{busy && <UpdateIcon className="animate-spin" />}Upload report</Button>
      </div>
    </DialogContent>
  </Dialog>
}
