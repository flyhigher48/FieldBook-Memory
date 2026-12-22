// FieldBook extension for the pi coding agent (@earendil-works/pi-coding-agent).
//
// Same daemon, same protocol as the OpenCode plugin (`python -m fieldbook_memory daemon`, JSON
// lines over stdio, protocol 2). What it does, by pi event:
//
//   context             attach the <project_memory> pack to the newest user message in the
//                       outgoing request, and count it (usage_injected). The chat and the
//                       system prompt are not changed, and earlier messages are re-sent with
//                       the exact text they had, so prompt caches and session ids derived from
//                       a hash of the conversation stay valid
//   tool_call           tool input naming a memory ID → usage_used; remember file paths
//   tool_result         for engineering tools: append memory about the touched files, and
//                       for solver errors the matching lessons, to the tool result
//   message_end         buffer user/assistant text for the observer; IDs cited by the
//                       assistant → usage_used
//   agent_settled       hand the buffered messages to the observer (trigger "idle")
//   session_shutdown    final hand-over (trigger "shutdown"), stop the daemon
//
// Install: copy to ~/.pi/agent/extensions/fieldbook.ts (global) or
// <project>/.pi/extensions/fieldbook.ts (loads once the project is trusted).
// Env: FIELDBOOK_PYTHON (python with fieldbook_memory installed), FIELDBOOK_BUDGET_TOKENS,
// FIELDBOOK_TOOL_PATTERN, FIELDBOOK_OBSERVE=0 to disable capture, FIELDBOOK_DEBUG=1.
//
// Written against pi's documented extension API (docs/extensions.md); event payload
// shapes that the docs leave open (message content, tool result) are read defensively.
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent"
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process"
import { createInterface } from "node:readline"

const env = process.env
const PYTHON = env.FIELDBOOK_PYTHON || "python"
const BUDGET = env.FIELDBOOK_BUDGET_TOKENS ? Number(env.FIELDBOOK_BUDGET_TOKENS) : undefined
const DEFAULT_TOOL_PATTERN = "abaqus|solidworks|mesh|surrogate|bash"
const SOLVER_ERR =
  /\*\*\*ERROR|TOO MANY ATTEMPTS|EXCESSIVE DISTORTION|NEGATIVE EIGENVALUE|ZERO PIVOT|did not converge|Traceback \(most recent call last\)|exited with errors?/i
const OBSERVE = env.FIELDBOOK_OBSERVE !== "0"
const DEBUG = env.FIELDBOOK_DEBUG === "1"
const MEMORY_ID = /\b(?:[A-Z]{2,8}:)?G?[A-Z]{1,2}-\d{3,}\b/
const FILE_RE = /\.(inp|cae|odb|py|ts|js|toml|json|csv|msg|sta|dat|step|stp|md)$/i
const TOOL_NOTE_BUDGET = 600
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
      if (DEBUG) console.error(`[fieldbook] ${String(d).trimEnd()}`)
    })
    p.stdin.on("error", () => {})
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

  stop() {
    const p = this.proc
    this.proc = undefined
    if (!p) return
    p.stdin.end()
    const t = setTimeout(() => p.kill(), 60_000)
    ;(t as any).unref?.()
  }
}

// ---- helpers ---------------------------------------------------------------------------
function textOf(content: unknown): string {
  if (typeof content === "string") return content
  if (Array.isArray(content))
    return content
      .map((c: any) => (typeof c === "string" ? c : c?.type === "text" && typeof c.text === "string" ? c.text : ""))
      .filter(Boolean)
      .join("\n")
  if (content && typeof content === "object" && "content" in (content as any)) return textOf((content as any).content)
  return ""
}

const summarize = (v: unknown) => {
  try {
    return JSON.stringify(v ?? {}).slice(0, 400)
  } catch {
    return ""
  }
}

function pathsIn(input: unknown): string[] {
  const out = new Set<string>()
  const walk = (v: unknown, depth: number) => {
    if (depth > 6 || out.size >= 10) return
    if (typeof v === "string") {
      for (const tok of v.split(/[\s"'=,;]+/)) if (FILE_RE.test(tok)) out.add(tok)
    } else if (v && typeof v === "object") for (const x of Object.values(v)) walk(x, depth + 1)
  }
  walk(input, 0)
  return [...out]
}

function hash(s: string): string {
  let h = 5381
  for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) | 0
  return (h >>> 0).toString(36)
}

// ---- frozen memory ---------------------------------------------------------------------
// What was attached to one user message ("" = sent without memory). Stored as custom session
// entries, which pi keeps out of the model context, so a resumed session re-sends the same text.
const FROZEN = "fieldbook-memory"
type Frozen = { key: string; text: string }

const userKey = (m: any) => `${m?.timestamp ?? ""}:${hash(textOf(m?.content))}`

// ---- extension -------------------------------------------------------------------------
export default function (pi: ExtensionAPI) {
  let daemon: Daemon | undefined
  let toolRe = new RegExp(env.FIELDBOOK_TOOL_PATTERN ?? DEFAULT_TOOL_PATTERN, "i")
  let budget = BUDGET ?? 1500
  const buffer: Array<{ mid: string; role: string; text: string }> = []
  const toolNotes = new Map<string, string>() // toolCallId -> memory about the touched files
  const frozen = new Map<string, string>() // user message key -> attached memory
  let sessionId = ""

  const loadFrozen = (ctx: any) => {
    frozen.clear()
    try {
      for (const e of ctx?.sessionManager?.getEntries?.() ?? [])
        if (e?.type === "custom" && e.customType === FROZEN && e.data?.key)
          frozen.set(String(e.data.key), String(e.data.text ?? ""))
    } catch (err) {
      if (DEBUG) console.error(`[fieldbook] frozen memory: ${(err as Error).message}`)
    }
  }

  const sid = (ctx: any): string => {
    try {
      return String(ctx?.sessionManager?.getSessionId?.() ?? sessionId ?? "pi")
    } catch {
      return sessionId || "pi"
    }
  }

  const flush = async (ctx: any, trigger: string) => {
    if (!OBSERVE || !daemon || !buffer.length) return
    const messages = buffer.splice(0, buffer.length)
    const s = sid(ctx)
    await daemon
      .call("observe_append", { session_id: s, root_id: s, messages, trigger }, 8000)
      .catch((e) => DEBUG && console.error(`[fieldbook] observe: ${(e as Error).message}`))
  }

  // processes start here, not in the factory (pi docs)
  pi.on("session_start", async (_event: any, ctx: any) => {
    daemon ??= new Daemon(String(ctx?.cwd ?? process.cwd()))
    sessionId = sid(ctx)
    loadFrozen(ctx)
    try {
      const c = await daemon.call<{ budget_tokens?: number; tool_pattern?: string }>("config", {}, 8000)
      budget = BUDGET ?? c.budget_tokens ?? budget
      if (!env.FIELDBOOK_TOOL_PATTERN && c.tool_pattern) toolRe = new RegExp(c.tool_pattern, "i")
    } catch {
      /* fail open: defaults */
    }
  })

  // Decide the memory for the newest user message, once. A message the model has already answered
  // is history: adding to it now would change what was sent before.
  const freezePack = async (messages: any[], ctx: any) => {
    let i = messages.length - 1
    while (i >= 0 && messages[i]?.role !== "user") i--
    if (i < 0 || frozen.has(userKey(messages[i]))) return
    if (messages.slice(i + 1).some((m) => m?.role === "assistant")) return
    const query = textOf(messages[i].content).trim().slice(-4000)
    let text = ""
    if (daemon && query && !query.startsWith("!nomem")) {
      try {
        const r = await daemon.call<{ text: string; ids?: string[] }>("context", {
          query,
          budget_tokens: budget,
          agent: "pi",
        })
        text = r.text ?? ""
        if (r.ids?.length)
          void daemon
            .call("usage_injected", { session_id: sid(ctx), ids: r.ids, agent: "pi", query: query.slice(0, 500) })
            .catch(() => {})
      } catch (err) {
        if (DEBUG) console.error(`[fieldbook] context: ${(err as Error).message}`) // memory must never break the agent
      }
    }
    // an identical pack that is still in the conversation is not repeated
    if (text && messages.some((m) => m?.role === "user" && frozen.get(userKey(m)) === text)) text = ""
    const entry: Frozen = { key: userKey(messages[i]), text }
    frozen.set(entry.key, text)
    try {
      pi.appendEntry<Frozen>(FROZEN, entry)
    } catch (err) {
      if (DEBUG) console.error(`[fieldbook] frozen memory: ${(err as Error).message}`)
    }
  }

  // Runs before every model call on pi's own deep copy of the messages, so editing them in place
  // changes only this request. Returning nothing lets pi keep its system messages where they are.
  pi.on("context", async (event: any, ctx: any) => {
    const messages: any[] = event?.messages ?? []
    await freezePack(messages, ctx)
    for (const m of messages) {
      if (m?.role !== "user") continue
      const text = frozen.get(userKey(m))
      if (!text) continue
      const content = typeof m.content === "string" ? [{ type: "text", text: m.content }] : (m.content ?? [])
      m.content = [...content, { type: "text", text: `\n\n${text}` }] // some APIs join the parts
    }
  })

  pi.on("tool_call", async (event: any, ctx: any) => {
    if (!daemon) return
    const inputText = summarize(event?.input)
    if (MEMORY_ID.test(inputText) || /memory_get/.test(String(event?.toolName)))
      void daemon.call("usage_used", { session_id: sid(ctx), input: event.input }).catch(() => {})
    if (!toolRe.test(String(event?.toolName)) && !toolRe.test(inputText)) return
    try {
      const r = await daemon.call<{ text: string; ids: string[] }>("context", {
        query: `${event.toolName} ${inputText}`,
        budget_tokens: TOOL_NOTE_BUDGET,
        focus_paths: pathsIn(event.input),
        agent: "pi",
      })
      if (r.ids?.length) toolNotes.set(String(event.toolCallId), r.text)
    } catch {
      /* fail open */
    }
  })

  pi.on("tool_result", async (event: any) => {
    if (!daemon) return
    const notes: string[] = []
    const pre = toolNotes.get(String(event?.toolCallId))
    if (pre) {
      notes.push(pre)
      toolNotes.delete(String(event.toolCallId))
    }
    const raw = textOf(event?.content)
    if ((event?.isError || SOLVER_ERR.test(raw)) && (toolRe.test(String(event?.toolName)) || SOLVER_ERR.test(raw))) {
      try {
        const r = await daemon.call<{ text: string }>("match_error", { log_text: raw.slice(-20000) })
        if (r.text) notes.push(r.text)
      } catch {
        /* fail open */
      }
    }
    if (!notes.length) return
    const content = Array.isArray(event.content) ? event.content : [{ type: "text", text: raw }]
    return { content: [...content, { type: "text", text: notes.join("\n\n") }] }
  })

  pi.on("message_end", async (event: any, ctx: any) => {
    const m = event?.message
    const role = String(m?.role ?? "")
    if (role !== "user" && role !== "assistant") return
    const text = textOf(m?.content).trim()
    if (!text) return
    if (OBSERVE) buffer.push({ mid: String(m?.id ?? `${role}:${hash(text)}`), role, text })
    if (role === "assistant" && daemon && MEMORY_ID.test(text))
      void daemon.call("usage_used", { session_id: sid(ctx), text: text.slice(-8000) }).catch(() => {})
  })

  pi.on("agent_settled", async (_event: any, ctx: any) => {
    await flush(ctx, "idle")
  })

  pi.on("session_shutdown", async (_event: any, ctx: any) => {
    await Promise.race([flush(ctx, "shutdown"), new Promise((r) => setTimeout(r, 3000))])
    daemon?.stop()
    daemon = undefined // idempotent: a later session_start makes a new one
  })
}
