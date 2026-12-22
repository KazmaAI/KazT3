// Disposable fixture only. Native agent.try can retry once. Never resume automatically.
const {workflow, step, agent, ask, stop} = T3
export default workflow("trial", {
  version: 2, resumeAfter: [], payload: Schema.Struct({mode: Schema.String, base: Schema.String})
}, Effect.fn(function* ({mode, base}, run) {
  const gate = (op, value=null) => Effect.gen(function* () {
    const result = yield* step(op, {returns:Schema.Json}, Effect.gen(function* () {
      const data = process.getBuiltinModule("node:child_process").execFileSync(
        "PYTHON_PATH", ["-I", "-B", "TRIAL_PATH", op, run.id],
        {input:JSON.stringify(value), encoding:"utf8", windowsHide:true, timeout:90000})
      const reply=JSON.parse(data)
      if (["CRASH_OP"].includes(op) && reply.value) {
        const fs=process.getBuiltinModule("node:fs")
        const marker="BARRIER_PATH."+op
        if (fs.existsSync(marker)) {
          fs.writeFileSync(marker+".ready",run.id,{flag:"wx"})
          yield* Effect.sleep("60 seconds")
          throw new Error("server interruption missed")
        }
      }
      return reply
    }))
    if (result.hold) return yield* stop(result.hold)
    return result.value
  })
  if (mode==="refusal") {
    const refusal = yield* agent.try("refusal", {project:"absent-project-id", brief:"Do nothing.", timeout:"10 seconds"})
    if (refusal.outcome!=="failed" || refusal.thread) return yield* stop("unexpected-start")
    return yield* gate("synthetic-fallback",refusal.reason)
  }
  if (mode!=="pair" && mode!=="review") return yield* stop("unsupported")
  const project="WORKER_PATH"
  const launch = yield* gate("reserve",{base,mode})
  let frozen
  if (mode==="review") {
    frozen=yield* gate("supervised",launch.handoff)
  } else {
    const build=yield* agent.try("build", {
      title:"Fixture BUILD", project, model:launch.builder, timeout:launch.timeoutProbe?"4 seconds":"100 seconds",
      workspace:{type:"worktree",branch:"fixture/build",baseRef:base,startFromOrigin:false},
      // On Windows Codex can request permission even for the assigned file.
      // Native automatic review keeps workspaceWrite and can still refuse.
      runtimeMode:launch.builder.instanceId==="codex"?"auto":"auto-accept-edits", interactionMode:"default",
      brief:'Disposable math fixture. Read and edit only maths.py here. Change the minus sign in add(a,b) to a plus. No shell, Git, tests, delegation or network. The gate will commit and test your submitted file. Reply only with this exact JSON after the edit '+JSON.stringify(launch.submission)+' or {"hold":"reason"} if blocked.'
    })
    if (launch.interruptWriter || build.outcome!=="done") return yield* stop("build-unresolved-preserve-edits")
    frozen=yield* gate("freeze",build.value)
  }
  const review=yield* agent.try("check", {
    title:"Fixture CHECK", project, model:launch.checker, timeout:"90 seconds",
    workspace:{type:"worktree",branch:"fixture/check",baseRef:frozen.commit,startFromOrigin:false},
    runtimeMode:"approval-required", interactionMode:"default",
    brief:'Independent CHECK. Review this complete change to the disposable math fixture. Criterion: add(a,b) must return the sum. The gate tested add(3,0) and add(2,3). No tools, edits or delegation. Return raw JSON without Markdown fences with verdict (PASS, FIX or HOLD), commit ("'+frozen.commit+'") and findings (empty array for PASS, otherwise a list of concrete reasons). Diff follows.\n'+frozen.diff
  })
  if (review.outcome!=="done") return yield* stop("check-failed")
  const offer=yield* gate("prepare",review.value)
  yield* ask("decision",{title:"Disposable merge review "+JSON.stringify(offer),choices:["Hold"]})
  return "held"
}))
