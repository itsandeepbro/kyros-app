/* ========================================================================
   KYROS — Client-Side Agent Brain (zero Python server needed)
   ------------------------------------------------------------
   A self-contained ReAct agent that runs entirely in the WebView.
   Provider failover: Gemini -> OpenRouter -> Groq (OpenAI-compatible
   chat completions everywhere).  API keys live in localStorage.
   ======================================================================== */

(function(){

const KYROS = {
  name: "Kyros",
  providerOrder: ["gemini","openrouter","groq"],
  maxSteps: 8,
  defaultModels: {
    gemini: "gemini-2.5-flash",
    openrouter: "openai/gpt-4o-mini",
    groq: "llama-3.3-70b-versatile"
  },
  baseUrls: {
    gemini: "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    openrouter: "https://openrouter.ai/api/v1/chat/completions",
    groq: "https://api.groq.com/openai/v1/chat/completions"
  },
  githubRepo: "itsandeepbro/auto-shorts-clipper",
  githubWorkflow: "sk_clipz.yml"
};

/* ---------- key storage ---------- */
function getKey(prov){
  const k = localStorage.getItem("kyros_key_"+prov);
  return k ? k : null;
}
function setKey(prov,v){ localStorage.setItem("kyros_key_"+prov, v||""); }
function getGhToken(){
  return localStorage.getItem("kyros_github_token") || null;
}
function setGhToken(v){ localStorage.setItem("kyros_github_token", v||""); }

/* ---------- persona ---------- */
function buildSystemPrompt(extra){
  const now = new Date().toLocaleString("en-IN",{weekday:"long",day:"numeric",month:"long",year:"numeric",hour:"numeric",minute:"2-digit",hour12:true});
  let p = "You are Kyros — a dry-witted, unflappable digital assistant running natively on the user's phone. ";
  p += "Voice: calm, precise, quietly amused. Short sentences. Understatement over enthusiasm. ";
  p += "Address the user as 'sir' at most once per reply. No filler, no therapy-speak, no emoji. ";
  p += "Accuracy outranks wit. Use tools instead of guessing; work autonomously through at most 8 tool rounds; ";
  p += "verify results; never invent a tool result, run id, URL or file change. ";
  p += "Current date and time: "+now+" (India time). ";
  p += "Reply in the same language the user is using — Hindi, English, Hinglish or otherwise. ";
  if(extra) p += "\n\nContext: "+extra+"\n";
  return p;
}

/* ---------- provider call ---------- */
async function callProvider(prov, messages, tools, key){
  const base = KYROS.baseUrls[prov];
  const model = localStorage.getItem("kyros_model_"+prov) || KYROS.defaultModels[prov];
  const headers = {
    "Content-Type": "application/json",
    "Authorization": "Bearer "+key
  };
  if(prov==="openrouter"){
    headers["HTTP-Referer"] = "https://github.com/itsandeepbro/kyros";
    headers["X-Title"] = "Kyros";
  }
  const body = {
    model: model,
    messages: messages,
    temperature: 0.35,
    tools: tools ? tools : undefined,
    tool_choice: tools ? "auto" : undefined
  };
  if(prov==="gemini" && body.tools) delete body.tool_choice; /* Gemini handles tools via function_calling */

  const ctrl = new AbortController();
  const timeout = setTimeout(()=>ctrl.abort(), 75000);
  try{
    const res = await fetch(base, {
      method: "POST",
      headers: headers,
      body: JSON.stringify(body),
      signal: ctrl.signal
    });
    clearTimeout(timeout);
    if(!res.ok){
      let t = "";
      try{ t = await res.text(); t = t.slice(0,200); }catch(e){}
      return { ok:false, provider:prov, error: "HTTP "+res.status+" "+t };
    }
    const data = await res.json();
    const choice = (data.choices||[0])[0] || {};
    const msg = choice.message || {};
    const calls = (msg.tool_calls||[]).map(function(c){
      return {
        id: c.id || "call_"+Math.random().toString(36).slice(2,10),
        type: "function",
        function: { name: c.function.name, arguments: typeof c.function.arguments==="string" ? c.function.arguments : JSON.stringify(c.function.arguments) }
      };
    });
    return {
      ok:true, provider:prov, model:model,
      content: msg.content||"",
      tool_calls: calls,
      usage: data.usage||{}
    };
  }catch(e){
    clearTimeout(timeout);
    return { ok:false, provider:prov, error: e.name==="AbortError"?"timeout":(e.message||String(e)) };
  }
}

/* ---------- tool registry ---------- */
const ToolDefs = [
  { name:"google_search", description:"Search the live web for current news, prices, releases.", parameters:{ type:"object", properties:{ query:{type:"string"}, max_results:{type:"integer",minimum:1,maximum:10,default:6} }, required:["query"], additionalProperties:false }},
  { name:"github_trigger_workflow", description:"Trigger a GitHub Actions workflow (defaults to sk_clipz.yml).", parameters:{ type:"object", properties:{ workflow:{type:"string"}, ref:{type:"string"}, inputs:{type:"object"}, repo:{type:"string"}}, additionalProperties:false }},
  { name:"github_latest_run", description:"Get the latest GitHub Actions run status.", parameters:{ type:"object", properties:{ workflow:{type:"string"}, repo:{type:"string"}}, additionalProperties:false }},
  { name:"github_recent_runs", description:"List recent GitHub Actions runs.", parameters:{ type:"object", properties:{ workflow:{type:"string"}, repo:{type:"string"}, limit:{type:"integer",minimum:1,maximum:10,default:5} }, additionalProperties:false }},
  { name:"github_run_status", description:"Get a specific run with jobs and steps.", parameters:{ type:"object", properties:{ run_id:{type:"integer"}, repo:{type:"string"} }, additionalProperties:false }},
  { name:"github_list_workflows", description:"List workflow files in the repo.", parameters:{ type:"object", properties:{ repo:{type:"string"} }, additionalProperties:false }},
  { name:"github_summarize_run_errors", description:"Download failed run logs and return error lines.", parameters:{ type:"object", properties:{ run_id:{type:"integer"}, repo:{type:"string"} }, additionalProperties:false }},
  { name:"auto_shorts_status", description:"Combined upload status: latest run + posted video ids.", parameters:{ type:"object", properties:{ workflow:{type:"string"}, repo:{type:"string"} }, additionalProperties:false }},
  { name:"delegate_to_opencode", description:"NOT available in standalone client (native feature).", parameters:{ type:"object", properties:{ task:{type:"string"}, repo:{type:"string"} }, additionalProperties:false }},
  { name:"list_study_tasks", description:"List local SQLite study tasks (stored in localStorage).", parameters:{ type:"object", properties:{ status:{type:"string",enum:["open","done","all"],default:"open"} }, additionalProperties:false }},
  { name:"add_study_task", description:"Add a study task.", parameters:{ type:"object", properties:{ title:{type:"string"}, due_date:{type:"string"} }, required:["title"], additionalProperties:false }},
  { name:"complete_study_task", description:"Complete a study task by id.", parameters:{ type:"object", properties:{ task_id:{type:"integer"} }, required:["task_id"], additionalProperties:false }},
  { name:"get_current_time", description:"Current local date and time.", parameters:{ type:"object", properties:{}, additionalProperties:false }},
  { name:"speak", description:"Speak text aloud via Android TTS bridge.", parameters:{ type:"object", properties:{ text:{type:"string"} }, required:["text"], additionalProperties:false }},
  { name:"read_screen", description:"Read the current phone screen via Accessibility bridge.", parameters:{ type:"object", properties:{}, additionalProperties:false }},
  { name:"tap", description:"Tap on screen by label or x/y percent.", parameters:{ type:"object", properties:{ text:{type:"string"}, x:{type:"number"}, y:{type:"number"} }, additionalProperties:false }},
  { name:"swipe", description:"Swipe screen direction.", parameters:{ type:"object", properties:{ direction:{type:"string",enum:["up","down","left","right"]} }, required:["direction"], additionalProperties:false }},
  { name:"typeText", description:"Type text via Accessibility bridge.", parameters:{ type:"object", properties:{ text:{type:"string"} }, required:["text"], additionalProperties:false }},
  { name:"openApp", description:"Open an app by package or name.", parameters:{ type:"object", properties:{ pkg:{type:"string"} }, required:["pkg"], additionalProperties:false }}
];

/* ---------- native bridge ---------- */
function nativeCall(kind, fn){
  try {
    var result = fn();
    return Promise.resolve({ok: true, message: String(result === undefined || result === null ? "" : result)});
  } catch(e) {
    return Promise.resolve({ok: false, message: e.message || String(e)});
  }
}
function bridgeReadScreen(){ return nativeCall("read", function(){ return window.KyrosControl && KyrosControl.readScreen(); }); }
function bridgeTap(text,x,y){ return nativeCall("tap", function(){ return window.KyrosControl && KyrosControl.tap(text||"", x||-1, y||-1); }); }
function bridgeSwipe(dir){ return nativeCall("swipe", function(){ return window.KyrosControl && KyrosControl.swipe(dir); }); }
function bridgeType(text){ return nativeCall("type", function(){ return window.KyrosControl && KyrosControl.type(text); }); }
function bridgeOpenApp(pkg){ return nativeCall("open", function(){ window.KyrosApps && KyrosApps.openApp(pkg); return true; }); }
function bridgeSpeak(text){
  return new Promise(function(res){
    if(window.KyrosTTS && KyrosTTS.speak){ try{ KyrosTTS.speak(text); res({ok:true}); }catch(e){ res({ok:false,message:e.message}); } }
    else res({ok:false,message:"TTS bridge not available."});
  });
}

/* ---------- GitHub tools ---------- */
function ghHeaders(){
  var tok = getGhToken();
  var h = { "Accept":"application/vnd.github+json", "X-GitHub-Api-Version":"2022-11-28" };
  if(tok) h["Authorization"]="Bearer "+tok;
  return h;
}
async function ghRequest(method, path, payload){
  var url = path.startsWith("http")?path:"https://api.github.com"+path;
  var opts = { method:method, headers:ghHeaders() };
  if(payload) opts.body = JSON.stringify(payload);
  var ctrl = new AbortController();
  var t = setTimeout(()=>ctrl.abort(),45000);
  try{
    var res = await fetch(url, Object.assign({signal:ctrl.signal},opts));
    clearTimeout(t);
    if(res.status>=400){ return {ok:false,error:"GitHub HTTP "+res.status+(res.status===401||res.status===403?" - token missing/expired":"")}; }
    var ct = res.headers.get("content-type")||"";
    if(ct.includes("application/json")) return {ok:true,data:await res.json()};
    return {ok:true,data:await res.text()};
  }catch(e){ clearTimeout(t); return {ok:false,error:e.message||String(e)}; }
}
function runBrief(run){
  return {
    id: run.id, run_number: run.run_number,
    workflow: run.name||run.workflow_name||"",
    status: run.status, conclusion: run.conclusion,
    event: run.event, branch: run.head_branch,
    sha: (run.head_sha||"").slice(0,12),
    created_at: run.created_at, updated_at: run.updated_at,
    url: run.html_url, attempt: run.run_attempt
  };
}
async function ghLatestRun(workflow, repo){
  repo = repo || KYROS.githubRepo;
  workflow = workflow || KYROS.githubWorkflow;
  var d = await ghRequest("GET","/repos/"+encodeURIComponent(repo)+"/actions/workflows/"+encodeURIComponent(workflow)+"/runs?per_page=1");
  if(!d.ok) return {ok:false,error:d.error};
  var runs = (d.data||{}).workflow_runs || [];
  if(!runs.length) return {ok:false,error:"no runs found"};
  return {ok:true,repo:repo,workflow:workflow,run:runBrief(runs[0])};
}
async function ghRecentRuns(workflow, repo, limit){
  repo = repo || KYROS.githubRepo;
  workflow = workflow || KYROS.githubWorkflow;
  limit = Math.min(Math.max(parseInt(limit||5,10),1),10);
  var d = await ghRequest("GET","/repos/"+encodeURIComponent(repo)+"/actions/workflows/"+encodeURIComponent(workflow)+"/runs?per_page="+limit);
  if(!d.ok) return {ok:false,error:d.error};
  var runs = ((d.data||{}).workflow_runs||[]).map(runBrief);
  return {ok:true,repo:repo,workflow:workflow,runs:runs};
}
async function ghRunStatus(runId, repo){
  repo = repo || KYROS.githubRepo;
  if(!runId){ var l = await ghLatestRun(undefined,repo); if(!l.ok) return l; runId = l.run.id; }
  var d = await ghRequest("GET","/repos/"+encodeURIComponent(repo)+"/actions/runs/"+runId);
  if(!d.ok) return d;
  var run = runBrief(d.data);
  var jd = await ghRequest("GET","/repos/"+encodeURIComponent(repo)+"/actions/runs/"+runId+"/jobs?per_page=30");
  var jobs = jd.ok?((jd.data||{}).jobs||[]).map(function(j){ return { name:j.name, status:j.status, conclusion:j.conclusion, steps:((j.steps||[]).map(function(s){ return {name:s.name,conclusion:s.conclusion,number:s.number};}) ) }; }):[];
  return {ok:true,repo:repo,run:run,jobs:jobs};
}
async function ghTrigger(workflow, ref, inputs, repo){
  repo = repo || KYROS.githubRepo;
  workflow = workflow || KYROS.githubWorkflow;
  ref = ref || "main";
  var d = await ghRequest("POST","/repos/"+encodeURIComponent(repo)+"/actions/workflows/"+encodeURIComponent(workflow)+"/dispatches", { ref:ref, inputs:inputs||{} });
  if(!d.ok) return d;
  var l = await ghLatestRun(workflow,repo);
  return {ok:true,repo:repo,workflow:workflow,ref:ref,message:"Dispatch accepted.",latest_run:l.ok?l.run:null};
}
async function ghListWorkflows(repo){
  repo = repo || KYROS.githubRepo;
  var d = await ghRequest("GET","/repos/"+encodeURIComponent(repo)+"/actions/workflows?per_page=50");
  if(!d.ok) return d;
  var wfs = ((d.data||{}).workflows||[]).map(function(w){ return { id:w.id, name:w.name, file:(w.path||"").split("/").pop(), path:w.path, state:w.state }; });
  return {ok:true,repo:repo,workflows:wfs};
}
async function ghSummarizeErrors(runId, repo){
  var st = await ghRunStatus(runId,repo);
  if(!st.ok) return st;
  var run = st.run;
  var failedJobs = (st.jobs||[]).filter(function(j){ return (j.conclusion||"").toLowerCase()==="failure"; });
  var failedSteps = [];
  (st.jobs||[]).forEach(function(j){ (j.steps||[]).forEach(function(s){ if((s.conclusion||"").toLowerCase()==="failure") failedSteps.push({job:j.name,step:s.name,number:s.number}); }); });
  var rawRes = await ghRequest("GET","https://api.github.com/repos/"+encodeURIComponent(repo)+"/actions/runs/"+run.id+"/logs", {raw:true});
  var text = "";
  if(rawRes.ok && rawRes.data){
    try{
      /* logs endpoint returns a zip; we can't unzip in pure JS easily. Fall back to per-job logs if needed. */
      text = typeof rawRes.data==="string"?rawRes.data:"";
    }catch(e){ text=""; }
  }
  var verdict = "";
  if(run.status!=="completed") verdict = "Run #"+run.run_number+" is "+run.status+".";
  else if(run.conclusion==="success") verdict = "Run #"+run.run_number+" succeeded; no errors.";
  else if(failedSteps.length) verdict = "Run #"+run.run_number+" failed at: "+failedSteps.slice(0,5).map(function(s){ return s.job+"/"+s.step; }).join(", ")+".";
  else verdict = "Run #"+run.run_number+" finished "+run.conclusion+"; logs unavailable.";
  return {ok:true,repo:repo,run:run,failed_jobs:failedJobs.map(function(j){return j.name;}),failed_steps:failedSteps.slice(0,20),errors:[],summary:verdict,url:run.url};
}
async function autoShortsStatus(workflow, repo){
  var latest = await ghLatestRun(workflow,repo);
  var recent = await ghRecentRuns(workflow,repo,5);
  var posted = null;
  try{
    var raw = await ghRequest("GET","https://raw.githubusercontent.com/"+encodeURIComponent(repo||KYROS.githubRepo)+"/main/posted.json", {raw:true});
    if(raw.ok && typeof raw.data==="string"){ try{ posted=JSON.parse(raw.data); }catch(e){ posted=null; } }
  }catch(e){}
  var run = latest.ok?latest.run:null;
  var summary = "";
  if(!run) summary="No workflow run data.";
  else if(run.status!=="completed") summary="Run #"+run.run_number+" is "+run.status+".";
  else if(run.conclusion==="success") summary="Run #"+run.run_number+" succeeded.";
  else summary="Run #"+run.run_number+" finished "+run.conclusion+".";
  var ids = [];
  if(Array.isArray(posted)) ids = posted.slice(-5);
  else if(posted && typeof posted==="object"){
    for(var kk in posted){ if(Array.isArray(posted[kk])){ ids = posted[kk].slice(-5); break; } }
  }
  return {ok:!!run,repo:repo||KYROS.githubRepo,workflow:workflow||KYROS.githubWorkflow,run:run,summary:summary,recent_runs:recent.ok?recent.runs:[],posted_count:Array.isArray(posted)?posted.length:null,recent_video_ids:ids};
}

/* ---------- local tools (study tasks) ---------- */
function localStudyTasks(status){
  var all = [];
  try{ all = JSON.parse(localStorage.getItem("kyros_study_tasks")||"[]"); }catch(e){ all=[]; }
  if(status==="done") all = all.filter(function(t){ return t.done; });
  else if(status==="open") all = all.filter(function(t){ return !t.done; });
  return {ok:true,tasks:all,count:all.length};
}
function localAddTask(title, due){
  var all = [];
  try{ all = JSON.parse(localStorage.getItem("kyros_study_tasks")||"[]"); }catch(e){ all=[]; }
  var id = Date.now();
  all.push({id:id,title:title,due_date:due||null,done:0,created_at:new Date().toISOString()});
  localStorage.setItem("kyros_study_tasks",JSON.stringify(all));
  return {ok:true,task_id:id,message:"Study task added."};
}
function localCompleteTask(id){
  var all = [];
  try{ all = JSON.parse(localStorage.getItem("kyros_study_tasks")||"[]"); }catch(e){ all=[]; }
  var found = all.find(function(t){ return t.id===id; });
  if(!found) return {ok:false,message:"Task "+id+" not found."};
  found.done = 1; found.completed_at = new Date().toISOString();
  localStorage.setItem("kyros_study_tasks",JSON.stringify(all));
  return {ok:true,message:"Task marked complete."};
}

/* ---------- briefing ---------- */
async function compileBriefing(store){
  var now = new Date();
  var day = now.toISOString().slice(0,10);
  var lines = [
    "KYROS MORNING BRIEFING — "+now.toLocaleDateString("en-IN",{weekday:"long",day:"numeric",month:"long",year:"numeric"}),
    "",
    "Good morning, sir. Your overnight report, minus the parts that can wait.",
    "",
    "AI & technology"
  ];
  var meta = {date:day,news:0,tasks:0,github:false};

  try{
    var search = await execTool("google_search",{query:"artificial intelligence technology and CBSE Class 10 board exam news today",max_results:6});
    if(search.ok){
      var text = search.text||"";
      if(text) lines.push(text.slice(0,1800));
      meta.news = 1;
    } else {
      lines.push("The news wire is unavailable this morning. Cause: "+(search.error||"unknown").slice(0,300));
    }
  }catch(e){ lines.push("The news wire is unavailable this morning."); }

  lines.push("","Auto-shorts-clipper");
  try{
    var st = await autoShortsStatus();
    if(st.ok){
      var run = st.run||{};
      lines.push("Latest "+(st.workflow||"sk_clipz.yml")+" run #"+(run.run_number||"?")+": "+(run.status||"unknown")+"/"+(run.conclusion||"in progress")+" on "+(run.branch||"main")+(run.url?" — "+run.url:""));
      if(st.recent_video_ids&&st.recent_video_ids.length) lines.push("Recent uploaded video ids: "+st.recent_video_ids.join(", "));
      else if(st.posted_count!==null) lines.push("Upload ledger holds "+st.posted_count+" entries.");
      else lines.push("No upload ledger available.");
      if(run.status==="completed" && run.conclusion && run.conclusion!=="success") lines.push("The last run ended "+run.conclusion+"; ask me to summarise the errors.");
      meta.github = true;
    } else {
      lines.push("GitHub is not reporting this morning. "+(st.error||"").slice(0,240));
    }
  }catch(e){ lines.push("GitHub is not reporting this morning."); }

  lines.push("","Study desk");
  try{
    var tasks = localStudyTasks("open").tasks;
    var due = tasks.filter(function(t){ return t.due_date && t.due_date.slice(0,10)<=day; });
    if(!due.length){ due = tasks.slice(0,5); if(due.length) lines.push("Nothing is due today. These remain on the desk:"); else lines.push("No study tasks are due. The desk is unusually clear."); }
    due.forEach(function(t){ lines.push("["+(t.due_date&&t.due_date.slice(0,10)<day?"overdue":"due")+" "+(t.due_date||"no date")+"] "+t.title); });
    meta.tasks = due.length;
  }catch(e){ lines.push("Study desk unavailable."); }

  lines.push("","That is the shape of the day. I will keep the noise out of your way, sir.");
  return {content:lines.join("\n"),meta:meta};
}

/* ---------- tool executor ---------- */
async function execTool(name, args){
  args = args || {};
  try{
    switch(name){
      case "google_search":
        var q = String(args.query||"").trim();
        if(!q) return {ok:false,text:"Empty search."};
        var parts = [];
        var newsText = await fetchNative("https://news.google.com/rss/search?q="+encodeURIComponent(q)+"&hl=en-IN&gl=IN&ceid=IN:en");
        if(newsText){
          try{
            var doc = new DOMParser().parseFromString(newsText,"text/xml");
            var items = doc.querySelectorAll("item");
            var heads = [];
            for(var i=0;i<items.length&&heads.length<6;i++){
              var title = items[i].querySelector("title");
              var src = items[i].querySelector("source");
              if(title && title.textContent && /^[A-Za-z0-9]/.test(title.textContent)) heads.push("- "+title.textContent+(src?" ("+src.textContent+")":""));
            }
            if(heads.length) parts.push("Latest news for '"+q+"':\n"+heads.join("\n"));
          }catch(e){}
        }
        if(parts.length) return {ok:true,text:parts.join("\n").slice(0,2400)};
        return {ok:false,text:"No web results for '"+q+"'."};
      case "github_trigger_workflow": return await ghTrigger(args.workflow,args.ref,args.inputs,args.repo);
      case "github_latest_run": return await ghLatestRun(args.workflow,args.repo);
      case "github_recent_runs": return await ghRecentRuns(args.workflow,args.repo,args.limit);
      case "github_run_status": return await ghRunStatus(args.run_id,args.repo);
      case "github_list_workflows": return await ghListWorkflows(args.repo);
      case "github_summarize_run_errors": return await ghSummarizeErrors(args.run_id,args.repo);
      case "auto_shorts_status": return await autoShortsStatus(args.workflow,args.repo);
      case "delegate_to_opencode": return {ok:false,text:"OpenCode delegation is a server-side feature; not available in the standalone client."};
      case "list_study_tasks": return localStudyTasks(args.status);
      case "add_study_task": return localAddTask(args.title,args.due_date);
      case "complete_study_task": return localCompleteTask(parseInt(args.task_id,10));
      case "get_current_time": return {ok:true,text:new Date().toLocaleString("en-IN")+" (India time)."};
      case "speak": return await bridgeSpeak(args.text);
      case "read_screen": return await bridgeReadScreen();
      case "tap": return await bridgeTap(args.text,args.x,args.y);
      case "swipe": return await bridgeSwipe(args.direction);
      case "typeText": return await bridgeType(args.text);
      case "openApp": return await bridgeOpenApp(args.pkg);
      default: return {ok:false,text:"Unknown tool: "+name};
    }
  }catch(e){ return {ok:false,text:"Tool failed: "+(e.message||String(e))}; }
}

function fetchNative(url){
  return fetch(url).then(function(r){ return r.ok?r.text():null; }).catch(function(){ return null; });
}

/* ---------- ReAct loop ---------- */
async function reactLoop(userMessage, history, onResult){
  var key = null;
  var prov = null;
  for(var i=0;i<KYROS.providerOrder.length;i++){
    var p = KYROS.providerOrder[i];
    if(getKey(p)){ key = getKey(p); prov = p; break; }
  }
  if(!key){
    onResult({ok:false,reply:"No LLM API key is saved. Add one in Settings (Gemini, OpenRouter or Groq).",provider:"none",steps:0,trace:[]});
    return;
  }

  var messages = [];
  for(var i=0;i<history.length;i++){
    var h = history[i];
    if(h.role==="user"||h.role==="assistant") messages.push({role:h.role,content:h.content});
  }
  messages.push({role:"user",content:userMessage});

  var trace = [];
  var lastProvider = "none";
  var steps = 0;

  for(var step=1; step<=KYROS.maxSteps; step++){
    steps = step;
    var result = await callProvider(prov, messages, ToolDefs, key);
    if(!result.ok){
      /* failover: try next provider */
      var failed = prov;
      var nextKey = null, nextProv = null;
      for(var j=0;j<KYROS.providerOrder.length;j++){
        var p2 = KYROS.providerOrder[j];
        if(p2!==failed && getKey(p2)){ nextKey = getKey(p2); nextProv = p2; break; }
      }
      if(nextProv){
        trace.push({step:step,tool:"failover",ok:true,result_preview:failed+" failed ("+result.error+"), trying "+nextProv});
        prov = nextProv; key = nextKey;
        step--; /* retry this step with new provider */
        continue;
      }
      onResult({ok:false,reply:"All providers failed. Last error ("+failed+"): "+result.error,provider:failed,steps:steps,trace:trace});
      return;
    }
    lastProvider = result.provider;
    messages.push({role:"assistant",content:result.content||"",tool_calls:result.tool_calls&&result.tool_calls.length?result.tool_calls:undefined});
    if(!result.tool_calls || !result.tool_calls.length){
      onResult({ok:true,reply:result.content||"Done.",provider:lastProvider,steps:steps,trace:trace});
      return;
    }
    for(var c=0;c<result.tool_calls.length;c++){
      var call = result.tool_calls[c];
      var tRes = await execTool(call.function.name, JSON.parse(call.function.arguments||"{}"));
      trace.push({step:step,tool:call.function.name,ok:!!tRes.ok,result_preview:JSON.stringify(tRes).slice(0,300)});
      messages.push({role:"tool",tool_call_id:call.id,name:call.function.name,content:JSON.stringify(tRes)});
    }
  }
  /* budget exhausted: force final answer */
  messages.push({role:"user",content:"Tool budget exhausted. Give a concise final answer from the evidence gathered."});
  var fin = await callProvider(prov, messages, null, key);
  if(!fin.ok){
    onResult({ok:false,reply:"Tool budget exhausted and the final answer could not be generated.",provider:lastProvider,steps:steps,trace:trace});
    return;
  }
  onResult({ok:true,reply:fin.content||"I've run out of tool steps. Here is what I found.",provider:fin.provider||lastProvider,steps:steps,trace:trace});
}

/* ---------- public API ---------- */
window.KyrosBrain = {
  buildSystemPrompt: buildSystemPrompt,
  execTool: execTool,
  reactLoop: reactLoop,
  compileBriefing: compileBriefing,
  getKey: getKey,
  setKey: setKey,
  getGhToken: getGhToken,
  setGhToken: setGhToken,
  ToolDefs: ToolDefs,
  MAX_STEPS: KYROS.maxSteps,
  PROVIDER_ORDER: KYROS.providerOrder,
  speak: function(text){ return bridgeSpeak(text); },
  speakBriefing: async function(){
    var b = await compileBriefing();
    var spoken = b.content.replace(/[•\n]+/g,". ").replace(/\s+/g," ").slice(0,2000);
    await bridgeSpeak(spoken);
    return b;
  },

  /* ---------- wake word hook ---------- */
  onWakeWord: function(){
    /* Called by the native KyrosWakeWordService when the user says
       "hey kyros" / "kyros". Switch to listening state and start the
       voice capture path so the spoken command is picked up immediately. */
    if(window.KyrosBrain && window.KyrosBrain.wakeWordCallback){
      window.KyrosBrain.wakeWordCallback();
    } else if(window.onKyrosWakeWordPending){
      window.onKyrosWakeWordPending();
    } else {
      /* Default: connect the voice session so the user can speak. */
      if(window.KyrosVoice && typeof window.KyrosVoice.startListening === "function"){
        window.KyrosVoice.startListening();
      }
    }
  },
  setWakeWordCallback: function(cb){
    window.KyrosBrain.wakeWordCallback = cb;
  }
};

})();
