// KazT3 native task workflow. One run takes one task from the list to a verified candidate.
// The helper decides every transition; this file only carries its answers between steps.
// Written by `kaz.py workflow`, which fills in the three paths below. Do not edit the copy.
const { workflow, step, agent, stop, title, tags } = T3
const PYTHON = "KAZ_PYTHON"
const HELPER = "KAZ_HELPER"
const SETTINGS = "KAZ_SETTINGS"

export default workflow("kaz-task", {
  version: 1,
  payload: Schema.Struct({ task: Schema.String }),
}, Effect.fn(function* ({ task }, run) {
  // One helper call per step. The helper prints one JSON object and never keeps state itself.
  const host = (name, command, data) => step(name, { returns: Schema.Json },
    Effect.tryPromise(() => new Promise((resolve, reject) => {
      const child = process.getBuiltinModule("node:child_process").execFile(
        PYTHON, ["-X", "utf8", "-I", "-B", HELPER, command, "--settings", SETTINGS],
        { windowsHide: true, timeout: 4 * 60 * 60 * 1000, maxBuffer: 64 * 1024 * 1024 },
        (error, out) => {
          if (error) return reject(error)
          try { resolve(JSON.parse(out)) } catch (problem) { reject(problem) }
        })
      child.stdin.end(JSON.stringify(data))
    })))

  const worker = (name, spec) => agent.try(name, {
    project: spec.project, title: spec.title, model: spec.model, timeout: spec.timeout,
    runtimeMode: spec.runtimeMode, interactionMode: "default", brief: spec.brief,
  })

  let next = yield* host("prepare", "prepare", { task, run: run.id })
  if (next.hold) return yield* stop(next.hold)
  yield* title(next.title)
  yield* tags(["kazt3", task])

  // Each round is one worker turn followed by one helper decision. The helper enforces
  // the repair and start limits, so this bound is only a backstop.
  for (let round = 0; round < 40; round++) {
    const spec = next.agent
    const reply = yield* worker(spec.role + "-" + round, spec)
    if (reply.outcome !== "done") {
      return yield* stop(task + ": the " + spec.role.toUpperCase() + " worker did not finish. Open its thread, then resume or cancel.")
    }
    const command = spec.role === "build" ? "gate" : "verdict"
    next = yield* host(command + "-" + round, command, { ctx: next.ctx, reply: reply.value })
    if (next.hold) return yield* stop(next.hold)
    if (next.done) return next.done
  }
  return yield* stop(task + ": step limit reached")
}))
