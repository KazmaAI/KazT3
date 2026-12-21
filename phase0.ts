// Generated paths point only at the disposable Phase 0A fixture.
const {workflow, step, ask, stop, agent} = T3
export default workflow("phase0", {
  version: 1, resumeAfter: [],
  payload: Schema.Struct({task: Schema.String, snapshot: Schema.Json})
}, Effect.fn(function* ({task, snapshot}, run) {
  const call = (op, arg = null) => Effect.sync(() => {
    const output = process.getBuiltinModule("node:child_process").execFileSync(
      "PYTHON_PATH", ["-I","-B","FIXTURE_PATH",JSON.stringify([task,run.id,op,arg])],
      {encoding:"utf8", windowsHide:true, timeout:90000})
    return JSON.parse(output)
  })
  const checked = (op,arg = null) => Effect.gen(function* () {
    const answer = yield* step(op, {returns:Schema.Json}, call(op,arg))
    if (answer.hold) return yield* stop(answer.hold)
    return answer.value
  })
  if (task === "preflight") {
    const failure = yield* step.try("failure", {returns:Schema.String}, Effect.fail("expected"))
    const expired = yield* ask("timeout",{title:"Synthetic timeout",choices:["No"],timeout:"0 millis"})
    return typeof agent.try === "function" && failure.outcome === "failed" && Option.isNone(expired) ? "ready" : "unsupported"
  }
  if (["rescope","stop","pause"].includes(task)) {
    yield* ask("barrier",{title:"Fixture launch barrier",choices:["Continue"]})
    return yield* checked("prelaunch",snapshot)
  }
  for (let i=0;i<=3;i++) {
    const candidate=yield* checked("build"+i)
    const decision=yield* step("review"+i,{returns:Schema.String},Effect.succeed(task==="fix"?"FIX":"PASS"))
    if (decision==="FIX") {
      if (i<3) continue
      yield* ask("limit",{title:"Three repairs exhausted",choices:["Hold"]})
      return yield* stop("repair-limit")
    }
    const offer=yield* checked("prepare",candidate)
    const answer=yield* ask("merge",{title:"Local simulation "+JSON.stringify(offer),choices:["Approve","Hold"]})
    if (Option.isNone(answer)||answer.value.choice!=="Approve") return yield* stop("declined")
    const response=yield* step("apply",{returns:Schema.Json},Effect.gen(function*(){
      const result=yield* call("apply",offer)
      if(task.startsWith("crash") && result.value==="integrated")yield* Effect.sleep("30 seconds")
      return result
    }))
    if(response.hold)return yield* stop(response.hold)
    return response.value
  }
}))
