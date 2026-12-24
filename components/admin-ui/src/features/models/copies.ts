export type CopyState = 'up_to_date' | 'not_yet_shown' | 'behind' | 'unreadable'
export type Problem = { kind: 'store' | 'reload_failed' | 'not_loaded' | 'still_loaded' | 'old_definition'; model?: string }
export type Change = { model: string | null; kind: 'added' | 'changed' | 'removed' | null; since: string | null; seconds_left: number }
export type Copy = { name: string; state: CopyState; problems: Problem[]; changes: Change[] }
export type CopiesReport = {
  applies: boolean
  copies?: Copy[]
  shown?: { model: string; kind: string; since: string }[]
  never_enrolled?: string[]
  leftover_checks?: string[]
}

export const stateNames: Record<CopyState, string> = {
  up_to_date: 'Up to date', not_yet_shown: 'A change not yet shown', behind: 'Behind', unreadable: 'Cannot be read',
}

export function problemText(problem: Problem): string {
  if (problem.kind === 'store') return 'Behind, cannot read the store.'
  if (problem.kind === 'reload_failed') return 'It reports that its last reload failed.'
  if (problem.kind === 'not_loaded') return `It has not loaded ${problem.model}.`
  if (problem.kind === 'still_loaded') return `It still has ${problem.model} loaded.`
  return `It still has the old definition of ${problem.model}.`
}

const changeNames = { added: 'was added', changed: 'was changed', removed: 'was removed' }

export function changeText(change: Change, format: (since: string) => string): string {
  const what = change.model ? `${change.model} ${change.kind ? changeNames[change.kind] : 'is not yet shown'}` : 'A change to the gateway'
  const since = change.since ? `, ${format(change.since)}` : ', since unknown'
  const wait = change.seconds_left > 0
    ? ` This is normal for up to ${Math.ceil(change.seconds_left / 60)} more ${change.seconds_left > 60 ? 'minutes' : 'minute'}.`
    : ' It has taken too long.'
  return `${what}${since}.${wait}`
}

// What to do about a copy, or '' when there is nothing to do.
export function advice(state: CopyState): string {
  if (state === 'up_to_date') return ''
  if (state === 'not_yet_shown') return 'Nothing to do yet. Check again in a few minutes.'
  if (state === 'unreadable') return 'Check that the copy is running and ready, and read its logs.'
  return 'Developers are refused on this copy. Holders of the gateway runtime key on its private port can still be answered until it heals. Check that it can reach its database and read its logs; if it stays behind, restart it.'
}
