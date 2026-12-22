// All worker prompts are host-built. The workflow alone schedules role transitions.
const {workflow,step,agent,stop}=T3
export default workflow("lab",{
  version:1, resumeAfter:[], payload: Schema.Struct({key:Schema.String})
},Effect.fn(function* ({key},run){
  const advance=(slot,input)=>step("gate-"+slot,{returns:Schema.Json},Effect.sync(()=>{
    const output=process.getBuiltinModule("node:child_process").execFileSync(
      "PYTHON_PATH",["-X","utf8","-I","-B","ENGINE_PATH",run.id,key,String(slot)],
      {cwd:"LAB_ROOT",input:JSON.stringify(input),encoding:"utf8",timeout:60000,windowsHide:true})
    return JSON.parse(output)
  }))
  let current=yield* advance(0,null)
  for(let slot=1;slot<=12;slot++){
    if(current.hold) return yield* stop(current.hold)
    if(current.finish) return current.finish
    const answer=yield* agent.try(current.name,{
      title:current.title,project:"WORKER_PATH",model:current.model,timeout:"100 seconds",
      workspace:{type:"worktree",branch:"lab/"+current.name,baseRef:current.seed,startFromOrigin:false},
      runtimeMode:"approval-required",interactionMode:"default",brief:current.brief
    })
    if(answer.outcome!=="done") return yield* stop("Worker interrupted. Inspect the attempt before resuming.")
    current=yield* advance(slot,answer.value)
  }
  if(current.finish) return current.finish
  return yield* stop(current.hold || "Step limit")
}))
