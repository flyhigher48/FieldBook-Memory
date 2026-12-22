// FieldBook plugin for OpenCode v2 (@opencode/plugin promise API).
//
// Attaches a <project_memory> pack to each user message as the model sees it, adds
// memory about the files being touched to engineering tool results, and matches
// solver errors against recorded lessons. Only the outgoing request changes: the chat
// shows what the user typed. The system prompt is never touched and text sent once is
// re-sent byte for byte, so provider prompt caches and session ids derived from a hash of
// the conversation stay valid. It also hands the session's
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

// ---- frozen memory -----------------------------------------------------------------------
// What was attached to one message, kept for the life of the session. "" means the message went
// out without memory and must stay that way. `q` identifies the agent + query behind a pack.
type Frozen = { text: string; q?: string }

const userKey = (m: any) => `u:${m.id ? String(m.id) : hash(textOf(m))}`
// Some model servers restart call ids at call_0 every turn, so the output is part of the key.
const toolKey = (p: any) => `t:${p.id}:${hash(resultValue(p.result).output)}`

function withNote(result: any, note: string): any {
  if (result?.type === "content" && Array.isArray(result.value))
    return { ...result, value: [...result.value, { type: "text", text: note }] }
  const v = result?.value
  const text = typeof v === "string" ? v : (JSON.stringify(v) ?? "")
  return { type: result?.type === "error" ? "error" : "text", value: `${text}\n\n${note}` }
}

// Copies of the messages with their frozen memory attached; the originals are left alone.
function attach(messages: readonly any[], frozen: ReadonlyMap<string, Frozen>): any[] {
  return messages.map((m) => {
    if (m?.role === "user") {
      const text = frozen.get(userKey(m))?.text
      if (!text) return m
      const content = typeof m.content === "string" ? [{ type: "text", text: m.content }] : (m.content ?? [])
      return { ...m, content: [...content, { type: "text", text: `\n\n${text}` }] } // some APIs join the parts
    }
    if (m?.role !== "tool" || !Array.isArray(m.content)) return m
    let changed = false
    const content = m.content.map((p: any) => {
      const text = p?.type === "tool-result" ? frozen.get(toolKey(p))?.text : undefined
      if (!text) return p
      changed = true
      return { ...p, result: withNote(p.result, text) }
    })
    return changed ? { ...m, content } : m
  })
}

// ---- plugin ------------------------------------------------------------------
const plugin: Plugin.Plugin = {
  id: "fieldbook",
  async setup(ctx) {
    const root: string = ctx.location?.directory ?? process.cwd()
    const daemon = new Daemon(root)
    const frozen = new Map<string, Promise<Map<string, Frozen>>>() // session -> message key -> memory
    const sentTools = new Map<string, Set<string>>() // tool results already sent, per session
    const usedSeen = new Set<string>() // session + assistant-text hash already scanned for IDs
    const notes = new Map<string, Array<{ call: string; text: string }>>() // tool notes not attached yet
    const prompts = new Map<string, string>() // last user prompt per session
    const noMem = new Set<string>() // sessions whose current turn started with !nomem
    const addNote = (s: string, call: string, text: string) => {
      if (text) notes.set(s, [...(notes.get(s) ?? []), { call, text }])
    }

    // Frozen memory lives in OpenCode's plugin storage, so a resumed session re-sends the same text.
    const prefixOf = (sid: string) => `frozen/${sid}/`
    const loadFrozen = (sid: string): Promise<Map<string, Frozen>> => {
      let f = frozen.get(sid)
      if (!f) {
        f = (async () => {
          const out = new Map<string, Frozen>()
          const prefix = prefixOf(sid)
          try {
            let after: string | undefined
            do {
              const page = await ctx.storage.scan({ prefix, ...(after ? { after } : {}) })
              for (const e of page.entries) out.set(e.key.slice(prefix.length), e.value as Frozen)
              after = page.next
            } while (after)
          } catch (err) {
            if (DEBUG) console.error(`[fieldbook] storage: ${(err as Error).message}`)
          }
          return out
        })()
        frozen.set(sid, f)
      }
      return f
    }
    const freeze = async (sid: string, key: string, value: Frozen) => {
      ;(await loadFrozen(sid)).set(key, value)
      try {
        await ctx.storage.set(prefixOf(sid) + key, value)
      } catch (err) {
        if (DEBUG) console.error(`[fieldbook] storage: ${(err as Error).message}`)
      }
    }
    const dropFrozen = async (sid: string) => {
      const keys = [...(await loadFrozen(sid)).keys()]
      frozen.delete(sid)
      sentTools.delete(sid)
      for (const k of keys) await ctx.storage.remove(prefixOf(sid) + k)
    }

    // Decide the memory for the newest user message, once. A message the model has already
    // answered is history: adding to it now would change what was sent before.
    const freezePack = async (sid: string, agent: string, messages: readonly any[]) => {
      const f = await loadFrozen(sid)
      let i = messages.length - 1
      while (i >= 0 && messages[i]?.role !== "user") i--
      if (i < 0 || f.has(userKey(messages[i]))) return
      if (messages.slice(i + 1).some((m) => m?.role === "assistant")) return
      const key = userKey(messages[i])
      const query = (prompts.get(sid) || lastUserText(messages as readonly Msg[])).trim().slice(-4000)
      if (noMem.has(sid) || !query) return freeze(sid, key, { text: "" })
      const inWindow = messages.filter((m) => m?.role === "user").map((m) => f.get(userKey(m)))
      const q = hash(`${agent}\u0000${query}`)
      // e.g. a background notice in the same turn: that pack is already in the conversation
      if (inWindow.some((x) => x?.text && x.q === q)) return freeze(sid, key, { text: "" })
      let text = ""
      try {
        const { budget } = await getSettings()
        const r = await daemon.call<{ text: string; ids?: string[] }>("context", {
          query,
          budget_tokens: budget,
          agent,
        })
        text = r.text ?? ""
        if (r.ids?.length)
          void daemon
            .call("usage_injected", { session_id: sid, ids: r.ids, agent, query: query.slice(0, 500) })
            .catch(() => {})
      } catch (err) {
        if (DEBUG) console.error(`[fieldbook] context: ${(err as Error).message}`) // memory must never break the agent
      }
      if (inWindow.some((x) => x?.text === text)) text = "" // identical pack already in the conversation
      await freeze(sid, key, { text, q })
    }

    // Pin waiting tool notes to the result they belong to, or to the newest new result when the
    // call has none of its own (code mode). A result that was already sent is never changed.
    const freezeNotes = async (sid: string, messages: readonly any[]) => {
      const seen = sentTools.get(sid) ?? new Set<string>()
      sentTools.set(sid, seen)
      let start = messages.length
      while (start > 0 && messages[start - 1]?.role !== "assistant") start--
      const fresh = messages
        .slice(start)
        .filter((m) => m?.role === "tool" && Array.isArray(m.content))
        .flatMap((m) => m.content as any[])
        .filter((p) => p?.type === "tool-result" && !seen.has(toolKey(p)))
      const waiting = notes.get(sid)
      if (waiting?.length && fresh.length) {
        notes.delete(sid)
        const f = await loadFrozen(sid)
        const byKey = new Map<string, string[]>()
        for (const n of waiting) {
          const key = toolKey(fresh.find((p) => String(p.id) === n.call) ?? fresh[fresh.length - 1])
          byKey.set(key, [...(byKey.get(key) ?? []), n.text])
        }
        for (const [key, texts] of byKey)
          if (!f.has(key)) await freeze(sid, key, { text: [...new Set(texts)].slice(-MAX_NOTES).join("\n\n") })
      }
      for (const p of fresh) seen.add(toolKey(p))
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

    // Before every model call: attach memory to the outgoing copy of the messages. It is not stored in
    // the chat history, so everything attached so far is attached again, unchanged, on each call.
    regs.push(
      await ctx.session.hook("context", async (event) => {
        const sid = String(event.sessionID)
        const messages = (event.messages as readonly any[]).slice()
        snaps.set(sid, messages) // the observer sees the conversation without our memory
        if (fixPending.delete(sid)) void flush(sid, "fix_detected")
        await freezePack(sid, String((event as any).agent ?? ""), messages)
        await freezeNotes(sid, messages)
        event.messages = attach(messages, await loadFrozen(sid))
        if (noMem.has(sid)) return
        // usage: IDs the agent cited in its last answer
        const said = lastAssistantText(messages as readonly Msg[])
        if (said && MEMORY_ID.test(said)) {
          const skey = `${sid}\u0000${hash(said)}`
          if (!usedSeen.has(skey)) {
            usedSeen.add(skey)
            void daemon.call("usage_used", { session_id: sid, text: said.slice(-8000) }).catch(() => {})
          }
        }
      }),
    )

    // Side questions reuse the conversation: send the same prefix, decide nothing new.
    regs.push(
      await ctx.session.hook("generate", async (event) => {
        event.messages = attach(event.messages as readonly any[], await loadFrozen(String(event.sessionID)))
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
          if (r.ids?.length) addNote(String(event.sessionID), String(event.id), r.text)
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
            sid,
            String(event.id),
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
        event.messages = attach(event.messages as readonly any[], await loadFrozen(sid)) // same prefix as before
      }),
    )

    // A deleted session takes its frozen memory with it.
    const deleted = new AbortController()
    regs.push({ dispose: async () => deleted.abort() })
    void (async () => {
      try {
        for await (const ev of ctx.event.subscribe({ types: ["session.deleted"], signal: deleted.signal })) {
          const sid = (ev as any)?.data?.sessionID
          if (sid) await dropFrozen(String(sid)).catch(() => {})
        }
      } catch {
        /* stream closed */
      }
    })()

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
