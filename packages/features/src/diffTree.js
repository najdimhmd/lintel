import {displayChanges} from "./closedViews";

export function diffTree({workspace,files,head},load,copy){
  const root=document.getElementById("diff-tree");
  const node=(tag,text="")=>Object.assign(document.createElement(tag),{textContent:text});
  const button=(text,onclick)=>Object.assign(node("button",text),{onclick,type:"button"});
  const key="lintel.diff:"+workspace;
  const reviewed=f=>localStorage.getItem(key+":"+JSON.stringify([head,f.path,f.origin]))===f.review;
  const selected=new Set(), closed=new Set();
  const restore=document.getElementById("diff-hunk").dataset.restore;
  let current=files.find(f=>restore?.startsWith(f.path+" @@"))||
    files.find(f=>f.path===sessionStorage.getItem(key));
  let pinned=files.find(f=>f.path===sessionStorage.getItem(key+":pin"));
  let generated=!!current?.generated, risk=false, owner="";
  const rank={High:0,Medium:1,Low:2};
  const totals=list=>`+${list.reduce((n,f)=>n+f.added,0)} −${list.reduce((n,f)=>n+f.removed,0)}`;
  const patches=new Map();
  async function preview(file,target,main,mark){
    if(!patches.has(file)) patches.set(file,load(file.path));
    try {
      const result=await patches.get(file);
      if(!target.isConnected)return;
      if(result.review!==file.review)throw Error("File changed. Refresh Changes.");
      if(main)displayChanges(result.text);
      else target.textContent=result.text;
      if(mark)mark.disabled=false;
    }catch(e){
      if(target.isConnected){
        if(main)displayChanges(e.message);
        else target.textContent=e.message;
      }
    }
  }
  function draw(){
    root.replaceChildren();
    const visible=files.filter(f=>(generated||!f.generated)&&(!owner||f.owners.includes(owner)));
    if(risk)visible.sort((a,b)=>rank[a.risk]-rank[b.risk]);
    else visible.sort((a,b)=>a.path.localeCompare(b.path));
    if(!visible.includes(current))current=visible[0];
    const bar=node("div");
    const filter=node("select");
    filter.ariaLabel="Owning milestone";
    filter.add(new Option("All milestones",""));
    for(const id of new Set(files.flatMap(f=>f.owners)))filter.add(new Option(id,id));
    filter.value=owner;
    filter.onchange=()=>{owner=filter.value;draw()};
    const count=files.filter(f=>f.generated).length;
    const copyPaths=button(`Copy paths (${selected.size})`,async()=>{
      const text=[...selected].join("\n");
      try{await copy(text)}
      catch{
        if(!bar.querySelector("textarea"))bar.append(node("small","Clipboard unavailable. Copy these paths manually."));
        const field=bar.querySelector("textarea")||node("textarea");
        field.readOnly=true;
        field.ariaLabel="Selected paths";
        field.value=text;
        bar.append(field);
        field.select();
      }
    });
    copyPaths.disabled=!selected.size;
    bar.append(filter,button(`${generated?"Hide":"Show"} generated (${count})`,()=>{generated=!generated;draw()}),
      button(risk?"Sort by path":"Sort by risk",()=>{risk=!risk;draw()}),copyPaths);
    if(selected.size)bar.append(button("Clear selection",()=>{selected.clear();draw()}));
    root.append(bar);
    const groups=new Map();
    for(const f of visible){
      const dir=f.path.slice(0,f.path.lastIndexOf("/")+1)||"./";
      if(!groups.has(dir))groups.set(dir,[]);
      groups.get(dir).push(f);
    }
    const tree=node("section");
    function choose(f){
      current=f;
      closed.delete(f.path.slice(0,f.path.lastIndexOf("/")+1)||"./");
      draw();
    }
    for(const [dir,list] of groups){
      const group=node("details");
      group.open=!closed.has(dir);
      group.ontoggle=()=>{if(group.isConnected)group.open?closed.delete(dir):closed.add(dir)};
      group.append(node("summary",`${dir} · ${list.length} · ${totals(list)}`));
      for(const f of list){
        const row=node("div"),box=node("input");
        box.type="checkbox";box.ariaLabel="Select "+f.path;box.checked=selected.has(f.path);
        box.onchange=()=>{box.checked?selected.add(f.path):selected.delete(f.path);draw()};
        const open=button((reviewed(f)?"✓ ":"")+(f.origin?f.origin+" → ":"")+f.path.split("/").at(-1),()=>choose(f));
        open.setAttribute("aria-current",String(current===f));
        row.append(box,open,node("small",`${f.risk} · ${f.binary?"Binary":totals([f])}`));
        group.append(row);
      }
      tree.append(group);
    }
    root.append(tree);
    if(pinned){
      const pin=node("div"),pre=node("pre","Loading…");
      pin.append(node("strong","Pinned · "+pinned.path),button("Unpin",()=>{
        pinned=null;sessionStorage.removeItem(key+":pin");draw();
      }));
      root.append(pin);
      if(pinned!==current){root.append(pre);preview(pinned,pre,false)}
    }
    if(!current)return displayChanges(files.length?"No files match these filters.":"No uncommitted changes.");
    const f=current;
    sessionStorage.setItem(key,f.path);
    const actions=node("div");
    const mark=button(reviewed(f)?"Mark unreviewed":"Mark reviewed",()=>{
      const name=key+":"+JSON.stringify([head,f.path,f.origin]);
      if(reviewed(f))localStorage.removeItem(name);
      else localStorage.setItem(name,f.review);
      draw();
    });
    mark.disabled=true;
    const i=visible.indexOf(f);
    const next=[...visible.slice(i+1),...visible.slice(0,i)].find(x=>!reviewed(x));
    const jump=button("Next unreviewed",()=>choose(next));
    jump.disabled=!next;
    actions.append(mark,jump);
    if(pinned!==f)actions.append(button("Pin comparison",()=>{
      pinned=f;sessionStorage.setItem(key+":pin",f.path);draw();
    }));
    root.append(node("strong",f.path),actions);
    document.getElementById("changes-output").textContent="Loading…";
    preview(f,actions,true,mark);
  }
  draw();
}
