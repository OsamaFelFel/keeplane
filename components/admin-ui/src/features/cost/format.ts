// Money is a decimal string, and is formatted from the digits with whole-number
// arithmetic, never through a float. As in `keeplane usage`: cents from $1 (with
// thousands separators), otherwise to the millionth of a dollar and never fewer than
// two decimals; halves round up.
function roundedUnits(value: string, places: number): bigint | null {
  const match = /^(\d+)(?:\.(\d+))?$/.exec(value.trim())
  if (!match) return null
  const fraction = match[2] ?? ''
  const kept = BigInt(match[1] + fraction.slice(0, places).padEnd(places, '0'))
  return fraction.length > places && fraction.charCodeAt(places) >= 53 ? kept + 1n : kept
}

// The dollars of a money field, or null when it is not a plain decimal string (a
// missing field, a number, "", "abc", "1e-7"): the caller then shows its "no figure" words,
// never the raw value. Cents only when the amount itself is at least $1, as in the command line.
export function dollars(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const match = /^(\d+)(?:\.(\d+))?$/.exec(value.trim())
  if (!match) return null
  if (BigInt(match[1]) >= 1n) {
    const cents = roundedUnits(value, 2)!
    const whole = (cents / 100n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ',')
    return `$${whole}.${(cents % 100n).toString().padStart(2, '0')}`
  }
  const millionths = roundedUnits(value, 6)!
  const whole = millionths / 1_000_000n
  const fraction = (millionths % 1_000_000n).toString().padStart(6, '0').replace(/0+$/, '').padEnd(2, '0')
  return `$${whole}.${fraction}`
}

// A day as the command line shows it: "21 December 2026". A timestamp is read in UTC.
export function longDate(value: string): string {
  const date = new Date(value.length === 10 ? `${value}T00:00:00Z` : value)
  if (Number.isNaN(date.valueOf())) return value
  return date.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' })
}
