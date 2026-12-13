export type Connection = { id: string; name: string; kind: ConnectionKind; base_url: string; has_key: boolean; models: string[] }
export type ConnectionKind = 'openai_compatible' | 'openai' | 'anthropic'

export const kindNames: Record<ConnectionKind, string> = {
  openai_compatible: 'OpenAI-compatible server', openai: 'OpenAI', anthropic: 'Anthropic',
}

// The reason a connection cannot be removed, or '' when it can.
export function removeBlock(connection: Connection): string {
  if (!connection.models.length) return ''
  const count = connection.models.length
  return `${count} ${count === 1 ? 'model uses' : 'models use'} this connection (${connection.models.join(', ')}). Remove ${count === 1 ? 'it' : 'them'} first.`
}
