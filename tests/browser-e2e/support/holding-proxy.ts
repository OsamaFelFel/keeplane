import { createServer, request as httpRequest, type IncomingMessage, type Server } from 'node:http'

// A fault, not a stand-in: a forwarding proxy that sits between the browser and
// Keeplane and holds back the answer to chosen requests. Every request goes to
// Keeplane unchanged and is really served; the answer is Keeplane's own, handed
// to the browser only after `holdMs`. The proxy never writes a body of its own.
// Start the browser with this proxy (see ee-01) to make "Keeplane gives no answer
// for 10 seconds" true while the server did the work.

export type Held = (request: { method: string; path: string }) => boolean

export class HoldingProxy {
  private server: Server
  held = 0

  private constructor(server: Server) {
    this.server = server
  }

  get port() {
    const address = this.server.address()
    return typeof address === 'object' && address ? address.port : 0
  }

  static start(target: string, shouldHold: Held, holdMs: number): Promise<HoldingProxy> {
    const upstream = new URL(target)
    return new Promise((resolve, reject) => {
      const proxy = new HoldingProxy(createServer())
      proxy.server.on('request', (req: IncomingMessage, res) => {
        const url = new URL(req.url ?? '/', target)
        const forwarded = httpRequest({
          host: upstream.hostname, port: upstream.port, method: req.method, path: url.pathname + url.search,
          headers: { ...req.headers, connection: 'close' }, agent: false,
        }, answer => {
          const deliver = () => {
            if (res.destroyed) return answer.resume()
            res.writeHead(answer.statusCode ?? 502, answer.headers)
            answer.pipe(res)
          }
          if (shouldHold({ method: req.method ?? 'GET', path: url.pathname })) {
            proxy.held += 1
            answer.pause()
            setTimeout(deliver, holdMs)
          } else {
            deliver()
          }
        })
        forwarded.on('error', () => res.destroy())
        req.pipe(forwarded)
      })
      proxy.server.once('error', reject)
      proxy.server.listen(0, '127.0.0.1', () => resolve(proxy))
    })
  }

  stop(): Promise<void> {
    this.server.closeAllConnections()
    return new Promise(resolve => this.server.close(() => resolve()))
  }
}
