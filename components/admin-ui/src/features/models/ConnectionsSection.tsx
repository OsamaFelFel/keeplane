import { useState, type FormEvent } from 'react'
import { api, action, sendRemoval, ApiError } from '@/app/api'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

import { kindNames, removeBlock, type Connection, type ConnectionKind } from './connections'
import type { Unconfirmed } from './UnconfirmedDialog'

const selectStyle = 'h-11 w-full rounded-[6px] border border-input bg-background px-3 text-[15px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring'

type Dialogs =
  | { kind: 'add' }
  | { kind: 'address' | 'key' | 'remove'; connection: Connection }

export function ConnectionsSection({ connections, loadError, disabled, onChanged, onNotice, onUnconfirmed }: {
  connections: Connection[] | null
  loadError: string
  disabled: boolean
  onChanged: () => Promise<void>
  onNotice: (text: string) => void
  onUnconfirmed: (notice: Unconfirmed) => void
}) {
  const [dialog, setDialog] = useState<Dialogs | null>(null)
  const [busy, setBusy] = useState(false)
  const [dialogError, setDialogError] = useState('')
  const [name, setName] = useState('')
  const [kind, setKind] = useState<ConnectionKind>('openai_compatible')
  const [address, setAddress] = useState('')
  const [key, setKey] = useState('')
  const [testModel, setTestModel] = useState('')

  function open(next: Dialogs) {
    setDialog(next); setDialogError(''); setKey(''); setTestModel(''); setName('')
    setKind('openai_compatible')
    setAddress(next.kind === 'address' ? next.connection.base_url : '')
  }

  function close() { if (!busy) { setDialog(null); setKey('') } }

  // The key is sent once, then cleared whatever the answer: it is never shown again.
  async function send(run: () => Promise<unknown>, done: string, reloadOnFailure = false) {
    setBusy(true); setDialogError('')
    try {
      const result = await run() as { unconfirmed?: Unconfirmed } | undefined
      setDialog(null)
      if (result?.unconfirmed) { onNotice(''); onUnconfirmed(result.unconfirmed) }
      else onNotice(done)
      await onChanged()
    } catch (cause) {
      setDialogError(cause instanceof ApiError ? cause.message : 'Keeplane did not answer.')
      // A refused delete, or a server error after the change may have been made, can leave the list stale.
      if (reloadOnFailure || !(cause instanceof ApiError) || cause.status >= 500) void onChanged()
    } finally { setKey(''); setBusy(false) }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!dialog || dialog.kind === 'remove') return
    if (dialog.kind === 'add') {
      void send(() => action('/api/connections', 'POST', {
        name: name.trim(), kind, base_url: address.trim(), ...(key ? { key } : {}),
      }), `Added ${name.trim()}.`)
      return
    }
    const target = dialog.connection
    const body = dialog.kind === 'address'
      ? { base_url: address.trim(), ...(target.has_key ? { key } : {}), ...(target.has_key && !target.models.length ? { test_model: testModel.trim() } : {}) }
      : { key, ...(!target.models.length ? { test_model: testModel.trim() } : {}) }
    void send(() => api(`/api/connections/${encodeURIComponent(target.id)}`, {
      method: 'PATCH', headers: { 'Content-Type': 'application/json', 'X-Keeplane-Action': '1' }, body: JSON.stringify(body),
    }), dialog.kind === 'address' ? `Changed the address of ${target.name}.` : `Saved the key of ${target.name}.`)
  }

  function remove() {
    if (dialog?.kind !== 'remove') return
    const target = dialog.connection
    void send(() => sendRemoval(`/api/connections/${encodeURIComponent(target.id)}`), `Removed ${target.name}.`, true)
  }

  const insecure = !!key && !!address.trim() && !address.trim().toLowerCase().startsWith('https://')
  const current = dialog && dialog.kind !== 'add' && dialog.kind !== 'remove' ? dialog.connection : null

  return <section className="mt-6 rounded-[8px] border border-border bg-card p-5 md:p-6" aria-labelledby="connections-heading">
    <h2 id="connections-heading" className="text-[18px] font-semibold">Provider connections</h2>
    <div className="mt-4 flex flex-wrap items-center justify-between gap-4">
      <p className="text-[15px] text-muted-foreground">One address and at most one key that many models share. Add models on a connection from Add model.</p>
      <Button variant="outline" disabled={disabled} onClick={() => open({ kind: 'add' })}>Add connection</Button>
    </div>
    {loadError && <p className="mt-4 text-[15px]" role="alert">Provider connections could not load. {loadError}</p>}
    <div className="keeplane-table-frame mt-4" role="region" aria-label="Provider connections table" tabIndex={0}>
      <Table><TableHeader><TableRow><TableHead>Name</TableHead><TableHead>Kind</TableHead><TableHead>Address</TableHead><TableHead>Key</TableHead><TableHead>Models</TableHead><TableHead><span className="sr-only">Actions</span></TableHead></TableRow></TableHeader>
        <TableBody>{connections === null ? <TableRow><TableCell colSpan={6}>{loadError ? 'Connections unavailable' : 'Loading connections…'}</TableCell></TableRow> :
          connections.length === 0 ? <TableRow><TableCell colSpan={6}>No connections yet</TableCell></TableRow> :
          connections.map(item => {
            const block = removeBlock(item)
            const canAddKey = !item.has_key && item.models.length === 0
            return <TableRow key={item.id}>
              <TableCell className="font-medium">{item.name}</TableCell>
              <TableCell>{kindNames[item.kind] ?? item.kind}</TableCell>
              <TableCell className="break-all">{item.base_url}</TableCell>
              <TableCell>{item.has_key ? 'Has a key' : 'No key'}</TableCell>
              <TableCell>{item.models.length ? item.models.join(', ') : 'None'}</TableCell>
              <TableCell><div className="flex flex-wrap gap-x-4 gap-y-1">
                <Button variant="link" className="h-6 min-h-6 px-0 text-[15px]" aria-label={`Change address of ${item.name}`} disabled={disabled} onClick={() => open({ kind: 'address', connection: item })}>Change address</Button>
                {(item.has_key || canAddKey) && <Button variant="link" className="h-6 min-h-6 px-0 text-[15px]" aria-label={`${item.has_key ? 'Replace' : 'Add'} key of ${item.name}`} disabled={disabled} onClick={() => open({ kind: 'key', connection: item })}>{item.has_key ? 'Replace key' : 'Add key'}</Button>}
                <Button variant="link" className="h-6 min-h-6 px-0 text-[15px]" aria-label={`Remove ${item.name}`} aria-describedby={block ? `remove-block-${item.id}` : undefined} disabled={disabled || !!block} onClick={() => open({ kind: 'remove', connection: item })}>Remove</Button>
                {block && <span id={`remove-block-${item.id}`} className="basis-full text-[14px] leading-5 text-muted-foreground">{block}</span>}
              </div></TableCell>
            </TableRow>
          })}
        </TableBody></Table>
    </div>

    <Dialog open={dialog !== null && dialog.kind !== 'remove'} onOpenChange={open => { if (!open) close() }}>
      <DialogContent showCloseButton={false}><DialogHeader><DialogTitle>{dialog?.kind === 'add' ? 'Add connection' : dialog?.kind === 'address' ? `Change address of ${current?.name}` : `${current?.has_key ? 'Replace' : 'Add'} key of ${current?.name}`}</DialogTitle></DialogHeader>
        <form className="grid gap-5" onSubmit={submit}>
          {dialog?.kind === 'add' && <>
            <div><Label htmlFor="connection-name" className="keeplane-field-label">Name</Label><Input id="connection-name" required maxLength={80} value={name} disabled={busy} onChange={event => setName(event.target.value)} /></div>
            <div><Label htmlFor="connection-kind" className="keeplane-field-label">Kind</Label>
              <select id="connection-kind" className={selectStyle} value={kind} disabled={busy} onChange={event => setKind(event.target.value as ConnectionKind)}>
                {(Object.keys(kindNames) as ConnectionKind[]).map(value => <option key={value} value={value}>{kindNames[value]}</option>)}
              </select></div>
          </>}
          {(dialog?.kind === 'add' || dialog?.kind === 'address') && <div><Label htmlFor="connection-address" className="keeplane-field-label">Address</Label>
            <Input id="connection-address" type="url" required value={address} disabled={busy} placeholder="Starts with https://" onChange={event => setAddress(event.target.value)} />
            <p className="mt-1 text-[14px] leading-5 text-muted-foreground">A connection with a key must use an https:// address, so the key is only sent over a protected connection.</p></div>}
          {dialog?.kind === 'address' && current?.has_key && <p className="text-[14px] leading-5 text-muted-foreground">This connection has a key. To change its address, enter the key again below: a key never follows a changed address to a new host.</p>}
          {(dialog?.kind === 'key' || dialog?.kind === 'add' || (dialog?.kind === 'address' && current?.has_key)) && <div>
            <Label htmlFor="connection-key" className="keeplane-field-label">{dialog?.kind === 'add' ? 'Key (optional)' : dialog?.kind === 'address' ? 'Key, entered again' : 'New key'}</Label>
            <Input id="connection-key" type="password" autoComplete="new-password" required={dialog?.kind !== 'add'} value={key} disabled={busy} onChange={event => setKey(event.target.value)} />
            <p className="mt-1 text-[14px] leading-5 text-muted-foreground">Keys are never shown again.</p></div>}
          {insecure && <p role="alert" className="text-[15px]">A connection with a key must use an https:// address.</p>}
          {(dialog?.kind === 'key' || (dialog?.kind === 'address' && current?.has_key)) && current && !current.models.length && <div><Label htmlFor="connection-test-model" className="keeplane-field-label">Model to test the key on</Label>
            <Input id="connection-test-model" required maxLength={256} value={testModel} disabled={busy} onChange={event => setTestModel(event.target.value)} />
            <p className="mt-1 text-[14px] leading-5 text-muted-foreground">No model uses this connection yet, so give the provider's name of a model to test the key on.</p></div>}
          {dialogError && <p role="alert" className="text-[15px]">{dialogError}</p>}
          <div className="flex justify-end gap-3"><Button type="button" variant="outline" disabled={busy} onClick={close}>Cancel</Button>
            <Button type="submit" disabled={busy || insecure}>{busy ? 'Saving…' : dialog?.kind === 'add' ? 'Add connection' : 'Save'}</Button></div>
        </form>
      </DialogContent>
    </Dialog>
    <Dialog open={dialog?.kind === 'remove'} onOpenChange={open => { if (!open) close() }}>
      <DialogContent showCloseButton={false}><DialogHeader><DialogTitle>Remove {dialog?.kind === 'remove' ? dialog.connection.name : ''}?</DialogTitle></DialogHeader>
        <p>Keeplane forgets this connection's address{dialog?.kind === 'remove' && dialog.connection.has_key ? ' and deletes its key' : ''}.</p>
        {dialogError && <p role="alert">{dialogError}</p>}
        <div className="flex justify-end gap-3"><Button variant="outline" disabled={busy} onClick={close}>Cancel</Button><Button disabled={busy} onClick={remove}>{busy ? 'Removing…' : 'Remove connection'}</Button></div>
      </DialogContent>
    </Dialog>
  </section>
}
