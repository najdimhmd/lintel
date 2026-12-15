export function branchPicker({api, el, $}) {
  let data, selected, generation=0;
  const root=$("delivery-base"), search=$("base-search"), select=$("base-ref");
  const preview=$("base-preview"), status=$("base-status"), detached=$("base-detached");
  const key=()=>`lintel.base:${data.repository}`;
  const fields=["tools","install","artifact","jobs","retries"];
  function recipe(){
    const setup={submodules:$("setup-modules").checked};
    for(const field of fields){
      const input=$("setup-"+field);
      setup[field]=input.type==="number"?input.valueAsNumber:input.value;
    }
    return setup;
  }
  $("setup-save").onclick=()=>{
    if(!data)return;
    localStorage.setItem(key()+":setup",JSON.stringify(recipe()));
    $("setup-saved").textContent="Saved for this repository";
  };
  $("setup-fields").oninput=()=>{$("setup-saved").textContent="";};
  async function inspect(row){
    const id=$("ship-form").dataset.session;
    const output=$("setup-preview");
    output.textContent="Estimating checkout size…";
    try{
      const info=await api(`/api/workspace/${id}/setup-preview`,{oid:row.oid});
      if(id!==$("ship-form").dataset.session||select.value!==row.ref)return;
      const mb=n=>Math.ceil(n/1048576).toLocaleString()+" MiB";
      output.textContent=`${mb(info.bytes)} estimated for ${info.copies} checkouts before dependencies · ${mb(info.free)} free. `+
        (info.lock?`Lockfile key ${info.lock.slice(0,12)}. `:"No lockfile; cache disabled. ")+
        (info.modules.length?"Missing in new worktrees: "+info.modules.join(", "):"No submodules.");
    }catch(error){output.textContent=error.message;}
  }
  function resetError(){
    $("ship-error").textContent="";
    status.textContent="";
    $("ship-start").disabled=!data||!select.value;
  }
  function render(){
    const query=search.value.trim().toLowerCase();
    select.replaceChildren();
    for(const [group,title] of [["heads","Local branches"],["remotes","Remote branches"],["tags","Annotated releases"]]){
      const list=el("optgroup");list.label=title;
      for(const row of data.rows){
        if(row.group!==group)continue;
        const haystack=[row.name,row.subject,...row.prs.map(n=>`#${n}`)].join(" ").toLowerCase();
        if(!haystack.includes(query.replace(/^pr\s*#?(\d+)$/,"#$1")))continue;
        const option=el("option",`${row.name} · ↑${row.ahead} ↓${row.behind}${row.checkout?" · checked out elsewhere":""}`);
        option.value=row.ref;list.append(option);
      }
      if(list.children.length)select.append(list);
    }
    if(Array.from(select.options).some(o=>o.value===selected))select.value=selected;
    else select.value="";
    select.disabled=!select.options.length;
    describe();
  }
  function describe(){
    resetError();
    preview.replaceChildren();
    const row=data.rows.find(r=>r.ref===select.value);
    $("setup-preview").textContent="";
    if(!row){
      preview.append(el("p",select.options.length?"Choose a matching base.":"No matching branches or tags."));
      return;
    }
    inspect(row);
    preview.append(el("strong",`${row.oid.slice(0,12)} · ${row.subject}`),
      el("p",`${row.ahead} ahead · ${row.behind} behind ${row.against}`));
    if(row.checkout){
      const path=row.checkout.length>42?`…/${row.checkout.split("/").slice(-2).join("/")}`:row.checkout;
      const line=el("p","Already checked out at "+path);
      line.title=row.checkout;preview.append(line);
    }
    if(row.diverged)preview.append(el("p",`Diverged from ${data.default}. Review both histories before delivering.`,"base-warning"));
    if(!data.default)preview.append(el("p","Remote default unknown. Divergence unavailable."));
  }
  async function load(create){
    const id=$("ship-form").dataset.session;
    const version=++generation;
    const head=data?.head;
    data=null;
    resetError();
    status.textContent="Reading Git references…";
    root.disabled=true;preview.replaceChildren();select.replaceChildren();
    detached.hidden=true;
    try{
      const response=await api(`/api/workspace/${id}/branches`,create==null?{}:{create,head});
      if(version!==generation)return;
      data=response;
      if($("setup-fields").dataset.request!==$("ship-form").dataset.request){
        $("setup-fields").dataset.request=$("ship-form").dataset.request;
        const stored=JSON.parse(localStorage.getItem(key()+":setup")||"{}");
        for(const field of fields)if(stored[field]!=null)$("setup-"+field).value=stored[field];
        $("setup-modules").checked=!!stored.submodules;
        $("setup-saved").textContent=stored.jobs?"Saved recipe loaded":"";
        if(stored.jobs)$("setup-fields").open=true;
      }
      const saved=localStorage.getItem(key());
      selected=create==null&&data.rows.some(row=>row.ref===saved)?saved:data.current;
      search.value="";detached.hidden=!data.detached;
      $("base-new").value="";
      status.textContent="";
      render();
    }catch(error){if(version===generation)status.textContent=error.message;}
    finally{if(version===generation)root.disabled=false;}
  }
  search.oninput=()=>{if(data)render();};
  select.onchange=()=>{
    selected=select.value;
    if(selected)localStorage.setItem(key(),selected);
    describe();
  };
  $("base-refresh").onclick=()=>load();
  $("base-create").onclick=()=>load($("base-new").value.trim());
  return {load,blocked(message){
    if(!/tracking reference|Base changed|verify the remote|Remote check timed out/.test(message))return false;
    status.textContent=message;
    status.scrollIntoView({block:"nearest"});
    return true;
  },selection(){
    const row=data?.rows.find(r=>r.ref===select.value);
    if(!row)throw Error("Choose a valid delivery base first.");
    return {base_ref:row.ref,base_oid:row.oid,setup:recipe()};
  }};
}
