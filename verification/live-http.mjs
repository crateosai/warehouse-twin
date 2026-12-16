export function liveUrl(origin, site) {
  const url = new URL(origin)
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
    throw new Error('Supply an HTTP(S) gateway URL without credentials')
  }
  if (url.protocol === 'http:' && !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)) {
    throw new Error('Use HTTPS for a gateway outside this machine')
  }
  const address = new URL('/', url)
  return { address, endpoint: new URL(`/live/v1/sites/${encodeURIComponent(site)}/`, address) }
}

export async function gatewayJson(endpoint, route, token, body) {
  const url = new URL(route, endpoint)
  const response = await fetch(url, {
    method: body === undefined ? 'GET' : 'POST',
    headers: {
      Authorization: `Bearer ${token}`,
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    redirect: 'error',
    signal: AbortSignal.timeout(10_000),
  })
  if (!response.ok) throw new Error(`Gateway ${response.status} at ${url.pathname}`)
  return response.json()
}

export async function sendPicks(endpoint, token, events, progress) {
  const result = await gatewayJson(endpoint, 'ingest', token, { events, ...(progress === undefined ? {} : { progress }) })
  if (result.version !== 1 || !Array.isArray(result.results) || result.results.length !== events.length) {
    throw new Error('Unexpected gateway ingestion acknowledgement')
  }
  return result
}
