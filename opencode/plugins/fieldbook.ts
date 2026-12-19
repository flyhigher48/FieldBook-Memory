// FieldBook plugin for OpenCode v2 (@opencode/plugin promise API).
//
// Injects a <project_memory> pack into every model call of the agent loop, adds
// memory about the files being touched before engineering tool calls, and matches
// solver errors against recorded lessons after them. It also hands the session's
// messages to the background observer (journal + quote-checked proposals) at
// checkpoints: idle (debounced), compaction, a solver fix, and shutdown. All memory
// logic lives in the Python daemon (`python -m fieldbook_memory daemon`, JSON lines over
// stdio, no ports), so porting to another harness means rewriting only this file.
//
// Copy to <project>/.opencode/plugins/fieldbook.ts (or ~/.config/opencode/plugins/).
// Only a type import: nothing to install, the file has no runtime dependencies.
import type { Plugin } from "@opencode/plugin"
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process"
import { createInterface } from "node:readline"

const env = process.env
const PYTHON = env.FIELDBOOK_PYTHON || "python" // full path to python.exe on Windows
const ENV_BUDGET = env.FIELDBOOK_BUDGET_TOKENS ? Number(env.FIELDBOOK_BUDGET_TOKENS) : undefined
const ENV_TOOL_PATTERN = env.FIELDBOOK_TOOL_PATTERN
const DEFAULT_TOOL_PATTERN = "abaqus|solidworks|mesh|surrogate"
const SOLVER_ERR =
  /\*\*\*ERROR|TOO MANY ATTEMPTS|EXCESSIVE DISTORTION|NEGATIVE EIGENVALUE|ZERO PIVOT|NUMERICAL SINGULARIT|did not converge|analysis.*(aborted|terminated)|exited with errors?/i
const OBSERVE = env.FIELDBOOK_OBSERVE !== "0" // background observer capture (default on)
const ENV_IDLE_MS = env.FIELDBOOK_IDLE_DEBOUNCE_MS ? Number(env.FIELDBOOK_IDLE_DEBOUNCE_MS) : undefined
const OBSERVE_CHUNK = 20 // messages per observe_append call
const DEBUG = env.FIELDBOOK_DEBUG === "1"
const TOOL_NOTE_BUDGET = 600
const MAX_NOTES = 3
const PACK_TTL_MS = 60_000 // re-ask the daemon after a minute so hand edits show up
const RESTART_BACKOFF_MS = 30_000

type Pending = { resolve: (v: any) => void; reject: (e: Error) => void; timer: ReturnType<typeof setTimeout> }

class Daemon {
  private proc?: ChildProcessWithoutNullStreams
  private seq = 0
  private pending = new Map<number, Pending>()
  private failedAt = 0
  constructor(private cwd: string) {}

  private fail(err: Error) {
    for (const w of this.pending.values()) {
      clearTimeout(w.timer)
      w.reject(err)
    }
    this.pending.clear()
  }

  private start() {
    const p = spawn(PYTHON, ["-m", "fieldbook_memory", "daemon"], {
      cwd: this.cwd,
      stdio: ["pipe", "pipe", "pipe"],
      windowsHide: true,
      env: { ...env, PYTHONIOENCODING: "utf-8", PYTHONUNBUFFERED: "1" },
    })
    createInterface({ input: p.stdout }).on("line", (line) => {
      let msg: any
      try {
        msg = JSON.parse(line)
      } catch {
        return
      }
      const w = this.pending.get(msg.id)
      if (!w) return
      this.pending.delete(msg.id)
      clearTimeout(w.timer)
      msg.error ? w.reject(new Error(String(msg.error))) : w.resolve(msg.result)
    })
    p.stderr.on("data", (d) => {
      if (DEBUG) console.error(`[fieldbook] ${String(d).trimEnd()}`) // drain always, never block
    })
    p.stdin.on("error", () => {}) // EPIPE after the daemon died: handled by "exit"
    // Without this handler a missing python.exe (ENOENT) would throw in the host process.
    p.on("error", (err) => {
      this.failedAt = Date.now()
      this.proc = undefined
      this.fail(new Error(`fieldbook daemon failed to start (${PYTHON}): ${err.message}`))
    })
    p.on("exit", () => {
      if (this.proc === p) this.proc = undefined
      this.fail(new Error("fieldbook daemon exited"))
    })
    this.proc = p
  }

  call<T>(method: string, params: Record<string, unknown>, timeoutMs = 4000): Promise<T> {
    if (!this.proc) {
      if (Date.now() - this.failedAt < RESTART_BACKOFF_MS)
        return Promise.reject(new Error("fieldbook daemon unavailable (backing off)"))
      this.start()
    }
    const proc = this.proc
    if (!proc) return Promise.reject(new Error("fieldbook daemon unavailable"))
    const id = ++this.seq
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id)
        reject(new Error(`${method} timed out`))
      }, timeoutMs)
      this.pending.set(id, { resolve, reject, timer })
      proc.stdin.write(JSON.stringify({ id, method, params }) + "\n")
    })
  }

  // Closing stdin lets the daemon finish queued observer work (it exits on its own after a
  // short grace period); kill it only if it is still around much later.
  stop() {
    const p = this.proc
    this.proc = undefined
    if (!p) return
    p.stdin.end()
    const t = setTimeout(() => p.kill(), 60_000)
    ;(t as any).unref?.()
    p.on("exit", () => clearTimeout(t))
  }
}

// ---- helpers ---------------------------------------------------------------
type Msg = { role?: string; content?: unknown }

function textOf(m: Msg | undefined): string {
  const c = m?.content
  if (typeof c === "string") return c
  if (Array.isArray(c))
    return c
      .filter((p: any) => p?.type === "text" && typeof p.text === "string")
      .map((p: any) => p.text)
      .join("\n")
  return ""
}

function lastUserText(messages: readonly Msg[]): string {
  for (let i = messages.length - 1; i >= 0; i--) if (messages[i]?.role === "user") return textOf(messages[i])
  return ""
}

function lastAssistantText(messages: readonly Msg[]): string {
  for (let i = messages.length - 1; i >= 0; i--) if (messages[i]?.role === "assistant") return textOf(messages[i])
  return ""
}

// memory IDs (D-0001, ENG:P-0012, GL-0003) in text or tool input: the agent used an injected entry
const MEMORY_ID = /\b(?:[A-Z]{2,8}:)?G?[A-Z]{1,2}-\d{3,}\b/

const FILE_RE = /\.(inp|cae|odb|sldprt|sldasm|step|stp|igs|iges|msh|pt|onnx|json|csv|msg|sta|dat)$/i

function pathsIn(input: unknown): string[] {
  const out = new Set<string>()
  const walk = (v: unknown, depth: number) => {
    if (depth > 6 || out.size >= 10) return
    if (typeof v === "string") {
      if (FILE_RE.test(v.trim())) out.add(v.trim())
      else for (const tok of v.split(/[\s"'=,;]+/)) if (FILE_RE.test(tok)) out.add(tok) // shell commands
    } else if (v && typeof v === "object") for (const x of Object.values(v)) walk(x, depth + 1)
  }
  walk(input, 0)
  return [...out].slice(0, 10)
}

const summarize = (v: unknown) => {
  try {
    return JSON.stringify(v ?? {}).slice(0, 400)
  } catch {
    return ""
  }
}

function resultText(event: any): string {
  if (event.status === "error") return String(event.error?.message ?? event.error ?? "")
  const r = event.result ?? {}
  const parts: string[] = []
  if (typeof r.content === "string") parts.push(r.content)
  else if (Array.isArray(r.content))
    for (const c of r.content) if (c?.type === "text" && typeof c.text === "string") parts.push(c.text)
  if (r.output !== undefined) parts.push(typeof r.output === "string" ? r.output : summarize(r.output))
  if (!parts.length && typeof r === "string") parts.push(r)
  return parts.join("\n")
}

// ---- observer wire format ---------------------------------------------------------------
// Context-hook messages are AI-SDK style: user/assistant {id, role, content: parts}; assistant
// "tool-call" parts {id, name, input}; results in role "tool" messages as "tool-result" parts
// {id, name, result: {type: "text"|"content"|"json"|"error", value}} (tool messages may lack an id).
type Wire = { mid: string; role: string; text: string; tools?: Array<Record<string, unknown>> }

function hash(s: string): string {
  let h = 5381
  for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) | 0
  return (h >>> 0).toString(36)
}

function resultValue(r: any): { output: string; status: string } {
  if (r == null) return { output: "", status: "completed" }
  if (typeof r === "string") return { output: r, status: "completed" }
  const v = r.value
  const text = (x: any): string =>
    typeof x === "string"
      ? x
      : Array.isArray(x)
        ? x.map((p: any) => (typeof p?.text === "string" ? p.text : "")).filter(Boolean).join("\n")
        : summarize(x)
  if (r.type === "error") {
    const e = typeof v === "object" && v ? [v.error, text(v.content)].filter(Boolean).join("\n") : text(v)
    return { output: String(e), status: "error" }
  }
  if (r.type === "json") return { output: summarize(v), status: "completed" }
  return { output: text(v ?? r), status: "completed" }
}

function toWire(messages: readonly any[]): Wire[] {
  const out: Wire[] = []
  for (const m of messages ?? []) {
    const role = String(m?.role ?? "")
    if (role === "system" || !role) continue
    const parts: any[] = Array.isArray(m.content) ? m.content : []
    if (role === "tool") {
      for (const p of parts) {
        if (p?.type !== "tool-result") continue
        const { output, status } = resultValue(p.result ?? p.output)
        out.push({
          mid: `tool:${p.id ?? p.toolCallId ?? hash(String(p.name) + output)}`,
          role: "tool",
          text: "",
          tools: [{ name: String(p.name ?? p.toolName ?? "tool"), output: output.slice(-20000), status }],
        })
      }
      continue
    }
    const text = textOf(m)
    const tools = parts
      .filter((p) => p?.type === "tool-call")
      .map((p) => ({ name: String(p.name ?? p.toolName ?? "tool"), input: p.input ?? p.args ?? {} }))
    if (!text && !tools.length) continue
    out.push({ mid: m.id ? String(m.id) : `${role}:${hash(text + summarize(tools))}`, role, text, tools })
  }
  return out
}

// Small LRU with TTL: the context hook runs on EVERY model call in the agent loop.
class Lru<V> {
  private m = new Map<string, { v: V; t: number }>()
  constructor(
    private cap = 64,
    private ttl = PACK_TTL_MS,
  ) {}
  get(k: string): V | undefined {
    const hit = this.m.get(k)
    if (!hit) return undefined
    this.m.delete(k)
    if (Date.now() - hit.t > this.ttl) return undefined
    this.m.set(k, hit)
    return hit.v
  }
  set(k: string, v: V) {
    this.m.set(k, { v, t: Date.now() })
    if (this.m.size > this.cap) this.m.delete(this.m.keys().next().value!)
  }
}

// ---- plugin ------------------------------------------------------------------
const plugin: Plugin.Plugin = {
  id: "fieldbook",
  async setup(ctx) {
    const root: string = ctx.location?.directory ?? process.cwd()
    const daemon = new Daemon(root)
    const packs = new Lru<{ text: string; ids: string[] }>()
    const injected = new Set<string>() // session + agent + query already counted as injected
    const usedSeen = new Set<string>() // session + assistant-text hash already scanned for IDs
    const notes = new Map<string, string[]>() // per-session notes from tool hooks
    const prompts = new Map<string, string>() // last user prompt per session
    const noMem = new Set<string>() // sessions whose current turn started with !nomem
    const addNote = (s: string, t: string) => {
      if (t) notes.set(s, [...(notes.get(s) ?? []), t].slice(-MAX_NOTES))
    }

    // Budget and tool pattern: env wins, then .agent-memory/project.toml, then defaults.
    let settings: Promise<{ budget: number; toolRe: RegExp }> | undefined
    const getSettings = () =>
      (settings ??= daemon
        .call<{ budget_tokens?: number; tool_pattern?: string }>("config", {}, 8000)
        .catch(() => ({}) as { budget_tokens?: number; tool_pattern?: string })
        .then((c) => {
          let toolRe: RegExp
          try {
            toolRe = new RegExp(ENV_TOOL_PATTERN ?? c.tool_pattern ?? DEFAULT_TOOL_PATTERN, "i")
          } catch {
            toolRe = new RegExp(DEFAULT_TOOL_PATTERN, "i")
          }
          return { budget: ENV_BUDGET ?? c.budget_tokens ?? 1500, toolRe }
        }))
    const relevantTool = async (event: { tool: string; input: unknown }) => {
      const { toolRe } = await getSettings()
      // Matches MCP tools by name (`<server>_<tool>`) and shell calls by command line (`abaqus job=…`).
      return toolRe.test(String(event.tool)) || toolRe.test(summarize(event.input))
    }

    const regs: Array<{ dispose(): Promise<void> }> = []

    // ---- observer capture ----------------------------------------------------------------
    const snaps = new Map<string, readonly any[]>() // latest message window per session
    const sent = new Map<string, Set<string>>() // mids already in the inbox
    const roots = new Map<string, Promise<string>>() // session -> root session (subagents roll up)
    const timers = new Map<string, ReturnType<typeof setTimeout>>()
    const errSeen = new Set<string>() // sessions with an unresolved solver error
    const fixPending = new Set<string>() // a relevant tool succeeded after an error: flush on next context
    let observeCfg: Promise<{ on: boolean; idleMs: number }> | undefined
    const getObserve = () =>
      (observeCfg ??= daemon
        .call<{ observer?: boolean; idle_debounce_s?: number }>("config", {}, 8000)
        .catch(() => ({}) as { observer?: boolean; idle_debounce_s?: number })
        .then((c) => ({
          on: OBSERVE && c.observer !== false,
          idleMs: ENV_IDLE_MS ?? (c.idle_debounce_s ?? 20) * 1000,
        })))
    const rootOf = (sid: string): Promise<string> => {
      let r = roots.get(sid)
      if (!r) {
        r = (async () => {
          let cur = sid
          for (let i = 0; i < 5; i++) {
            try {
              const info: any = await ctx.session.get({ sessionID: cur } as any)
              const parent = info?.parentID
              if (!parent) break
              cur = String(parent)
            } catch {
              break
            }
          }
          return cur
        })()
        roots.set(sid, r)
      }
      return r
    }
    const flush = async (sid: string, trigger: string) => {
      const t = timers.get(sid)
      if (t) clearTimeout(t)
      timers.delete(sid)
      if (!(await getObserve()).on) return
      const done = sent.get(sid) ?? new Set<string>()
      sent.set(sid, done)
      const fresh = toWire(snaps.get(sid) ?? []).filter((w) => !done.has(w.mid))
      if (!fresh.length && !trigger) return
      const root_id = await rootOf(sid)
      try {
        for (let i = 0; i < Math.max(fresh.length, 1); i += OBSERVE_CHUNK) {
          const chunk = fresh.slice(i, i + OBSERVE_CHUNK)
          const last = i + OBSERVE_CHUNK >= fresh.length
          await daemon.call("observe_append", {
            session_id: sid,
            root_id,
            messages: chunk,
            trigger: last ? trigger : "",
          })
          for (const w of chunk) done.add(w.mid)
        }
      } catch (err) {
        if (DEBUG) console.error(`[fieldbook] observe: ${(err as Error).message}`)
      }
    }
    const schedule = async (sid: string) => {
      const { on, idleMs } = await getObserve()
      if (!on) return
      const t = timers.get(sid)
      if (t) clearTimeout(t)
      const nt = setTimeout(() => void flush(sid, "idle"), idleMs)
      ;(nt as any).unref?.()
      timers.set(sid, nt)
    }

    // New user prompt: notes from the previous turn are no longer relevant.
    regs.push(
      await ctx.session.hook("prompt", (event) => {
        const sid = String(event.sessionID)
        notes.delete(sid)
        const pending = timers.get(sid) // the user is back: idle flush waits for the next idle
        if (pending) clearTimeout(pending)
        timers.delete(sid)
        const text = event.prompt?.text ?? ""
        if (/^\s*!nomem\b/i.test(text)) {
          noMem.add(sid)
          event.prompt.text = text.replace(/^\s*!nomem\b\s*/i, "") // the model never sees the switch
        } else noMem.delete(sid)
        prompts.set(sid, event.prompt.text)
      }),
    )

    // Before every model call: inject the memory pack. It is not stored in history, so it is re-injected each call.
    regs.push(
      await ctx.session.hook("context", async (event) => {
        const sid = String(event.sessionID)
        // the observer sees what the model sees (minus our injected system text)
        snaps.set(sid, (event.messages as readonly any[]).slice())
        if (fixPending.delete(sid)) void flush(sid, "fix_detected")
        if (noMem.has(sid)) return
        const query = (prompts.get(sid) || lastUserText(event.messages as readonly Msg[])).trim().slice(-4000)
        const agent = String((event as any).agent ?? "")
        let pack = ""
        if (query) {
          const key = `${agent}\u0000${query}`
          let hit = packs.get(key)
          if (hit === undefined) {
            try {
              const { budget } = await getSettings()
              const r = await daemon.call<{ text: string; ids?: string[] }>("context", {
                query,
                budget_tokens: budget,
                agent,
              })
              hit = { text: r.text, ids: r.ids ?? [] }
            } catch (err) {
              if (DEBUG) console.error(`[fieldbook] context: ${(err as Error).message}`)
              hit = { text: "", ids: [] } // memory must never break the agent
            }
            packs.set(key, hit)
          }
          pack = hit.text
          // usage: count an injection once per session/agent/query (the daemon dedupes too)
          const ukey = `${sid}\u0000${key}`
          if (hit.ids.length && !injected.has(ukey)) {
            injected.add(ukey)
            void daemon
              .call("usage_injected", { session_id: sid, ids: hit.ids, agent, query: query.slice(0, 500) })
              .catch(() => {})
          }
        }
        // usage: IDs the agent cited in its last answer
        const said = lastAssistantText(event.messages as readonly Msg[])
        if (said && MEMORY_ID.test(said)) {
          const skey = `${sid}\u0000${hash(said)}`
          if (!usedSeen.has(skey)) {
            usedSeen.add(skey)
            void daemon.call("usage_used", { session_id: sid, text: said.slice(-8000) }).catch(() => {})
          }
        }
        const text = [pack, ...(notes.get(sid) ?? [])].filter(Boolean).join("\n\n")
        if (text) event.system.push({ type: "text", text })
      }),
    )

    // Before engineering tool calls: pull memory about the files and parts being touched.
    regs.push(
      await ctx.tool.hook("execute.before", async (event) => {
        // usage: a tool call whose input names a memory ID (memory_get D-0001, a file citing it)
        const inputText = summarize(event.input)
        if (MEMORY_ID.test(inputText) || /memory_get/.test(String(event.tool)))
          void daemon
            .call("usage_used", { session_id: String(event.sessionID), input: event.input })
            .catch(() => {})
        if (noMem.has(String(event.sessionID)) || !(await relevantTool(event))) return
        try {
          const r = await daemon.call<{ text: string; ids: string[] }>("context", {
            query: `${event.tool} ${summarize(event.input)}`,
            budget_tokens: TOOL_NOTE_BUDGET,
            focus_paths: pathsIn(event.input),
          })
          if (r.ids?.length) addNote(String(event.sessionID), r.text)
        } catch {
          /* fail open */
        }
      }),
    )

    // After engineering tool calls: match solver errors against recorded lessons.
    regs.push(
      await ctx.tool.hook("execute.after", async (event) => {
        if (!(await relevantTool(event))) return
        const sid = String(event.sessionID)
        const raw = resultText(event)
        if (!SOLVER_ERR.test(raw)) {
          // an engineering tool succeeded after a solver error in this session: likely a fix
          if (event.status !== "error" && errSeen.delete(sid)) fixPending.add(sid)
          return
        }
        errSeen.add(sid)
        try {
          const r = await daemon.call<{ text: string }>("match_error", { log_text: raw.slice(-20000) })
          addNote(
            String(event.sessionID),
            r.text ||
              "<memory>No recorded lesson matches this solver error. After fixing it, run /lesson to record it.</memory>",
          )
        } catch {
          /* fail open */
        }
      }),
    )

    // Compaction: the window about to be summarised is captured first. Never sets event.result.
    regs.push(
      await ctx.session.hook("compaction", async (event) => {
        const sid = String(event.sessionID)
        snaps.set(sid, (event.messages as readonly any[]).slice())
        await flush(sid, "compaction")
      }),
    )

    // Idle: the session finished its work. Debounced, so a quick follow-up does not trigger a run.
    try {
      regs.push(
        await ctx.session.hook("experimental.idle", (event) => {
          void schedule(String(event.sessionID))
        }),
      )
    } catch {
      // Older hosts without the experimental hook: fall back to the execution event.
      const ac = new AbortController()
      regs.push({ dispose: async () => ac.abort() })
      void (async () => {
        try {
          for await (const ev of ctx.event.subscribe({
            types: ["session.execution.succeeded"],
            signal: ac.signal,
          })) {
            const sid = (ev as any)?.data?.sessionID
            if (sid) void schedule(String(sid))
          }
        } catch {
          /* stream closed */
        }
      })()
    }

    return async () => {
      await Promise.all(regs.map((r) => r.dispose().catch(() => {})))
      // shutdown checkpoint: hand over whatever is new, bounded so closing OpenCode stays fast
      const flushes = [...snaps.keys()].map((sid) => flush(sid, "shutdown"))
      await Promise.race([Promise.all(flushes), new Promise((r) => setTimeout(r, 3000))])
      daemon.stop()
    }
  },
}

export default plugin
