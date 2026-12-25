export type CertificateDates = { expires: string; days_left: number; status: 'valid' | 'expires soon' | 'expired' | 'not yet valid' }
export type LinkReport = {
  applies: boolean
  state?: 'ok' | 'warning' | 'error' | 'off' | 'unknown' | 'reading'
  read_at?: string
  encrypted?: boolean | null
  plain_port?: 'open' | 'closed' | 'unknown'
  app_certificate?: CertificateDates | null
  authority?: CertificateDates | null
  off_reason?: 'certificates' | 'no_answer' | 'not_set_up' | 'gateway_not_moved' | 'app_not_listening' | null
  problems?: string[]
  // Set only while request records are turned on and something keeps them off.
  records_off?: string
  copies?: { name: string; calls: 'tls' | 'plain' | 'mixed' | 'none' | 'unknown' }[]
}

export function encryptionText(report: LinkReport): string {
  if (report.encrypted) return 'Encrypted: the gateway calls Keeplane over TLS.'
  if (report.encrypted !== false) {
    return report.copies?.some(copy => copy.calls !== 'none')
      ? 'Not known: not every gateway copy shows how it calls Keeplane.'
      : 'Not known: no gateway copy shows now how it calls Keeplane. That is expected while no model is set up.'
  }
  const why = {
    certificates: "the installer could not make or check the link's certificates",
    no_answer: 'Keeplane did not answer over TLS when the installer asked',
    not_set_up: 'TLS is not turned on for this connection',
    app_not_listening: "Keeplane's own TLS listener is off",
    gateway_not_moved: 'the gateway still calls Keeplane over plain HTTP',
  }[report.off_reason ?? 'not_set_up']
  return `Not encrypted: ${why}.`
}

const ways = {
  tls: 'calls Keeplane over TLS',
  plain: 'calls Keeplane over plain HTTP',
  mixed: 'calls Keeplane partly over plain HTTP',
  none: 'has no check loaded',
  unknown: 'cannot be read',
}

export const copyText = (copy: { name: string; calls: keyof typeof ways }): string => `${copy.name} ${ways[copy.calls]}.`

const refused = " The gateway's checks are refused until this is repaired."
const problems: Record<string, string> = {
  listener_off: 'A gateway copy calls Keeplane over TLS, but Keeplane has no TLS listener.' + refused + ' On the Docker preview, run up.py again.',
  listener_not_answering: 'Keeplane does not answer over TLS on port 3443.' + refused,
  wrong_name: "The app's certificate does not carry the name the gateway asks for." + refused,
  other_authority: "The app's certificate does not pass against the certificate authority the gateway trusts." + refused,
  authority_unreadable: "The certificate authority's certificate cannot be read.",
  app_certificate_unreadable: "The app's certificate cannot be read.",
  app_certificate_expired: "The app's certificate has expired." + refused,
  authority_expired: 'The certificate authority has expired. The gateway still accepts it, but the installer stops until it is replaced.',
  not_yet_valid: "A certificate is not valid yet. Check the computer's clock.",
}

export const linkProblemText = (problem: string): string => problems[problem] ?? 'The link has a problem.'

export function datesText(label: string, row: CertificateDates, format: (date: string) => string): string {
  if (row.status === 'expired') return `${label} expired on ${format(row.expires)}.`
  const days = row.status === 'expires soon' ? ` (${row.days_left} ${row.days_left === 1 ? 'day' : 'days'} left; replace it now)` : ''
  return `${label} expires on ${format(row.expires)}${days}.`
}
