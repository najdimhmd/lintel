import { useEffect, useMemo, useRef, useState } from "react";
import { Harness } from "@overbuilt/sdk";

type Task = {id:string; status:string; wave:number; waiting_for:string[]; commit?:string};
type Run = {id:string; tasks:Task[]};

// Only parse dependency statements. No HTML, Mermaid directives, links or external images.
function parse(source:string) {
  const labels = new Map<string,string>();
  const edges:[string,string][]=[];
  let direction="";
  for(const [index,line] of source.split("\n").entries()){
    const error=()=>{throw new Error(`Line ${index+1}: ${line.slice(0,160)}\nExpected a flowchart header or task --> task.`);};
    if(line.trim().startsWith("%%")&&!line.includes("%%{"))continue;
    for(const part of line.split(";")){
      if(!part.trim())continue;
      if(!direction){
        direction=/^(?:flowchart|graph)\s+(TD|TB|LR|RL|BT)$/.exec(part.trim())?.[1]||"";
        if(!direction)error();
        continue;
      }
      let previous="";
      for(const token of part.split("-->")){
        const match=/^([\w.-]{1,80})(?:\[([^\]<>]{1,100})\])?$/.exec(token.trim());
        if(!match)return error();
        const [,id,label]=match;
        labels.set(id,label?.replace(/^"|"$/g,"")||labels.get(id)||id);
        if(previous)edges.push([previous,id]);
        previous=id;
        if(labels.size>100||edges.length>200)throw new Error(`Line ${index+1}: diagram exceeds 100 nodes or 200 edges.`);
      }
    }
  }
  if(!labels.size)throw new Error("Add a task after the flowchart header.");
  const pending=new Set(labels.keys()),levels:string[][]=[];
  while(pending.size){
    const ready=[...pending].filter(id=>!edges.some(([a,b])=>b===id&&pending.has(a)));
    if(!ready.length)throw new Error("Dependency cycle: "+[...pending].join(", "));
    levels.push(ready);
    ready.forEach(id=>pending.delete(id));
  }
  if(direction==="RL"||direction==="BT")levels.reverse();
  const horizontal=direction==="LR"||direction==="RL";
  const span=Math.max(...levels.map(level=>level.length));
  const width=(horizontal?levels.length:span)*184,height=(horizontal?span:levels.length)*88;
  const positions=new Map<string,{x:number;y:number}>();
  levels.forEach((level,i)=>level.forEach((id,j)=>{
    const slot=j+(span-level.length)/2;
    positions.set(id,{x:(horizontal?i:slot)*184+92,y:(horizontal?slot:i)*88+44});
  }));
  return {labels,edges,width,height,positions,horizontal};
}

export function DependencyGraph({source,deliveryId}:{source:string;deliveryId?:string}){
  const graph=useMemo(()=>{try{return parse(source);}catch(e){return String(e);}},[source]);
  const [zoom,setZoom]=useState(1);
  const [raw,setRaw]=useState(false);
  const [selected,select]=useState("");
  const [runs,setRuns]=useState<Run[]>([]);
  const svg=useRef<SVGSVGElement>(null);
  const details=useRef<HTMLElement>(null);
  useEffect(()=>{
    if(selected)details.current?.scrollIntoView({block:"nearest"});
  },[selected]);
  useEffect(()=>{
    if(typeof graph==="string")return;
    let active=true;
    const api=new Harness();
    const load=()=>api.request<{deliveries:Run[]}>("/api/workspace/deliveries")
      .then(data=>{if(active)setRuns(data.deliveries);}).catch(()=>{});
    void load();
    const timer=setInterval(load,10000);
    return ()=>{active=false;clearInterval(timer);};
  },[graph]);
  if(typeof graph==="string")return <details open><summary>Cannot render this Mermaid block</summary><pre role="alert">{graph}</pre><pre>{source}</pre></details>;
  const {labels,positions,edges,width,height,horizontal}=graph;
  const matches=runs.filter(r=>deliveryId?r.id===deliveryId:[...labels.keys()].every(id=>r.tasks.some(t=>t.id===id)));
  const run=matches.length===1?matches[0]:undefined;
  const task=(id:string)=>run?.tasks.find(t=>t.id===id);
  const chosen=task(selected);
  function download(){
    const copy=svg.current!.cloneNode(true) as SVGSVGElement;
    copy.querySelectorAll("g").forEach(g=>["role","tabindex","aria-label","style"].forEach(k=>g.removeAttribute(k)));
    copy.removeAttribute("style");
    copy.setAttribute("width",String(width));copy.setAttribute("height",String(height));
    const link=document.createElement("a");
    link.href=URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(copy)],{type:"image/svg+xml"}));
    link.download="dependencies.svg";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  }
  return <section className="dependency-graph" aria-label="Delivery dependencies">
    <div>
      <button onClick={()=>setRaw(!raw)}>{raw?"Diagram":"Source"}</button>
      <button disabled={raw} aria-label="Zoom out" onClick={()=>setZoom(Math.max(.5,zoom-.25))}>−</button>
      <button disabled={raw} onClick={()=>setZoom(1)}>Fit</button>
      <button disabled={raw} aria-label="Zoom in" onClick={()=>setZoom(Math.min(8,zoom+.25))}>+</button>
      <button disabled={raw} onClick={download}>Export SVG</button>
    </div>
    {raw?<pre>{source}</pre>:<div className="graph-scroll">
      <svg ref={svg} viewBox={`0 0 ${width} ${height}`} style={{width:`${zoom*100}%`,maxWidth:width*zoom}} aria-label="Task graph">
        {edges.map(([a,b],i)=>{
          const from=positions.get(a)!,to=positions.get(b)!;
          const sign=Math.sign(horizontal?to.x-from.x:to.y-from.y);
          const x=to.x-(horizontal?74*sign:0),y=to.y-(horizontal?0:24*sign);
          const mid=horizontal?(from.x+to.x)/2:(from.y+to.y)/2;
          return <path key={i} stroke="#8799b5" fill="none" strokeWidth="2.5"
            d={`M${from.x} ${from.y} ${horizontal?`H${mid} V${y} H${x} m${-6*sign} -5 l${6*sign} 5 l${-6*sign} 5`:`V${mid} H${x} V${y} m-5 ${-6*sign} l5 ${6*sign} l5 ${-6*sign}`}`}/>;
        })}
        {[...labels].map(([id,label])=>{
          const {x,y}=positions.get(id)!,status=task(id)?.status||"";
          const failed=/fail|error|blocked/i.test(status);
          return <g key={id} role="button" tabIndex={0} aria-label={`${label} ${status}`} onClick={()=>select(id)}
            onKeyDown={e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();select(id);}}}>
            <title>{label}</title>
            <rect x={x-74} y={y-24} width="148" height="48" rx="8" fill={failed?"#ffe6e3":"#eef3f8"} stroke={failed?"#ba3825":"#788599"}/>
            <text x={x} y={y+(status?-2:5)} fontSize="14" fill="#162237" textAnchor="middle">{label.length>17?label.slice(0,16)+"…":label}</text>
            {status&&<text x={x} y={y+15} fontSize="12" textAnchor="middle" fill={failed?"#a12c21":"#354661"}>{status}</text>}
          </g>;
        })}
      </svg>
    </div>}
    {selected&&<aside ref={details} style={{scrollMarginBlock:24}} aria-live="polite"><strong>{labels.get(selected)}</strong>
      <p>{chosen?`${run?.id} · Wave ${chosen.wave} · ${chosen.status} · ${chosen.commit||"No commit"}`:"No unique delivery match"}</p>
      <p>Requires: {edges.filter(([,b])=>b===selected).map(([a])=>a).join(", ")||"None"}</p>
      <button onClick={()=>select("")}>Close details</button></aside>}
    <details><summary>Dependencies ({edges.length})</summary>
      <ul>{edges.map(([a,b],i)=><li key={i}>{labels.get(b)} depends on {labels.get(a)}</li>)}</ul>
    </details>
  </section>;
}
