import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { api, action, sendRemoval, ApiError } from '@/app/api'
import { Button } from '@/components/ui/button'
import { FailureAlert } from '@/components/FailureAlert'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { ConnectionsSection } from './ConnectionsSection'
import { CopiesSection } from './CopiesSection'
import { LinkSection } from './LinkSection'
import { UnconfirmedDialog, type Unconfirmed } from './UnconfirmedDialog'
import type { Connection } from './connections'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

type ProviderKeyChoice = 'none' | 'shared' | 'personal'
type Model = {
  id: string
  provider: string
  kind: string
  approved?: boolean
  key_choice?: ProviderKeyChoice | null
  developer_key_count?: number
  approved_classes?: string[]
  owned_by_keeplane?: boolean
  connection?: { id: string; name: string; kind: string }
}
type Level = {
  level: 'simple' | 'standard' | 'complex'
  name: string
  model_id: string | null
  keeplane_pick: string | null
  changed_by_admin: boolean
  admin_model_id: string | null
  admin_model_set_up: boolean | null
}
type PersonaRule = { persona: string; name: string; model_id: string; model_set_up: boolean }
type Persona = { persona: string; name: string }
type InUse = { model: string; levels: string[]; personaRules: string[] }
type Classes = { enabled: boolean; classes: { name: string }[] }
type RunnerModels = { models: string[]; runtime?: Record<string, { active_context_tokens?: number; training_context_tokens?: number }> }

// Spec 004 ST10 and D110: the key choices Edit can save. A model keeps its own
// choice; one with no key may move to developers' own keys if it is a cloud
// model; one on developers' own keys may move to No key only on a customer-run
// gateway. A shared key can't be chosen here: Edit has no step to enter one.
function keyChoices(model: Model, customerRunGateway: boolean): Record<ProviderKeyChoice, boolean> {
  const current = model.key_choice ?? 'none'
  return {
    shared: current === 'shared',
    personal: current === 'personal' || (current === 'none' && model.kind === 'cloud'),
    none: current === 'none' || (current === 'personal' && customerRunGateway),
  }
}

const selectStyle = 'h-11 w-full rounded-[6px] border border-input bg-background px-3 text-[15px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring'

function ClassChoices({ choices, selected, onChange }: {
  choices: string[]; selected: string[]; onChange: (names: string[]) => void
}) {
  return <fieldset><legend className="keeplane-field-label">Approved for</legend>
    {choices.map(name => <label key={name} className="flex min-h-9 items-center gap-2 text-[15px]">
      <input type="checkbox" checked={selected.includes(name)} onChange={event => onChange(event.target.checked ? [...selected, name] : selected.filter(item => item !== name))} />{name}
    </label>)}
    <p className="text-[14px] leading-5 text-muted-foreground">Projects with no data class can use any model Keeplane has set up.</p>
  </fieldset>
}

export function ModelsPage() {
  const [models, setModels] = useState<Model[] | null>(null)
  const [classes, setClasses] = useState<Classes | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [unconfirmed, setUnconfirmed] = useState<Unconfirmed | null>(null)
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<Model | null>(null)
  const [removing, setRemoving] = useState(false)
  const [busy, setBusy] = useState(false)
  const [dialogError, setDialogError] = useState('')
  const [addFailure, setAddFailure] = useState<{ title: string; reason: string } | null>(null)
  const [editKeyChoice, setEditKeyChoice] = useState<ProviderKeyChoice>('none')
  const [customerRunGateway, setCustomerRunGateway] = useState(false)
  const [showCopies, setShowCopies] = useState(false)
  const [showLink, setShowLink] = useState(false)
  const [adminInterfaceNotLimited, setAdminInterfaceNotLimited] = useState(false)
  const [duplicate, setDuplicate] = useState('')
  const [source, setSource] = useState<'runner' | 'openai' | 'anthropic' | 'connection'>('runner')
  const [runnerAddress, setRunnerAddress] = useState('')
  const [runnerModels, setRunnerModels] = useState<RunnerModels | null>(null)
  const [finding, setFinding] = useState(false)
  const [modelName, setModelName] = useState('')
  const [connections, setConnections] = useState<Connection[] | null>(null)
  const [connectionsError, setConnectionsError] = useState('')
  const [connectionId, setConnectionId] = useState('')
  const [providerModel, setProviderModel] = useState('')
  const [rates, setRates] = useState({ input: '', output: '', cache_read: '', cache_write: '', date: '', source: '' })
  const [keyChoice, setKeyChoice] = useState<ProviderKeyChoice>('shared')
  const [sharedKey, setSharedKey] = useState('')
  const [replacementKey, setReplacementKey] = useState('')
  const [approvedClasses, setApprovedClasses] = useState<string[]>([])
  const [levels, setLevels] = useState<Level[]>([])
  const [changingLevel, setChangingLevel] = useState<Level | null>(null)
  const [levelModel, setLevelModel] = useState('')
  const [inUse, setInUse] = useState<InUse | null>(null)
  const [rules, setRules] = useState<PersonaRule[]>([])
  const [personas, setPersonas] = useState<Persona[]>([])
  const [addingRule, setAddingRule] = useState(false)
  const [rulePersona, setRulePersona] = useState('')
  const [ruleModel, setRuleModel] = useState('')

  const refresh = useCallback(async () => {
    try {
      const [catalog, classListing] = await Promise.all([
        api<{ models: Model[]; levels?: Level[]; persona_rules?: PersonaRule[]; personas?: Persona[]; customer_run_gateway?: boolean; admin_interface_not_limited?: boolean; gateway_copies?: boolean; gateway_link?: boolean }>('/api/models'), api<Classes>('/api/data-classes'),
      ])
      setModels(catalog.models.filter(model => model.kind !== 'endpoint-trial' || model.approved !== undefined))
      setLevels(catalog.levels ?? [])
      setRules(catalog.persona_rules ?? [])
      setPersonas(catalog.personas ?? [])
      setCustomerRunGateway(catalog.customer_run_gateway === true)
      setAdminInterfaceNotLimited(catalog.admin_interface_not_limited === true)
      setShowCopies(catalog.gateway_copies === true)
      setShowLink(catalog.gateway_link === true)
      setClasses(classListing)
      setError('')
      // The connections list is its own request: the models still load without it.
      api<{ connections: Connection[] }>('/api/connections').then(result => { setConnections(result.connections ?? []); setConnectionsError('') }).catch(cause => setConnectionsError((cause as Error).message))
      return catalog.models
    } catch (cause) {
      setError((cause as Error).message)
      return []
    }
  }, [])
  // oxlint-disable-next-line react/set-state-in-effect -- Refresh updates state after remote API requests.
  useEffect(() => { void refresh() }, [refresh])

  function openAdd() {
    setDialogError(''); setAddFailure(null); setDuplicate(''); setAdding(true); setSource('runner'); setModelName('')
    setRunnerAddress(''); setRunnerModels(null); setSharedKey(''); setKeyChoice('shared')
    setApprovedClasses([])
    setConnectionId(''); setProviderModel(''); setRates({ input: '', output: '', cache_read: '', cache_write: '', date: '', source: '' })
  }

  async function findRunner() {
    if (!runnerAddress.trim()) return
    setFinding(true); setDialogError(''); setRunnerModels(null); setModelName('')
    try {
      setRunnerModels(await action<RunnerModels>('/api/runners/models', 'POST', { address: runnerAddress.trim() }))
    } catch (cause) { setDialogError((cause as Error).message) }
    finally { setFinding(false) }
  }

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const name = modelName.trim()
    setBusy(true); setDialogError(''); setAddFailure(null); setDuplicate('')
    try {
      const given = Object.fromEntries(Object.entries(rates).filter(([, value]) => value.trim()).map(([field, value]) => [field, value.trim()]))
      const result = await action<{ existing?: boolean; unconfirmed?: Unconfirmed }>('/api/models', 'POST', {
        ...(source === 'connection' ? {
          name, model: providerModel.trim(), connection: connectionId,
          ...(Object.keys(given).length ? { rates: given } : {}),
        } : {
          name, model: name, source,
          ...(source === 'runner' ? { address: runnerAddress.trim() } : {
            key_choice: keyChoice, ...(keyChoice === 'shared' ? { shared_key: sharedKey } : {}),
          }),
        }),
        ...(classes?.enabled ? { approved_classes: approvedClasses } : {}),
      })
      if (result.existing) throw new ApiError(409, `${name} from Local runner is already added.`)
      setAdding(false); setSharedKey('')
      setUnconfirmed(result.unconfirmed ?? null)
      setNotice(result.unconfirmed ? '' : `Added ${name}.`)
      for (const delay of [0, 300, 900, 2000]) {
        if (delay) await new Promise(resolve => setTimeout(resolve, delay))
        if ((await refresh()).some(model => model.id === name)) break
      }
    } catch (cause) {
      const message = (cause as Error).message
      // Spec 004 ST10: a duplicate is shown on the Model field; any other
      // refusal as "[Model] wasn't added" with the reason, as in Model-add-failed.
      if (cause instanceof ApiError && cause.status === 409 && message.endsWith(' is already added.')) setDuplicate(message)
      else setAddFailure({
        title: `${name || 'Model'} wasn't added`,
        reason: message.endsWith('Nothing was saved.') ? `${message} Check the details and try again.` : message,
      })
    }
    finally { setBusy(false) }
  }

  function openEdit(model: Model) {
    setEditing(model); setDialogError(''); setReplacementKey(''); setEditKeyChoice(model.key_choice ?? 'none')
    setApprovedClasses(model.approved_classes || [])
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!editing) return
    setBusy(true); setDialogError('')
    try {
      const result = await action<{ unconfirmed?: Unconfirmed }>(`/api/models/${encodeURIComponent(editing.id)}/setup`, 'POST', {
        key_choice: editKeyChoice,
        ...(classes?.enabled ? { approved_classes: approvedClasses } : {}),
        ...(replacementKey && editKeyChoice === 'shared' ? { replace_shared_key: replacementKey } : {}),
      })
      setUnconfirmed(result.unconfirmed ?? null)
      setNotice(result.unconfirmed ? '' : `${editing.approved ? 'Saved' : 'Set up'} ${editing.id}.`)
      setEditing(null); setReplacementKey('')
      await refresh()
    } catch (cause) {
      const message = (cause as Error).message
      // Spec 004 ST10: a refusal that saved nothing asks to check the details.
      setDialogError(message.endsWith('Nothing was saved.') ? `${message} Check the details and try again.` : message)
    }
    finally { setBusy(false) }
  }

  function levelsUsing(modelId: string) {
    return levels.filter(level => level.changed_by_admin && level.admin_model_id === modelId).map(level => level.name)
  }

  function rulesUsing(modelId: string) {
    return rules.filter(rule => rule.model_id === modelId).map(rule => rule.name)
  }

  function startRemove() {
    if (!editing) return
    setDialogError('')
    const used = { model: editing.id, levels: levelsUsing(editing.id), personaRules: rulesUsing(editing.id) }
    if (used.levels.length || used.personaRules.length) { setEditing(null); setInUse(used) }
    else setRemoving(true)
  }

  async function remove() {
    if (!editing) return
    setBusy(true); setDialogError('')
    try {
      const result = await sendRemoval<{ gateway_model_preserved: boolean }>(`/api/models/${encodeURIComponent(editing.id)}/setup`)
      setNotice(result.gateway_model_preserved ? `Removed Keeplane setup for ${editing.id}. The gateway model remains.` :
        `Removed ${editing.id} from Keeplane and the gateway.`)
      setRemoving(false); setEditing(null)
      await refresh()
    } catch (cause) {
      const used = cause instanceof ApiError && cause.status === 409 ? cause.body.in_use as { levels?: string[]; persona_rules?: string[] } | undefined : undefined
      if (used?.levels?.length || used?.persona_rules?.length) {
        // A level or persona rule was changed to this model after the page loaded.
        setRemoving(false); setInUse({ model: editing.id, levels: used.levels ?? [], personaRules: used.persona_rules ?? [] }); setEditing(null)
        void refresh()
      } else setDialogError((cause as Error).message)
    }
    finally { setBusy(false) }
  }

  function openLevel(level: Level) {
    setChangingLevel(level); setDialogError('')
    setLevelModel(level.model_id ?? '')
  }

  async function saveLevel(modelId: string | null) {
    if (!changingLevel) return
    setBusy(true); setDialogError('')
    try {
      const result = await action<{ levels: Level[] }>(`/api/levels/${changingLevel.level}`, 'POST', { model_id: modelId })
      setLevels(result.levels)
      setNotice(modelId ? `${changingLevel.name} now uses ${modelId}.` : `${changingLevel.name} uses Keeplane's pick again.`)
      setChangingLevel(null)
    } catch (cause) { setDialogError((cause as Error).message) }
    finally { setBusy(false) }
  }

  function openRule() {
    setAddingRule(true); setDialogError('')
    setRulePersona(personas[0]?.persona ?? ''); setRuleModel('')
  }

  async function addRule(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const persona = personas.find(item => item.persona === rulePersona)
    if (!persona || !ruleModel) return
    setBusy(true); setDialogError('')
    try {
      const result = await action<{ persona_rules: PersonaRule[] }>(`/api/persona-rules/${encodeURIComponent(persona.persona)}`, 'POST', { model_id: ruleModel })
      setRules(result.persona_rules)
      setNotice(`${persona.name}'s work now goes to ${ruleModel}.`)
      setAddingRule(false)
    } catch (cause) { setDialogError((cause as Error).message) }
    finally { setBusy(false) }
  }

  const replacedRule = rules.find(rule => rule.persona === rulePersona)
  const setUpModels = (models ?? []).filter(model => model.approved === true).map(model => model.id)

  const runtime = runnerModels?.runtime?.[modelName]
  return <>
    <div className="keeplane-page-heading"><div><h1>Models and routing</h1><p>Register the models you use. Keeplane routes each task to a fitting model.</p></div></div>
    {/* Stays until the gateway is enrolled on a base with the limit. */}
    {adminInterfaceNotLimited && <div className="mt-5">
      <FailureAlert title="The gateway's admin interface is not limited yet: finish the upgrade">
        The models already set up keep working. The upgrade guide says how to start the gateway on a new trusted base and enrol it again.
      </FailureAlert>
    </div>}
    {notice && <p className="mt-5 text-[15px]" role="status">{notice}</p>}
    {error && <div className="mt-5 flex flex-wrap items-center gap-3" role="alert">
      <p><strong>The model gateway isn't answering.</strong> Developers' tasks can't reach any model, and models can't be added or changed, until it answers again.</p>
      <Button variant="outline" onClick={() => void refresh()}>Try again</Button>
    </div>}
    <section className="mt-6 rounded-[8px] border border-border bg-card p-5 md:p-6">
      <h2 className="text-[18px] font-semibold">Models</h2>
      <div className="mt-4 flex flex-wrap items-center justify-between gap-4"><p className="text-[15px] text-muted-foreground">Every model you add is registered in the gateway.</p>
        <Button variant="outline" disabled={!!error || !classes} onClick={openAdd}>Add model</Button></div>
      <div className="keeplane-table-frame mt-4" role="region" aria-label="Models table" tabIndex={0}>
        <Table><TableHeader><TableRow><TableHead>Model</TableHead><TableHead>Provider</TableHead><TableHead>Reached</TableHead><TableHead>Key</TableHead>
          {classes?.enabled && <TableHead>Approved for</TableHead>}<TableHead><span className="sr-only">Actions</span></TableHead></TableRow></TableHeader>
          <TableBody>{models === null ? <TableRow><TableCell colSpan={classes?.enabled ? 6 : 5}>Loading models…</TableCell></TableRow> :
            models.length === 0 ? <TableRow><TableCell colSpan={classes?.enabled ? 6 : 5}>No models added yet</TableCell></TableRow> :
            models.map(model => <TableRow key={model.id}>
              <TableCell><span className="font-medium">{model.id}</span>{model.approved === false && <span className="block text-[14px] text-muted-foreground">Added outside Keeplane</span>}</TableCell>
              <TableCell>{model.provider}</TableCell><TableCell>{model.kind === 'cloud' ? 'Cloud' : model.kind === 'unknown' ? 'Unknown' : 'Local'}</TableCell>
              <TableCell>{model.approved === false ? 'Not set' : model.key_choice === 'shared' ? 'Shared' : model.key_choice === 'personal' ? <>
                Each developer's own
                {typeof model.developer_key_count === 'number' && <span className="block text-[14px] leading-5 text-muted-foreground">
                  {model.developer_key_count} {model.developer_key_count === 1 ? 'developer has' : 'developers have'} added a key
                </span>}
              </> : 'None'}</TableCell>
              {classes?.enabled && <TableCell>{model.approved === false ? 'Not set · gets no work' : model.approved_classes?.join(', ') || 'None'}</TableCell>}
              <TableCell>{model.approved !== undefined && <Button variant="link" className="h-6 min-h-6 px-0 text-[15px]" disabled={!!error} onClick={() => openEdit(model)}>{model.approved ? 'Edit' : 'Set up'}</Button>}</TableCell>
            </TableRow>)}
          </TableBody></Table>
      </div>
      <p className="mt-4 text-[14px] leading-5 text-muted-foreground">A model added outside Keeplane gets no work until you set it up.</p>
    </section>

    <ConnectionsSection connections={connections} loadError={connectionsError} disabled={!!error} onChanged={async () => { await refresh() }} onNotice={setNotice} onUnconfirmed={setUnconfirmed} />

    {(showLink || customerRunGateway) && <LinkSection customerRun={customerRunGateway} />}

    {showCopies && <CopiesSection />}

    <section className="mt-6 rounded-[8px] border border-border bg-card p-5 md:p-6" aria-labelledby="complexity-heading">
      <h2 id="complexity-heading" className="text-[18px] font-semibold">Complexity</h2>
      <p className="mt-4 text-[15px] text-muted-foreground">Keeplane judges each task's complexity and picks a model for each level from the models you add.</p>
      <div className="keeplane-table-frame mt-4" role="region" aria-label="Complexity levels table" tabIndex={0}>
        <Table><TableHeader><TableRow><TableHead>Level</TableHead><TableHead>Model</TableHead><TableHead><span className="sr-only">Actions</span></TableHead></TableRow></TableHeader>
          <TableBody>{models === null ? <TableRow><TableCell colSpan={3}>Loading models…</TableCell></TableRow> :
            levels.map(level => <TableRow key={level.level}>
              <TableCell>{level.name}</TableCell>
              <TableCell>{level.model_id ? <>
                <span className="font-medium">{level.model_id}</span>{level.changed_by_admin && level.admin_model_set_up ? ' · changed by an admin' : " · Keeplane's pick"}
                {level.changed_by_admin && !level.admin_model_set_up && <span className="block text-[14px] leading-5 text-muted-foreground">
                  An admin chose {level.admin_model_id}, which isn't set up now.
                </span>}
              </> : <span className="text-muted-foreground">No model set up yet</span>}</TableCell>
              <TableCell><Button variant="link" className="h-6 min-h-6 px-0 text-[15px]" aria-label={`Change ${level.name}`} disabled={!!error || !setUpModels.length} onClick={() => openLevel(level)}>Change</Button></TableCell>
            </TableRow>)}
          </TableBody></Table>
      </div>
    </section>

    <section className="mt-6 rounded-[8px] border border-border bg-card p-5 md:p-6" aria-labelledby="persona-rules-heading">
      <h2 id="persona-rules-heading" className="text-[18px] font-semibold">Persona rules</h2>
      <div className="mt-4 flex flex-wrap items-center justify-between gap-4"><p className="text-[15px] text-muted-foreground">Send a persona's work to a chosen model.</p>
        <Button variant="outline" disabled={!!error || !setUpModels.length || !personas.length} onClick={openRule}>Add rule</Button></div>
      <div className="keeplane-table-frame mt-4" role="region" aria-label="Persona rules table" tabIndex={0}>
        <Table><TableHeader><TableRow><TableHead>When</TableHead><TableHead>Route to</TableHead></TableRow></TableHeader>
          <TableBody>{models === null ? <TableRow><TableCell colSpan={2}>Loading models…</TableCell></TableRow> :
            rules.length === 0 ? <TableRow><TableCell colSpan={2}>No persona rules yet</TableCell></TableRow> :
            rules.map(rule => <TableRow key={rule.persona}>
              <TableCell>Persona is {rule.name}</TableCell>
              <TableCell><span className="font-medium">{rule.model_id}</span>
                {!rule.model_set_up && <span className="block text-[14px] leading-5 text-muted-foreground">{rule.model_id} isn't set up now, so this rule sends no work.</span>}</TableCell>
            </TableRow>)}
          </TableBody></Table>
      </div>
    </section>

    <Dialog open={adding} onOpenChange={open => { if (!open && !busy) setAdding(false) }}>
      <DialogContent showCloseButton={false}><DialogHeader><DialogTitle>Add model</DialogTitle></DialogHeader>
        <form className="grid gap-5" onSubmit={event => void add(event)}>
          <div><Label htmlFor="model-source" className="keeplane-field-label">Provider</Label>
            <select id="model-source" className={selectStyle} value={source} disabled={busy} onChange={event => {
              setSource(event.target.value as typeof source); setModelName(''); setRunnerModels(null); setDialogError(''); setDuplicate('')
            }}><option value="runner">Local runner</option><option value="openai">OpenAI</option><option value="anthropic">Anthropic</option>{!!connections?.length && <option value="connection">On a connection</option>}</select>
            <p className="mt-1 text-[14px] text-muted-foreground">A cloud provider, a local runner on your network, or a provider connection you added above.</p></div>
          {source === 'connection' ? <>
            <div><Label htmlFor="model-connection" className="keeplane-field-label">Connection</Label>
              <select id="model-connection" className={selectStyle} value={connectionId} required disabled={busy} onChange={event => setConnectionId(event.target.value)}>
                <option value="">Choose a connection</option>{connections?.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select></div>
            <div><Label htmlFor="connection-model-id" className="keeplane-field-label">Model id in Keeplane</Label><Input id="connection-model-id" required maxLength={63} value={modelName} aria-invalid={!!duplicate} disabled={busy} onChange={event => { setModelName(event.target.value); setDuplicate('') }} />
              <p className="mt-1 text-[14px] text-muted-foreground">Lowercase letters, numbers, dots and dashes. Routes and prices use it.</p>{duplicate && <p className="mt-1 text-[14px]" role="alert">{duplicate}</p>}</div>
            <div><Label htmlFor="provider-model" className="keeplane-field-label">Provider's model name</Label><Input id="provider-model" required maxLength={256} value={providerModel} disabled={busy} onChange={event => setProviderModel(event.target.value)} />
              <p className="mt-1 text-[14px] text-muted-foreground">As the provider spells it, for example amazon/ergo-1.0.</p></div>
            <fieldset className="grid gap-3"><legend className="keeplane-field-label">Rates (optional)</legend>
              <p className="text-[14px] leading-5 text-muted-foreground">US dollars per million tokens, copied from the provider. Give the input and output rates with the date and the source.</p>
              <div className="grid grid-cols-2 gap-3">
                {([['input', 'Input'], ['output', 'Output'], ['cache_read', 'Cache read'], ['cache_write', 'Cache write']] as const).map(([field, label]) => <div key={field}>
                  <Label htmlFor={`rate-${field}`} className="keeplane-field-label">{label}</Label>
                  <Input id={`rate-${field}`} inputMode="decimal" value={rates[field]} disabled={busy} onChange={event => setRates(current => ({ ...current, [field]: event.target.value }))} /></div>)}
              </div>
              <div><Label htmlFor="rate-date" className="keeplane-field-label">Date copied</Label><Input id="rate-date" type="date" value={rates.date} disabled={busy} onChange={event => setRates(current => ({ ...current, date: event.target.value }))} /></div>
              <div><Label htmlFor="rate-source" className="keeplane-field-label">Source</Label><Input id="rate-source" maxLength={200} value={rates.source} disabled={busy} onChange={event => setRates(current => ({ ...current, source: event.target.value }))} /></div>
            </fieldset>
          </> : source === 'runner' ? <>
            <div><Label htmlFor="runner-address" className="keeplane-field-label">Runner address</Label>
              <div className="flex flex-wrap gap-2"><Input id="runner-address" type="url" className="min-w-0 flex-1" required value={runnerAddress} disabled={busy} onChange={event => {
                setRunnerAddress(event.target.value); setRunnerModels(null); setModelName('')
              }} placeholder="http://qwen:8080" /><Button type="button" variant="outline" disabled={finding || busy || !runnerAddress.trim()} onClick={() => void findRunner()}>{finding ? 'Finding…' : 'Find models'}</Button></div></div>
            <div><Label htmlFor="runner-model" className="keeplane-field-label">Model</Label>
              <select id="runner-model" className={selectStyle} value={modelName} required aria-invalid={!!duplicate} disabled={busy || !runnerModels?.models.length} onChange={event => { setModelName(event.target.value); setDuplicate('') }}>
                <option value="">{runnerModels ? 'Choose a model' : 'Find models first'}</option>{runnerModels?.models.map(name => <option key={name} value={name}>{name}</option>)}
              </select>{duplicate && <p className="mt-1 text-[14px]" role="alert">{duplicate}</p>}{runtime?.active_context_tokens && <p className="mt-1 text-[14px] text-muted-foreground">Active context: {runtime.active_context_tokens.toLocaleString()} tokens.</p>}</div>
          </> : <>
            <div><Label htmlFor="cloud-model" className="keeplane-field-label">Model</Label><Input id="cloud-model" required maxLength={100} value={modelName} aria-invalid={!!duplicate} disabled={busy} onChange={event => { setModelName(event.target.value); setDuplicate('') }} />{duplicate && <p className="mt-1 text-[14px]" role="alert">{duplicate}</p>}</div>
            <fieldset><legend className="keeplane-field-label">Provider key</legend>
              <label className="flex min-h-9 items-center gap-2 text-[15px]"><input type="radio" name="provider-key" checked={keyChoice === 'shared'} disabled={busy} onChange={() => setKeyChoice('shared')} />One shared key for the organization</label>
              <label className="flex min-h-9 items-center gap-2 text-[15px]"><input type="radio" name="provider-key" checked={keyChoice === 'personal'} disabled={busy} onChange={() => setKeyChoice('personal')} />Each developer adds their own key</label>
              <label className="flex min-h-9 items-center gap-2 text-[15px]"><input type="radio" name="provider-key" checked={keyChoice === 'none'} disabled={busy} onChange={() => setKeyChoice('none')} />No key needed</label>
              {keyChoice === 'personal' && <p className="text-[14px] leading-5 text-muted-foreground">Developers add their own keys from the CLI. Keys are never shown again.</p>}
            </fieldset>
            {keyChoice === 'shared' && <div><Label htmlFor="shared-key" className="keeplane-field-label">Shared key</Label><Input id="shared-key" type="password" autoComplete="new-password" required minLength={12} value={sharedKey} disabled={busy} onChange={event => setSharedKey(event.target.value)} /><p className="mt-1 text-[14px] text-muted-foreground">Keys are never shown again.</p></div>}
          </>}
          {classes?.enabled && <ClassChoices choices={classes.classes.map(item => item.name)} selected={approvedClasses} onChange={setApprovedClasses} />}
          {dialogError && <p role="alert" className="text-[15px]">{dialogError}</p>}
          {addFailure && <FailureAlert title={addFailure.title}>{addFailure.reason}</FailureAlert>}
          <div className="flex justify-end gap-3"><Button type="button" variant="outline" disabled={busy} onClick={() => setAdding(false)}>Cancel</Button><Button type="submit" disabled={busy || !modelName.trim() || (source === 'connection' && (!connectionId || !providerModel.trim()))}>{busy ? 'Adding…' : 'Add model'}</Button></div>
        </form>
      </DialogContent>
    </Dialog>

    <Dialog open={!!editing} onOpenChange={open => { if (!open && !busy) setEditing(null) }}>
      <DialogContent showCloseButton={false}><DialogHeader><DialogTitle>{editing?.approved ? `Edit ${editing.id}` : `Set up ${editing?.id}`}</DialogTitle></DialogHeader>
        <form className="grid gap-5" onSubmit={event => void save(event)}>
          <p className="text-[15px] text-muted-foreground">{editing?.provider} · {editing?.kind === 'cloud' ? 'Cloud' : 'Local'}. Keeplane checks that the {editKeyChoice === 'personal' ? 'provider' : 'model'} answers before saving.</p>
          {editing?.connection && <p className="text-[14px] leading-5 text-muted-foreground">This model is on the connection {editing.connection.name}, which holds its address and key. Change them under Provider connections.</p>}
          {editing && !editing.connection && (() => {
            const available = keyChoices(editing, customerRunGateway)
            const choice = (value: ProviderKeyChoice, label: string) => <label className={`flex min-h-9 items-center gap-2 text-[15px]${available[value] ? '' : ' text-muted-foreground'}`}>
              <input type="radio" name="edit-provider-key" checked={editKeyChoice === value} disabled={busy || !available[value]} onChange={() => setEditKeyChoice(value)} />{label}</label>
            // Until Edit can make every key move, say how to reach a greyed-out one.
            const greyedOut = !Object.values(available).every(Boolean)
            return <fieldset role="radiogroup" aria-describedby={greyedOut ? 'edit-provider-key-unavailable' : undefined}><legend className="keeplane-field-label">Provider key</legend>
              {choice('shared', 'One shared key for the organization')}
              {choice('personal', 'Each developer adds their own key')}
              {choice('none', 'No key needed')}
              {editKeyChoice === 'personal' && <p className="text-[14px] leading-5 text-muted-foreground">Developers add their own keys from the CLI. Keys are never shown again.</p>}
              {greyedOut && <p id="edit-provider-key-unavailable" className="text-[14px] leading-5 text-muted-foreground">To use a choice that's greyed out, remove the model and add it again with that key choice.</p>}
            </fieldset>
          })()}
          {editKeyChoice === 'shared' && editing?.key_choice === 'shared' && !editing.connection && editing.owned_by_keeplane && editing.kind === 'cloud' && <div><Label htmlFor="replacement-key" className="keeplane-field-label">Replace shared key</Label><Input id="replacement-key" type="password" autoComplete="new-password" value={replacementKey} disabled={busy} onChange={event => setReplacementKey(event.target.value)} /><p className="mt-1 text-[14px] text-muted-foreground">Leave it empty to keep the current key.</p></div>}
          {classes?.enabled && <ClassChoices choices={classes.classes.map(item => item.name)} selected={approvedClasses} onChange={setApprovedClasses} />}
          {dialogError && <p role="alert" className="text-[15px]">{dialogError}</p>}
          <div className="flex flex-wrap justify-end gap-3">{editing?.approved && <Button type="button" variant="outline" className="mr-auto" disabled={busy} onClick={startRemove}>{editing.owned_by_keeplane ? 'Remove model' : 'Remove setup'}</Button>}
            <Button type="button" variant="outline" disabled={busy} onClick={() => setEditing(null)}>Cancel</Button><Button type="submit" disabled={busy}>{busy ? 'Saving…' : 'Save'}</Button></div>
        </form>
      </DialogContent>
    </Dialog>
    <UnconfirmedDialog notice={unconfirmed} onClose={() => setUnconfirmed(null)} />
    <Dialog open={removing} onOpenChange={open => { if (!open && !busy) setRemoving(false) }}>
      <DialogContent showCloseButton={false}><DialogHeader><DialogTitle>{editing?.owned_by_keeplane ? `Remove ${editing.id}?` : 'Remove Keeplane setup?'}</DialogTitle></DialogHeader>
        <p>Keeplane stops sending work to {editing?.id}{editing?.owned_by_keeplane ? ' and removes it from the gateway.' : '. The model stays in the gateway.'}</p>
        {dialogError && <p role="alert">{dialogError}</p>}
        <div className="flex justify-end gap-3"><Button variant="outline" disabled={busy} onClick={() => setRemoving(false)}>Cancel</Button><Button disabled={busy} onClick={() => void remove()}>{busy ? 'Removing…' : editing?.owned_by_keeplane ? 'Remove model' : 'Remove setup'}</Button></div>
      </DialogContent>
    </Dialog>
    <Dialog open={!!inUse} onOpenChange={open => { if (!open) setInUse(null) }}>
      <DialogContent showCloseButton={false}><DialogHeader><DialogTitle>{inUse?.model} is still in use</DialogTitle></DialogHeader>
        <div className="grid gap-2"><p className="text-[15px]">Routing still sends work to it here:</p>
          <ul className="list-disc pl-5 text-[15px]">{inUse?.levels.map(name => <li key={`level-${name}`}>Complexity level: {name}</li>)}
            {inUse?.personaRules.map(name => <li key={`rule-${name}`}>Persona rule: {name}</li>)}</ul></div>
        <p className="text-[15px]">Move these to another model first, then remove it.</p>
        <div className="flex justify-end gap-3"><Button onClick={() => setInUse(null)}>Close</Button></div>
      </DialogContent>
    </Dialog>
    <Dialog open={addingRule} onOpenChange={open => { if (!open && !busy) setAddingRule(false) }}>
      <DialogContent showCloseButton={false}><DialogHeader><DialogTitle>Add persona rule</DialogTitle></DialogHeader>
        <form className="grid gap-5" onSubmit={event => void addRule(event)}>
          <div><Label htmlFor="rule-persona" className="keeplane-field-label">When the persona is</Label>
            <select id="rule-persona" className={selectStyle} value={rulePersona} required disabled={busy} onChange={event => setRulePersona(event.target.value)}>
              {personas.map(item => <option key={item.persona} value={item.persona}>{item.name}</option>)}
            </select>
            {replacedRule && <p className="mt-1 text-[14px] text-muted-foreground">{replacedRule.name}'s work goes to {replacedRule.model_id} now. This rule replaces it.</p>}</div>
          <div><Label htmlFor="rule-model" className="keeplane-field-label">Route to</Label>
            <select id="rule-model" className={selectStyle} value={ruleModel} required disabled={busy} onChange={event => setRuleModel(event.target.value)}>
              <option value="">Choose a model</option>
              {setUpModels.map(name => <option key={name} value={name}>{name}</option>)}
            </select></div>
          {dialogError && <p role="alert" className="text-[15px]">{dialogError}</p>}
          <div className="flex justify-end gap-3"><Button type="button" variant="outline" disabled={busy} onClick={() => setAddingRule(false)}>Cancel</Button>
            <Button type="submit" disabled={busy || !rulePersona || !ruleModel}>{busy ? 'Adding…' : 'Add rule'}</Button></div>
        </form>
      </DialogContent>
    </Dialog>
    <Dialog open={!!changingLevel} onOpenChange={open => { if (!open && !busy) setChangingLevel(null) }}>
      <DialogContent showCloseButton={false}><DialogHeader><DialogTitle>Model for {changingLevel?.name}</DialogTitle></DialogHeader>
        <form className="grid gap-5" onSubmit={event => { event.preventDefault(); void saveLevel(levelModel) }}>
          <div><Label htmlFor="level-model" className="keeplane-field-label">Model</Label>
            <select id="level-model" className={selectStyle} value={levelModel} required disabled={busy} onChange={event => setLevelModel(event.target.value)}>
              {!setUpModels.includes(levelModel) && <option value="">Choose a model</option>}
              {setUpModels.map(name => <option key={name} value={name}>{name}</option>)}
            </select>
            {changingLevel?.keeplane_pick && <p className="mt-1 text-[14px] text-muted-foreground">Keeplane's pick is {changingLevel.keeplane_pick}.</p>}</div>
          {dialogError && <p role="alert" className="text-[15px]">{dialogError}</p>}
          <div className="flex flex-wrap justify-between gap-3">
            <Button type="button" variant="outline" disabled={busy || !changingLevel?.changed_by_admin} onClick={() => void saveLevel(null)}>Use Keeplane's pick</Button>
            <div className="ml-auto flex gap-3"><Button type="button" variant="outline" disabled={busy} onClick={() => setChangingLevel(null)}>Cancel</Button>
              <Button type="submit" disabled={busy || !levelModel}>{busy ? 'Saving…' : 'Save'}</Button></div>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  </>
}
