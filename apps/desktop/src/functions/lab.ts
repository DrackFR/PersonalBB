import { post } from "../api";
import { register } from "../command";
import { el } from "../ui";
import { editor } from "./lab-editor";
import { marketControls } from "./lab-market-controls";
import { type Data, output, differences } from "./lab-output";
import "./lab.css";

type Tool = {id:string; title:string; description:string; example:Data};
const ids = Array.from({length:28}, (_,i)=>String(i+1).padStart(2,"0"));
const buttons = (text:string, action:()=>unknown) => el("button",{type:"button",class:"btn sm",onclick:action},text);
const line = (...kids:HTMLElement[]) => el("div",{class:"lab28-line"},kids);
const input = (name:string, value="")=>el("input",{class:"field sm","aria-label":name,placeholder:name,value});
const fold = (title:string, ...kids:HTMLElement[])=>el("details",{},el("summary",{},title),kids);
const today = new Date().toISOString().slice(0,10);
const doc = {url:"",as_of:today,term:""};
const sources:Record<string,[string,Data]>={
  "01":["MEMB do dia ou B3 por liquidez com basis reconstructed e index B3",{index:"IBOV",basis:"official",date:today,n:100}],
  "02":["Preços · confira a moeda do ativo",{ticker:"PETR4",unit:"BRL"}],
  "04":["Projeção aberta do ALTD",{ticker:"LREN3",kpi:"revenue",metric:""}],
  "05":["Documento em cache de DOCV ou TRNS",doc],
  "06":["Preços · deixe a data vazia para a penúltima observação",{ticker:"PETR4",date:""}],
  "07":["Arquivo SIADE 2026 da ANTT",{}],
  "09":["EST · histórico das casas",{ticker:"PETR4",metric:"receita",period:"2026Q3",start:"2026-01-01",as_of:today}],
  "16":["Escritura em cache de DOCV",doc],
  "17":["Comunicados do Copom",{meeting:"275"}],
  "19":["FHLD · recorte por ativo",{ticker:"PETR4",redemption:.1,period:""}],
  "23":["ANP · campos atuais, conferir vigências",{ticker:"PETR4",year:Number(today.slice(0,4))}],
  "28":["Leitura local do LEDGER",{}],
};
function download(obj:Data, name:string){
  const url=URL.createObjectURL(new Blob([JSON.stringify(obj,null,2)],{type:"application/json"}));
  el("a",{href:url,download:name+".json"}).click();
  setTimeout(()=>URL.revokeObjectURL(url),10000);
}
async function encoded(file:File){
  if(file.size>3*1024*1024)throw Error("Máximo de 3 MiB.");
  return new Promise<string>((resolve,reject)=>{
    const r=new FileReader();
    r.onerror=()=>reject(Error("Erro na leitura do arquivo."));
    r.onload=()=>resolve(String(r.result).split(",")[1]);
    r.readAsDataURL(file);
  });
}

register({
  name:"LAB", title:["Laboratório de pesquisa","Research lab"], tails:ids, usage:"LAB [01–28]",
  examples:["LAB 01","LAB 03","LAB 14","LAB 28"],
  help:["28 estudos locais (LAB 01 a LAB 28) de dados, empresas, crédito, macro, carteira e trading. Cada estudo abre com um exemplo sintético: troque pelos seus dados (formulário, CSV, JSON ou Importar da fonte), calcule e, se quiser, salve uma versão com entrada, resultado e hash do código. O histórico compara versões. LAB 03 sempre registra a tentativa e cada abertura da amostra reservada. LAB 06 sorteia um caso às cegas. Nada é enviado para fora, exceto o pedido ao modelo em LAB 25, com sua autorização.",
    "28 local studies (LAB 01 to LAB 28) for data, equities, credit, macro, portfolios and trading. Each opens with a synthetic example: replace it with your data (form, CSV, JSON or Import from source), calculate and, if you wish, save a version with its input, result and code hash. History compares versions. LAB 03 always records the attempt and every opening of the reserved sample. LAB 06 draws a blind case. Nothing leaves the machine except the request to the model in LAB 25, with your consent."],
  async render(v){
    const root=el("div",{class:"lab28"});
    const search=input("Buscar estudo");
    const list=el("nav");
    const side=el("aside",{},search,list);
    const main=el("div",{class:"lab28-main"});
    root.append(side,main);
    v.body.replaceChildren(root);
    main.textContent="Carregando estudos…";
    const {items}:{items:Tool[]}=await post("/api/lab",{action:"catalog"},{},{signal:v.signal});
    if(v.signal.aborted)return;
    let scope=new AbortController();
    v.signal.addEventListener("abort",()=>scope.abort(),{once:true});
    const initial=items.find(t=>t.id===v.ctx.tails[0])??items[0];
    function filter(){
      const q=search.value.toLocaleLowerCase();
      Array.from(list.children).forEach((btn,i)=>{
        const t=items[i];
        (btn as HTMLElement).hidden=![t.id,t.title,t.description].join(" ").toLocaleLowerCase().includes(q);
      });
    }
    search.oninput=filter;
    list.append(...items.map(t=>el("button",{type:"button",class:"lab28-item",title:t.title,onclick:()=>v.retail([t.id])},t.id+"  "+t.title)));
    function select(t:Tool){
      scope.abort();
      scope=new AbortController();
      const {signal}=scope;
      const tool=t.id;
      const active=list.children[items.indexOf(t)];
      active.setAttribute("aria-current","true");
      list.scrollTop=(active as HTMLElement).offsetTop-list.clientHeight/2;
      v.subtitle(tool+" · "+t.title);
      const project=input("Nome do projeto","Geral");
      const status=el("div",{class:"lab28-msg",role:"status"});
      const origin=el("b");
      const history=el("div");
      const actions=line();
      const extra=el("div");
      const fields=el("div");
      const result=el("div",{class:"lab28-results"});
      const special=el("div");
      const work=el("section");
      const message=(s:string)=>{status.textContent=s;};
      let p:Data={}, prior:Data|undefined, latest:Data|undefined;
      let busy=false, demo=true;
      function task(fn:()=>Promise<void>){
        return async()=>{
          if(busy)return;
          busy=true;
          work.inert=true;
          message("Processando…");
          try{await fn();if(status.textContent==="Processando…")message("");}
          catch(e){if(!signal.aborted)message(e instanceof Error?e.message:String(e));}
          finally{work.inert=false;busy=false;}
        };
      }
      async function api(action:string, args:Data={}){
        const r=await post("/api/lab",{action,tool,project:project.value,...args},{},{signal,timeoutMs:120000});
        signal.throwIfAborted();
        return r;
      }
      function validate(){
        if(fields.querySelector('[aria-invalid="true"]'))throw Error("Corrija os campos inválidos antes de executar.");
      }
      function changed(data:Data){
        p=data;
        if(latest)message("Entrada alterada. Execute novamente para atualizar o resultado.");
        latest=undefined;
        result.replaceChildren();
      }
      function set(data:Data, label:string, sample=false){
        if(!data || typeof data!=="object" || Array.isArray(data))throw Error("Importe um objeto JSON.");
        changed(data);
        demo=sample;
        origin.textContent=sample?"Exemplo sintético · "+label:label;
        fields.replaceChildren(editor(data,changed,message));
        v.status({source:"LAB "+tool,base:label,badge:sample?"fixture":"manual"});
      }
      function show(r:Data){
        latest=r;
        const ver=r.version;
        const header=line(el("b",{},ver?"Versão #"+ver.id+" · "+ver.kind:"Resultado"),
          buttons("Exportar JSON",()=>download(r,"LAB-"+tool+"-resultado")));
        if(ver)header.append(fold("Proveniência",output(ver)));
        if(tool==="03" && ver?.kind==="run"){
          header.append(buttons("Abrir reserva #"+ver.id+" e registrar acesso",task(async()=>{
            show(await api("holdout",{id:ver.id}));
          })));
        }
        if(r.counts)header.append(el("span",{},"Versões "+r.counts.run+" · Aberturas "+(r.counts.holdout??0)));
        if(tool==="25" && r.result.ready){
          header.append(buttons("Confirmar e criar novo AIP",task(async()=>{
            const a=await api("publish",{input:p,confirm:true,fingerprint:r.result.fingerprint});
            message("Painel criado · AIP "+a.id);
            header.append(buttons("Abrir AIP",()=>v.run("AIP "+a.id)));
          })));
        }
        result.replaceChildren(header,output(r.result));
        if(prior)result.append(differences(prior,r.result));
        if(!demo&&p.source_note)message(String(p.source_note));
      }
      function run(save:boolean){
        return task(async()=>{
          validate();
          const r=await api("run",{input:p,save,synthetic:demo});
          show(r);
          if(r.version)await versions();
        });
      }
      async function versions(before?:number){
        const {items}=await api("history",{before});
        if(!before)history.replaceChildren();
        if(!items.length)history.append(el("small",{},"Nenhuma versão salva."));
        for(const row of items){
          const restore=buttons("#"+row.id+"  "+row.project+" · "+row.kind+" · "+row.created.slice(0,16)+" UTC",task(async()=>{
            const r=await api("open",{id:row.id});
            project.value=row.project;
            if(["run","holdout","check"].includes(row.kind)){
              set(r.input,"Versão #"+row.id,!!row.synthetic);
              prior=r.result;
            }
            show(r);
          }));
          history.append(line(restore,buttons("Comparar",task(async()=>{
            prior=(await api("open",{id:row.id})).result;
            if(latest)show(latest);
            message("Referência para comparação · #"+row.id);
          }))));
        }
        if(items.length===100){
          const more=buttons("Mais versões",task(async()=>{more.remove();await versions(items[99].id);}));
          history.append(more);
        }
      }
      function fileButton(label:string,accept:string,fn:(f:File)=>Promise<void>){
        const picker=el("input",{type:"file",accept,hidden:true});
        picker.onchange=task(async()=>{const f=picker.files?.[0];picker.value="";if(f)await fn(f);});
        return line(buttons(label,()=>picker.click()),picker);
      }
      const from=sources[tool];
      if(from){
        const [name,defaults]=from;
        const params=line();
        const values=Object.entries(defaults).map(([k,value])=>{
          const f=input(k,String(value));
          params.append(el("label",{},k," ",f));
          return [k,f] as const;
        });
        const candidates=el("div");
        const load=buttons(tool==="28"?"Autorizar leitura do LEDGER · sem gravação":"Importar da fonte",task(async()=>{
          const request:Data=Object.fromEntries(values.map(([k,f])=>[k,f.value]));
          if(tool==="28")request.confirm_ledger=true;
          const data=await api("import",{input:request});
          if(data.candidates){
            candidates.replaceChildren(output(data,row=>{
              const key=tool==="05"?"events":"clauses";
              const sample=t.example[key][0];
              const entry:Data=Object.fromEntries(Object.keys(sample).map(k=>[k,""]));
              Object.assign(entry,{date:row.date,source:row.source,quote:row.quote});
              if(tool==="05")Object.assign(entry,{event:"issue",speaker:row.speaker||""});
              else Object.assign(entry,{confirmed:false,effective:row.date,formula:sample.formula});
              const empty=Object.fromEntries(Object.keys(t.example).map(k=>[k,Array.isArray(t.example[k])?[]:""]));
              const base=demo?empty:p;
              set({...base,as_of:data.as_of,[key]:[...base[key],entry]},"Documento · revisão obrigatória");
              message("Complete os campos e confira o trecho antes de calcular.");
            }));
          }else{
            set(data,name,!!data.source_fixture);
            message(data.source_note||"Dados importados. Confira unidades e datas.");
          }
        }));
        extra.append(fold("Fonte · "+name,params,load,candidates));
      }
      if(["07","23","28"].includes(tool)){
        extra.append(fileButton(tool==="28"?"Anexar PDF local":"Carregar CSV oficial",tool==="28"?".pdf":".csv",async file=>{
          if(tool==="28"){
            set({...p,ledger:demo?[]:p.ledger,statement:[],statement_text:"",pdf_base64:await encoded(file)},"PDF local");
            message("Confira o ledger antes de executar. O PDF não será guardado no histórico.");
          }else{
            const raw=await file.arrayBuffer();
            let text:string;
            try{text=new TextDecoder("utf-8",{fatal:true}).decode(raw);}
            catch{text=new TextDecoder("windows-1252").decode(raw);}
            const data:Data=demo?Object.fromEntries(Object.keys(p).map(k=>[k,Array.isArray(p[k])?[]:""])):{...p};
            if(tool==="07")Object.assign(data,{antt_csv:text,rail:[],rail_known:today,asof:today});
            else Object.assign(data,{anp_csv:text,production:[],file_known:today,asof:today,structure_date:today});
            set(data,"CSV importado · revise as datas de disponibilidade");
          }
        }));
      }
      if(tool==="10")special.append(marketControls({read:()=>p,update:data=>set(data,"Replay · confira a origem"),message,signal}));
      if(tool==="25"){
        const prompt=el("textarea",{placeholder:"Descreva o painel e o ticker",maxlength:3000});
        const image=el("input",{type:"file",accept:"image/jpeg,image/png"});
        extra.append(fold("Gerar com IA · opcional",prompt,image,el("p",{},"O pedido e a imagem serão enviados ao modelo do ASK. Pode haver custo."),
          buttons("Autorizar envio e gerar",task(async()=>{
            const file=image.files?.[0];
            const data=await api("generate",{consent:true,prompt:prompt.value,image:file?await encoded(file):undefined});
            set(data.input,"Rascunho IA · "+data.model);
            message("Verifique ticker e campos. Custo USD "+(data.cost_usd??"indisponível"));
          }))));
        actions.append(buttons("Validar com dados do terminal",task(async()=>{
          validate();show(await api("check",{input:p}));await versions();
        })));
      }
      if(tool==="06"){
        const blind=el("div");
        const draw=buttons("Sortear caso às cegas",task(async()=>{
          const card=await api("draw");
          const answer:Data={probability:.5,thesis:"",counter:"",invalidation:""};
          const form=editor(answer,data=>Object.assign(answer,data),message);
          work.hidden=true;
          const exit=buttons("Encerrar estudo",()=>{blind.replaceChildren();work.hidden=false;void task(()=>versions())();});
          const submit=buttons("Registrar e revelar",task(async()=>{
            if(form.querySelector('[aria-invalid="true"]'))throw Error("Confira a resposta.");
            const r=await api("reveal",{id:card.id,answer});
            const review=line(el("span",{},"Classifique para reagendar"));
            for(const issue of ["dado","modelo","execução","acaso","acerto"])review.append(buttons(issue,task(async()=>{
              const res=await api("review",{id:r.version.id,issue});
              review.replaceChildren(output(res.result));
            })));
            blind.replaceChildren(exit,output(r.result),review);
          }));
          blind.replaceChildren(exit,output(card.result),form,submit);
        }));
        main.append(blind);
        actions.append(draw);
      }
      if(tool!=="03")actions.append(buttons("Calcular",run(false)));
      const save=buttons(tool==="03"?"Congelar tentativa e calcular":"Calcular e salvar versão",run(true));
      save.classList.add("primary");
      actions.append(save);
      const archive=fold("Histórico local · escolha uma versão ou compare resultados",history);
      archive.ontoggle=()=>{if(archive.open)void task(()=>versions())();};
      const files=line(buttons("Repor exemplo",()=>{prior=undefined;set(structuredClone(t.example),"modelo",true);}),
        fileButton("Abrir JSON",".json",async file=>{set(JSON.parse(await file.text()),"JSON importado");}),
        buttons("Baixar entrada",()=>{const {pdf_base64,...rest}=p;download(rest,"LAB-"+tool);}));
      main.prepend(el("div",{class:"sect"},tool+"  "+t.title),status);
      main.append(work);
      work.append(el("p",{},t.description),line(el("label",{},"Projeto ",project),origin),archive,files,extra,special,actions,result,fields);
      set(structuredClone(t.example),"modelo",true);
    }
    main.replaceChildren();
    select(initial);
  },
});
