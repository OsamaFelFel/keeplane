import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { api, action, ApiError } from '@/app/api'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

type Destination = { id: number; host: string; wildcard: boolean; path_prefix: string; internal: boolean; label: string; created_by: string; created_at: string }
type LogRow = { id: number; at: string; user_id: string; username: string; project_id: string; url: string; allowed: boolean; reason: string; status: number | null; bytes: number | null }
type LogPage = { count: number; page: number; page_size: number; results: LogRow[] }
type Filters = { since: string; project: string; user: string }

const PAGE_SIZE = 25
const none: Filters = { since: '', project: '', user: '' }

export function WebAccessPage() {
  const [destinations, setDestinations] = useState<Destination[] | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [host, setHost] = useState('')
  const [prefix, setPrefix] = useState('')
  const [internal, setInternal] = useState(false)
  const [adding, setAdding] = useState(false)
  const [addError, setAddError] = useState('')
  const [removing, setRemoving] = useState<Destination | null>(null)
  const [removeError, setRemoveError] = useState('')
  const [draft, setDraft] = useState<Filters>(none)
  const [filters, setFilters] = useState<Filters>(none)
  const [page, setPage] = useState(1)
  const [log, setLog] = useState<LogPage | null>(null)
  const [logError, setLogError] = useState('')

  const wildcard = host.trim().startsWith('*.')

  const refresh = useCallback(async () => {
    try { setDestinations((await api<{ destinations: Destination[] }>('/api/web/destinations')).destinations); setError('') }
    catch (cause) { setError((cause as Error).message) }
  }, [])
  // oxlint-disable-next-line react/set-state-in-effect -- Refresh updates state after remote API requests.
  useEffect(() => { void refresh() }, [refresh])

  useEffect(() => {
    let cancelled = false
    const params = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) })
    for (const [name, value] of Object.entries(filters)) if (value.trim()) params.set(name, value.trim())
    // oxlint-disable-next-line react/set-state-in-effect -- The log reloads when its filters or page change.
    setLog(null); setLogError('')
    api<LogPage>(`/api/web/requests?${params}`).then(value => { if (!cancelled) setLog(value) })
      .catch(cause => { if (!cancelled) setLogError((cause as Error).message) })
    return () => { cancelled = true }
  }, [filters, page])

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setAdding(true); setAddError('')
    try {
      await action('/api/web/destinations', 'POST', {
        host: host.trim(), ...(prefix.trim() ? { path_prefix: prefix.trim() } : {}), internal: internal && !wildcard,
      })
      setNotice(`Approved ${host.trim()}${prefix.trim()}.`)
      setHost(''); setPrefix(''); setInternal(false)
      await refresh()
    } catch (cause) { setAddError(cause instanceof ApiError ? cause.message : 'Keeplane did not answer.') }
    finally { setAdding(false) }
  }

  async function remove() {
    if (!removing) return
    setAdding(true); setRemoveError('')
    try {
      await api(`/api/web/destinations/${removing.id}`, { method: 'DELETE', headers: { 'X-Keeplane-Action': '1' } })
      setNotice(`Removed ${removing.label}.`); setRemoving(null)
      await refresh()
    } catch (cause) { setRemoveError((cause as Error).message) }
    finally { setAdding(false) }
  }

  function filter(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setPage(1); setFilters({ ...draft })
  }

  const pages = log ? Math.max(1, Math.ceil(log.count / log.page_size)) : 1

  return <>
    <div className="keeplane-page-heading"><div><h1>Web access</h1><p>Coding turns can open pages only on the destinations you approve here. Every request is logged.</p></div></div>
    {notice && <p className="mt-5 text-[15px]" role="status">{notice}</p>}
    {error && <p className="mt-5 text-[15px]" role="alert">The approved list could not load. {error}</p>}

    <section className="mt-6 rounded-[8px] border border-border bg-card p-5 md:p-6" aria-labelledby="destinations-heading">
      <h2 id="destinations-heading" className="text-[18px] font-semibold">Approved destinations</h2>
      <p className="mt-4 text-[15px] text-muted-foreground">An empty list means web access is off. A project also needs its data class to allow web access.</p>
      <div className="keeplane-table-frame mt-4" role="region" aria-label="Approved destinations table" tabIndex={0}>
        <Table><TableHeader><TableRow><TableHead>Destination</TableHead><TableHead>Internal</TableHead><TableHead>Added by</TableHead><TableHead><span className="sr-only">Actions</span></TableHead></TableRow></TableHeader>
          <TableBody>{destinations === null ? <TableRow><TableCell colSpan={4}>Loading destinations…</TableCell></TableRow> :
            destinations.length === 0 ? <TableRow><TableCell colSpan={4}>No destinations approved. Web access is off.</TableCell></TableRow> :
            destinations.map(item => <TableRow key={item.id}>
              <TableCell className="break-all font-medium">{item.label}</TableCell>
              <TableCell>{item.internal ? 'Internal' : 'No'}</TableCell>
              <TableCell>{item.created_by}</TableCell>
              <TableCell><Button variant="link" className="h-6 min-h-6 px-0 text-[15px]" aria-label={`Remove ${item.label}`} onClick={() => { setRemoving(item); setRemoveError('') }}>Remove</Button></TableCell>
            </TableRow>)}
          </TableBody></Table>
      </div>
      <form className="mt-5 grid max-w-[560px] gap-4" onSubmit={event => void add(event)} aria-label="Approve a destination">
        <div><Label htmlFor="destination-host" className="keeplane-field-label">Host</Label>
          <Input id="destination-host" required value={host} disabled={adding} placeholder="docs.python.org or *.python.org" onChange={event => setHost(event.target.value)} />
          <p className="mt-1 text-[14px] leading-5 text-muted-foreground">An exact host, or *.host for every subdomain of it. Only https pages on port 443 are ever opened.</p></div>
        <div><Label htmlFor="destination-prefix" className="keeplane-field-label">Path prefix (optional)</Label>
          <Input id="destination-prefix" value={prefix} disabled={adding} placeholder="/3/" onChange={event => setPrefix(event.target.value)} />
          <p className="mt-1 text-[14px] leading-5 text-muted-foreground">Starts with /. Matches whole path segments.</p></div>
        <div><label className="flex min-h-9 items-center gap-2 text-[15px]">
          <input type="checkbox" checked={internal && !wildcard} disabled={adding || wildcard} aria-describedby="destination-internal-help" onChange={event => setInternal(event.target.checked)} />Internal host</label>
          <p id="destination-internal-help" className="pl-6 text-[14px] leading-5 text-muted-foreground">{wildcard ? 'Only an exact host can be marked internal, not a *. entry.' : 'Allows this one host to resolve to a private address on your network.'}</p></div>
        {addError && <p role="alert" className="text-[15px]">{addError}</p>}
        <div><Button type="submit" disabled={adding || !host.trim()}>{adding ? 'Saving…' : 'Approve destination'}</Button></div>
      </form>
    </section>

    <section className="mt-6 rounded-[8px] border border-border bg-card p-5 md:p-6" aria-labelledby="web-log-heading">
      <h2 id="web-log-heading" className="text-[18px] font-semibold">Request log</h2>
      <form className="mt-4 flex flex-wrap items-end gap-4" onSubmit={filter} aria-label="Filter the log">
        <div><Label htmlFor="log-since" className="keeplane-field-label">Since</Label><Input id="log-since" type="date" value={draft.since} onChange={event => setDraft({ ...draft, since: event.target.value })} /></div>
        <div><Label htmlFor="log-project" className="keeplane-field-label">Project</Label><Input id="log-project" value={draft.project} onChange={event => setDraft({ ...draft, project: event.target.value })} /></div>
        <div><Label htmlFor="log-user" className="keeplane-field-label">User</Label><Input id="log-user" value={draft.user} onChange={event => setDraft({ ...draft, user: event.target.value })} /></div>
        <Button type="submit" variant="outline">Filter</Button>
        <Button type="button" variant="outline" onClick={() => { setDraft(none); setFilters(none); setPage(1) }}>Clear</Button>
      </form>
      {logError && <p className="mt-4 text-[15px]" role="alert">The log could not load. {logError}</p>}
      <div className="keeplane-table-frame mt-4" role="region" aria-label="Request log table" tabIndex={0}>
        <Table><TableHeader><TableRow><TableHead>Time</TableHead><TableHead>User</TableHead><TableHead>Project</TableHead><TableHead>Address</TableHead><TableHead>Allowed</TableHead><TableHead>Reason</TableHead><TableHead>Status</TableHead><TableHead>Bytes</TableHead></TableRow></TableHeader>
          <TableBody>{log === null && !logError ? <TableRow><TableCell colSpan={8}>Loading the log…</TableCell></TableRow> :
            log && log.results.length === 0 ? <TableRow><TableCell colSpan={8}>No requests match.</TableCell></TableRow> :
            log?.results.map(row => <TableRow key={row.id}>
              <TableCell>{new Date(row.at).toLocaleString()}</TableCell>
              <TableCell>{row.username || row.user_id}</TableCell>
              <TableCell className="break-all">{row.project_id}</TableCell>
              <TableCell className="break-all">{row.url}</TableCell>
              <TableCell>{row.allowed ? 'Yes' : 'No'}</TableCell>
              <TableCell>{row.reason || '—'}</TableCell>
              <TableCell>{row.status ?? '—'}</TableCell>
              <TableCell>{row.bytes ?? '—'}</TableCell>
            </TableRow>)}
          </TableBody></Table>
      </div>
      {log && <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
        <p className="text-[14px] text-muted-foreground">{log.count} {log.count === 1 ? 'request' : 'requests'} · page {log.page} of {pages}</p>
        <div className="flex gap-3"><Button variant="outline" disabled={log.page <= 1} onClick={() => setPage(log.page - 1)}>Previous</Button>
          <Button variant="outline" disabled={log.page >= pages} onClick={() => setPage(log.page + 1)}>Next</Button></div>
      </div>}
    </section>

    <Dialog open={!!removing} onOpenChange={open => { if (!open && !adding) setRemoving(null) }}>
      <DialogContent showCloseButton={false}><DialogHeader><DialogTitle>Remove {removing?.label}?</DialogTitle></DialogHeader>
        <p>Coding turns stop opening pages on this destination.{destinations?.length === 1 ? ' It is the last one, so web access turns off.' : ''}</p>
        {removeError && <p role="alert">{removeError}</p>}
        <div className="flex justify-end gap-3"><Button variant="outline" disabled={adding} onClick={() => setRemoving(null)}>Cancel</Button><Button disabled={adding} onClick={() => void remove()}>{adding ? 'Removing…' : 'Remove destination'}</Button></div>
      </DialogContent>
    </Dialog>
  </>
}
