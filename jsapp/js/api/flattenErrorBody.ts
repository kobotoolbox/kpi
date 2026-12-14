/**
 * Turns a Django error body into one line fit for a toast.
 */

/** These cover the whole request, so labelling them with the key would be noise. */
export const REQUEST_WIDE_ERROR_KEYS = ['detail', 'error', 'non_field_errors', '__all__']

/** Real bodies nest a level or two; the cap is only so an odd shape can't run away. */
const MAX_DEPTH = 4

/** Toasts don't set `white-space: pre-wrap`, so a newline would collapse to a space. */
const SEPARATOR = ' '

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Drops branches that held no message, so empty values don't leave blank gaps. */
function joinParts(parts: (string | null)[]): string | null {
  const messages = parts.filter((part): part is string => part !== null)
  return messages.length > 0 ? messages.join(SEPARATOR) : null
}

function flatten(value: unknown, depth: number): string | null {
  if (depth > MAX_DEPTH) {
    return null
  }

  if (typeof value === 'string') {
    return value.trim() || null
  }

  // Retry delays and limits come through as numbers.
  if (typeof value === 'number' || typeof value === 'boolean') {
    return String(value)
  }

  if (Array.isArray(value)) {
    return joinParts(value.map((item) => flatten(item, depth + 1)))
  }

  if (isPlainObject(value)) {
    return joinParts(
      Object.entries(value).map(([key, item]) => {
        const message = flatten(item, depth + 1)
        if (message === null) {
          return null
        }
        // Label once per field, not per message: flattening first keeps two errors on one field from reading
        // "name: too short. name: too common.".
        return REQUEST_WIDE_ERROR_KEYS.includes(key) ? message : `${key}: ${message}`
      }),
    )
  }

  return null
}

/**
 * Turns a parsed JSON error body into one line of text for the user, or `null` when there is no message in it.
 *
 * Pass the parsed body, never the raw response text: a response that didn't parse as JSON is an error page, a traceback
 * or a proxy notice, and none of those are written for a user.
 */
export function flattenErrorBody(body: unknown): string | null {
  // Raw text, i.e. a body that failed to parse. Callers fall back to their own message.
  if (typeof body === 'string') {
    return null
  }

  if (isPlainObject(body)) {
    for (const key of ['error', 'detail'] as const) {
      const value = body[key]
      if (typeof value === 'string' && value.trim()) {
        return value.trim()
      }
    }
  }

  return flatten(body, 0)
}
