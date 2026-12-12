import { el } from "../ui";

export type Data = Record<string, any>;
export const valueText = (x:any):string => x == null ? "—" : typeof x==="object" ? JSON.stringify(x) :
  typeof x==="boolean" ? (x ? "Sim" : "Não") :
  typeof x==="number" && !Number.isInteger(x) ? x.toLocaleString("pt-BR",{maximumSignificantDigits:8}) : String(x);
const title = (s:string) => s.replaceAll("_"," ");

export function table(rows: Data[], choose?:(row:Data)=>void) {
  const keys = Array.from(new Set(rows.flatMap(r=>Object.keys(r))));
  const body = el("tbody");
  const head = el("tr",{},choose ? el("th",{},"Ação") : null,keys.map(k=>el("th",{},title(k))));
  const label = el("span");
  let page=0;
  const previous=el("button",{type:"button",class:"btn sm",onclick:()=>paint(page-1)},"‹ Anterior");
  const next=el("button",{type:"button",class:"btn sm",onclick:()=>paint(page+1)},"Próxima ›");
  const detail=el("pre",{hidden:true});
  function paint(n:number) {
    page=n;
    const offset=page*50;
    previous.disabled=!page;
    next.disabled=offset+50>=rows.length;
    label.textContent=(offset+1)+"–"+Math.min(rows.length,offset+50)+" de "+rows.length;
    detail.hidden=true;
    body.replaceChildren(...rows.slice(offset,offset+50).map(row=>{
      const inspect=()=>{detail.textContent=JSON.stringify(row,null,2);detail.hidden=false;};
      return el("tr",{onclick:inspect,tabindex:0,onkeydown:(e:KeyboardEvent)=>{if(e.key==="Enter")inspect();}},
        choose ? el("td",{},el("button",{type:"button",class:"btn sm",onclick:(e:Event)=>{e.stopPropagation();choose(row);}},"Usar trecho")) : null,
        keys.map(k=>el("td",{title:typeof row[k]==="number"?String(row[k]):valueText(row[k]),class:typeof row[k]==="number"?"n":""},valueText(row[k]))));
    }));
  }
  paint(0);
  return el("div",{},el("div",{class:"lab28-line"},rows.length>50?[previous,label,next]:null,
    el("small",{},"Selecione uma linha para ver todos os campos")),
    el("div",{class:"lab28-scroll"},el("table",{class:"grid"},el("thead",{},head),body)),detail);
}

export function output(data:Data, choose?:(row:Data)=>void) {
  const summary=el("div",{class:"lab28-summary"});
  const node=el("section",{},summary);
  for(const [key,value] of Object.entries(data)) {
    if(Array.isArray(value)&&value.length&&value.every(r=>r && typeof r==="object"&&!Array.isArray(r))){
      node.append(el("div",{class:"sect"},title(key)+" · "+value.length),table(value,key==="candidates"?choose:undefined));
    }else if(value && typeof value==="object"&&!Array.isArray(value)){
      node.append(el("details",{},el("summary",{},title(key)),el("pre",{},JSON.stringify(value,null,2))));
    }else{
      const text=valueText(value);
      summary.append(el("div",{class:text.length>45?"lab28-wide":""},el("small",{},title(key)),el("div",{},text)));
    }
  }
  return node;
}

export function differences(a:Data,b:Data) {
  const rows:Data[]=[];
  function visit(x:any,y:any,path:string){
    if(x===y || rows.length>=500)return;
    if(x && y && typeof x==="object" && typeof y==="object"){
      for(const k of new Set([...Object.keys(x),...Object.keys(y)]))visit(x[k],y[k],path?path+"."+k:k);
    }else rows.push({campo:path,antes:valueText(x),depois:valueText(y)});
  }
  visit(a,b,"");
  return rows.length?el("div",{},el("div",{class:"sect"},"Diferenças por posição · primeiras 500"),table(rows)):el("p",{},"Sem alterações.");
}
