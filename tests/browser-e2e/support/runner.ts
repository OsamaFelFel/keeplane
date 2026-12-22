import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http'

// A stand-in model runner on the host, at the address the preview allows
// (http://host.docker.internal:14424). It lists the one model it serves now and
// reports that model's context window the way a llama.cpp runner does, at /props.
// Keeplane records a window only from a runner that lists exactly one model, so
// a test serves one model, adds it, then serves the next. It answers a completion
// for every model it has served, so a model added earlier stays usable.

export class StandInRunner {
  private server: Server
  private current = ''
  private window: number | null = null
  private served = new Set<string>()
  completions = 0
  /** Completions answered, by the model each request named. */
  by: Record<string, number> = {}

  private constructor(server: Server) {
    this.server = server
  }

  static start(port = 14424): Promise<StandInRunner> {
    return new Promise((resolve, reject) => {
      const runner = new StandInRunner(createServer())
      runner.server.on('request', (req, res) => runner.handle(req, res))
      runner.server.once('error', reject)
      runner.server.listen(port, '0.0.0.0', () => resolve(runner))
    })
  }

  /** Serve this model next, with a context window in tokens, or none when the runner doesn't report one. */
  serve(model: string, contextTokens: number | null) {
    this.current = model
    this.window = contextTokens
    this.served.add(model)
  }

  stop(): Promise<void> {
    this.server.closeAllConnections()
    return new Promise(resolve => this.server.close(() => resolve()))
  }

  private handle(req: IncomingMessage, res: ServerResponse) {
    const send = (status: number, body: object) => {
      res.writeHead(status, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify(body))
    }
    if (req.method === 'GET' && req.url === '/health') return send(200, { status: 'ok' })
    if (req.method === 'GET' && req.url === '/v1/models') {
      return send(200, { object: 'list', data: this.current ? [{ id: this.current, object: 'model' }] : [] })
    }
    if (req.method === 'GET' && req.url === '/props') {
      return this.window === null ? send(404, { error: 'no props' })
        : send(200, { default_generation_settings: { n_ctx: this.window } })
    }
    if (req.method === 'POST' && req.url === '/v1/chat/completions') {
      const chunks: Buffer[] = []
      req.on('data', chunk => chunks.push(chunk))
      req.on('end', () => {
        let model = ''
        try { model = JSON.parse(Buffer.concat(chunks).toString()).model } catch { /* answered below */ }
        if (!this.served.has(model)) return send(404, { error: 'unknown model' })
        this.completions += 1
        this.by[model] = (this.by[model] ?? 0) + 1
        send(200, {
          id: 'stand-in-1', object: 'chat.completion', model,
          choices: [{ index: 0, message: { role: 'assistant', content: 'OK' }, finish_reason: 'stop' }],
          usage: { prompt_tokens: 2, completion_tokens: 1, total_tokens: 3 },
        })
      })
      return
    }
    send(404, { error: 'unknown path' })
  }
}
