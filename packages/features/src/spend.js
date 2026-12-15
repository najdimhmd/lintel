const money = value => value == null ? "Unpriced" : value.toLocaleString("en-US",
  {style:"currency",currency:"USD",minimumFractionDigits:2,maximumFractionDigits:4});
const day = time => new Date(time * 1000).toLocaleDateString();
const sum = (rows, field = "cost") => rows.reduce((n, row) => n + (row[field] ?? 0), 0);
const thresholdKey = workspace => "lintel.dailyWarning:" + workspace;
const threshold = workspace => Number(localStorage.getItem(thresholdKey(workspace)));

function projection(state, options) {
  const tasks = state.messages.filter(m => m.role === "user");
  function average(model) {
    const recent = tasks.filter(m => m.options?.model === model && m.result?.cost_usd != null &&
      m.result.cost_complete !== false).slice(-10);
    return recent.length ? recent.reduce((n,m)=>n+m.result.cost_usd,0)/recent.length : null;
  }
  const queued = tasks.filter(m=>m.status==="queued").map(m=>m.preflight_usd ?? average(m.options?.model));
  const next = average(options.model);
  return {next, batch: [...queued,next].reduce((n,v)=>n+(v??0),0), unknown:[...queued,next].includes(null)};
}

export async function checkSpend(state, options, load) {
  const limit = threshold(state.workspace);
  if (!limit && !options.budget) return true;
  const {batch,unknown} = projection(state, options);
  const warnings=[];
  if (options.budget && batch > options.budget && state.queue.length)
    warnings.push(`Queued batch estimate ${money(batch)} exceeds the selected per-run budget ${money(options.budget)}.`);
  if (limit) {
    const {rows}=await load();
    const spent=sum(rows.filter(r=>day(r.time)===day(Date.now()/1000)));
    if (spent+batch>=limit)
      warnings.push(`${money(Math.max(0,limit-spent))} left before today’s repository warning. Estimated batch: ${money(batch)}.`);
  }
  if (!warnings.length) return true;
  const dialog=document.createElement("dialog");
  dialog.className="runtime-sheet";
  const text=document.createElement("p");
  text.textContent=warnings.join(" ")+(unknown?" Some tasks have no estimate.":"");
  dialog.append(text);
  for(const [label,value] of [["Go back","cancel"],["Send anyway","send"]]){
    const button=document.createElement("button");
    button.textContent=label;button.onclick=()=>dialog.close(value);dialog.append(button);
  }
  document.body.append(dialog);
  return new Promise(resolve=>{
    dialog.onclose=()=>{dialog.remove();resolve(dialog.returnValue==="send");};
    dialog.showModal();
  });
}

export function showSpend(el,state,options,data){
  const {rows,quotas,runs,repository}=data;
  const dialog=el("dialog",null,"runtime-sheet spend-sheet");
  const close=el("button","Close");close.onclick=()=>dialog.close();
  const header=el("div",null,"spend-header");
  header.append(el("h2","Spend · "+repository),close);
  dialog.append(header,el("p","API-equivalent estimates for this workspace. Not an invoice."));
  const today=rows.filter(r=>day(r.time)===day(Date.now()/1000));
  const turns=rows.filter(r=>r.kind==="model_call"&&r.model===options.model&&r.cost!=null).slice(-20);
  const average=turns.length?sum(turns)/turns.length:null;
  const daily=el("input");daily.type="number";daily.min="0";daily.step="any";
  daily.placeholder="Off";daily.value=threshold(state.workspace)||"";
  const label=el("label","Daily warning (USD) ");label.append(daily);
  const save=el("button","Save warning");
  const summary=el("p");summary.role="status";
  function update(){
    const limit=threshold(state.workspace);
    const remaining=limit?Math.max(0,limit-sum(today)):options.budget;
    const count=average&&remaining!=null?Math.floor(remaining/average):null;
    summary.replaceChildren(el("strong",`Today: ${money(sum(today))}${limit?` of ${money(limit)}${sum(today)>=limit?" · Warning reached":""}`:""}`),el("br"),
      count!=null?`About ${count} turn${count===1?"":"s"} ${limit?"before daily warning":"per run budget"} at ${money(average)}/turn (${turns.length} recent).`:"Remaining turns unavailable without a budget and priced turns.");
  }
  save.onclick=()=>{
    if(!daily.reportValidity())return;
    localStorage.setItem(thresholdKey(state.workspace),daily.value);update();
  };
  update();
  const controls=el("div",null,"spend-header");controls.append(label,save);
  dialog.append(controls,summary,el("p",`${rows.filter(r=>r.cost==null).length} unpriced · ${rows.filter(r=>r.cost===0).length} free · ${rows.filter(r=>r.cost>0).length} paid entries`));
  const rated=rows.filter(r=>r.input!=null);
  dialog.append(el("p",rated.length?`Ordinary input ${money(sum(rated,"input"))} · Cached reads ${money(sum(rated,"cached"))} · Saved ${money(sum(rated,"savings"))} on rated calls`:"Input pricing unavailable"));
  const q=quotas[options.provider];
  const local=t=>new Date(t*1000).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"});
  dialog.append(el("p",`${options.provider} · `+(q?`Quota reset ${local(q.reset)} · Last reading ${local(q.time)} (local time)`:"No quota reading reported")));
  const days=Array.from({length:7},(_,i)=>{const d=new Date();d.setDate(d.getDate()-6+i);return day(d.getTime()/1000);});
  dialog.append(el("h3","Last seven days by model"));
  const week=rows.filter(r=>days.includes(day(r.time)));
  if(week.some(r=>r.cost==null))dialog.append(el("p","A + marks days with additional unpriced usage."));
  if(!week.length)dialog.append(el("p","No recorded spend this week."));
  for(const model of new Set(week.map(r=>r.model))){
    const series=days.map(date=>week.filter(r=>r.model===model&&day(r.time)===date));
    const peak=Math.max(.000001,...series.map(group=>sum(group)));
    dialog.append(el("strong",model));
    for(const [i,group] of series.entries()){
      const line=el("div",null,"spend-bar");
      const bar=el("progress");bar.max=peak;bar.value=sum(group);
      bar.setAttribute("aria-label",days[i]+" "+model);
      line.append(el("span",days[i]),bar,el("span",money(sum(group))+(group.some(r=>r.cost==null)?" +":"")));
      dialog.append(line);
    }
  }
  const {next,batch,unknown}=projection(state,options);
  dialog.append(el("h3","Run estimates"),el("p",`Next: ${money(next)} · Queue including next: ${money(batch)}${unknown?" + unknown":""} · Based on up to 10 recent runs of each model.`));
  for(const r of runs.slice(0,20))dialog.append(el("p",`${r.task.slice(0,8)} · ${r.model} · ${r.estimate==null?"No preflight estimate":money(r.estimate)+" estimated"} → ${money(r.actual)}${r.partial?" + unknown":""} actual`));
  const download=el("button","Export itemized charges");
  download.onclick=()=>{
    const link=el("a");link.download="charges.json";
    link.href=URL.createObjectURL(new Blob([JSON.stringify(rows,null,2)],{type:"application/json"}));
    link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  };
  dialog.append(download);
  dialog.onclose=()=>dialog.remove();document.body.append(dialog);dialog.showModal();
}
