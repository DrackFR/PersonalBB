// IB — Instant Bloomberg Manager (Bloomberg IB 1:1):
// Left collapsible folders (Dealers, New Folder, Chats, Internal) + Blast broadcast box; pure-black chat transcript
// with clickable $TICKER security pills, quote reply, NEWS banner and solid bright amber compose box (Enter sends &
// persists in localStorage `pbb.ib.rooms`; `/ask <question>` queries `/api/ask`); bottom Live Feed; plus authentic
// grey-framed "Instant Bloomberg - New Chat" and "IB Search" (with `Has ▾` attachment filters) modals.
import { api, post } from "../api";
import { register } from "../command";
import { t } from "../format";
import { openMenu } from "../menus";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, toast } from "../ui";
import "./ib.css";

const ROOMS_KEY = "pbb.ib.rooms";

type FolderId = "Dealers" | "New Folder" | "Chats" | "Internal";
type AttachKind = "nsn" | "ds" | "sec" | "table" | "link" | "img" | "xls" | "doc";

interface IbMessage {
  id: string;
  sender: string;
  firm?: string;
  time: string;
  date: string;
  text: string;
  quote?: string;
  starred?: boolean;
  attachments?: AttachKind[];
  url?: string;
}

interface IbRoom {
  id: string;
  name: string;
  folder: FolderId;
  kind: "group" | "direct";
  persistent: boolean;
  internalOnly?: boolean;
  description?: string;
  members: string[];
  online?: boolean;
  unread?: number;
  messages: IbMessage[];
}

const DIRECTORY = [
  { name: "BRANDON NORRIS", firm: "BLOOMBERG/ COMMUNICATIONS TESTING" },
  { name: "ROBERT HAYES", firm: "BONSAI SECURITIES / NEW YORK" },
  { name: "SUE HUANG", firm: "BONSAI SECURITIES / LONDON" },
  { name: "ALEXANDER BRANDT", firm: "BLOOMBERG/ LONDON (LONDON)" },
  { name: "CLAUDIO BRANGIAN", firm: "BLOOMBERG/ LONDON (LONDON)" },
  { name: "SIMON BRANNON", firm: "BLOOMBERG/ LONDON (LONDON)" },
  { name: "MARIA OLIVEIRA", firm: "DESK EQUITIES / SAO PAULO" },
  { name: "CARLOS MENDES", firm: "FIXED INCOME TRADING / SAO PAULO" },
];

const HAS_TYPES: [AttachKind | "any", string][] = [
  ["nsn", "News Stories (NSN)"],
  ["ds", "Research Docs (DS)"],
  ["sec", "Security Pills"],
  ["table", "Table Pills"],
  ["link", "Web Links"],
  ["img", "Images"],
  ["xls", "Spreadsheets"],
  ["doc", "Documents"],
  ["any", "Any Attachments"],
];

const DEFAULT_ROOMS: IbRoom[] = [
  {
    id: "bonsai-york",
    name: "Bonsai/York Securities Credit",
    folder: "Dealers",
    kind: "group",
    persistent: true,
    members: ["BRANDON NORRIS", "SUE HUANG", "YOU"],
    messages: [
      { id: "m1", sender: "SUE HUANG", time: "16:27", date: "5/14/24", text: "Confirming the latest credit spread run on $PETR4 and $VALE3 will be available before the bell.", attachments: ["sec", "xls"] },
      { id: "m2", sender: "BRANDON NORRIS", time: "16:31", date: "5/14/24", text: "Thanks — watching $ITUB4 and 10Y DI curve closely ahead of Copom minutes.", attachments: ["sec"] },
    ],
  },
  {
    id: "bonsai-abc",
    name: "Bonsai Sec | ABC Capital FI",
    folder: "Dealers",
    kind: "group",
    persistent: true,
    members: ["BRANDON NORRIS", "CARLOS MENDES", "YOU"],
    messages: [
      { id: "m3", sender: "SUE HUANG", time: "16:38", date: "5/14/24", text: "Confirming the latest reports will be available in DS after the London close.", attachments: ["ds", "doc"] },
    ],
  },
  {
    id: "terminal-essentials",
    name: "Terminal Essentials",
    folder: "Chats",
    kind: "group",
    persistent: true,
    members: ["ROBERT HAYES", "YOU"],
    messages: [
      { id: "m4", sender: "ROBERT HAYES", time: "09:15", date: "5/17/24", text: "Welcome to Terminal Essentials. Drop any ticker like $AAPL.US or $PETR4 to link panels, or type /ask <question> for desk AI.", attachments: ["sec"] },
    ],
  },
  {
    id: "brandon-norris",
    name: "BRANDON NORRIS",
    folder: "Chats",
    kind: "direct",
    persistent: true,
    online: true,
    members: ["BRANDON NORRIS", "YOU"],
    messages: [
      { id: "m5", sender: "BRANDON NORRIS", time: "13:52", date: "5/14/24", text: "Very interesting analyst call. Revenue was a beat on $NVDA.US and cloud capex keeps accelerating.", attachments: ["sec", "nsn"] },
      { id: "m6", sender: "BRANDON NORRIS", time: "14:04", date: "5/14/24", text: "https://www.bloomberg.com/news/articles/2024-05-14/cloud-ai-capex", attachments: ["link"], url: "https://www.bloomberg.com" },
    ],
  },
  {
    id: "research-dept",
    name: "Research Dept",
    folder: "Internal",
    kind: "group",
    persistent: true,
    internalOnly: true,
    members: ["MARIA OLIVEIRA", "SUE HUANG", "YOU"],
    messages: [
      { id: "m7", sender: "SUE HUANG", time: "16:38", date: "5/14/24", text: "Confirming the latest report will be available ahead of earnings for $WEGE3 and $PETR4.", attachments: ["ds", "sec"] },
      { id: "m8", sender: "MARIA OLIVEIRA", time: "10:12", date: "5/17/24", text: "Morning note posted. Key watch today: $VALE3 iron ore shipments and $USDBRL.FX spot flow.", attachments: ["sec", "table"] },
    ],
  },
  {
    id: "bb-brokers",
    name: "Bonsai Sec/BB Brokers FI Desk",
    folder: "Internal",
    kind: "group",
    persistent: true,
    internalOnly: true,
    members: ["CARLOS MENDES", "YOU"],
    messages: [
      { id: "m9", sender: "CARLOS MENDES", time: "11:05", date: "5/17/24", text: "NTN-B 2035 trading tighter by 4 bps on local pension bid.", attachments: ["table"] },
    ],
  },
  {
    id: "pm-fi-trading",
    name: "PM & FI Trading",
    folder: "Internal",
    kind: "group",
    persistent: true,
    internalOnly: true,
    members: ["SUE HUANG", "CARLOS MENDES", "YOU"],
    messages: [
      { id: "m10", sender: "SUE HUANG", time: "16:38", date: "5/14/24", text: "Confirming the latest report will be available for the afternoon IC meeting.", attachments: ["doc"] },
    ],
  },
  {
    id: "firm-a",
    name: "Firm A",
    folder: "Internal",
    kind: "group",
    persistent: true,
    internalOnly: true,
    members: ["ROBERT HAYES", "YOU"],
    messages: [
      { id: "m11", sender: "ROBERT HAYES", time: "15:20", date: "5/15/24", text: "Happy to chat if you'd like more info on $ITUB4 or $BBAS3 positioning.", attachments: ["sec"] },
    ],
  },
];

const FOLDERS: FolderId[] = ["Dealers", "New Folder", "Chats", "Internal"];

function nowClock(): string {
  const d = new Date();
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function todayShort(): string {
  const d = new Date();
  return `${d.getMonth() + 1}/${d.getDate()}/${String(d.getFullYear()).slice(-2)}`;
}

function todayBanner(): string {
  return new Intl.DateTimeFormat("en-US", { weekday: "long", month: "long", day: "numeric", year: "numeric" }).format(new Date());
}

/** Parse $TICKER tokens and URLs into interactive nodes (pure DOM, no innerHTML). */
function richText(v: View, text: string): (string | HTMLElement)[] {
  const out: (string | HTMLElement)[] = [];
  const re = /(\$[A-Z][A-Z0-9._-]{1,14}|https?:\/\/\S+)/g;
  let last = 0;
  for (const m of text.matchAll(re)) {
    const idx = m.index ?? 0;
    if (idx > last) out.push(text.slice(last, idx));
    const tok = m[0];
    if (tok.startsWith("$")) {
      const sym = tok.slice(1).toUpperCase();
      out.push(el("button", {
        type: "button",
        class: "ib-secpill",
        title: t(`Carregar ${sym} no grupo`, `Load ${sym} into link group`),
        onclick: (e: Event) => { e.stopPropagation(); v.link(sym); },
      }, sym));
    } else {
      out.push(el("a", { class: "ib-link", href: tok, target: "_blank", rel: "noopener" }, tok));
    }
    last = idx + tok.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function detectAttachments(text: string): AttachKind[] {
  const a: AttachKind[] = [];
  if (/\$[A-Z][A-Z0-9._-]{1,14}/.test(text)) a.push("sec");
  if (/https?:\/\//.test(text)) a.push("link");
  if (/\bNEWS\b|\bNSN\b/i.test(text)) a.push("nsn");
  return a;
}

register({
  name: "IB",
  aliases: ["IBCHAT", "MSG"],
  title: ["Instant Bloomberg", "Instant Bloomberg"],
  usage: "IB",
  help: [
    "Instant Bloomberg (IB Manager): pastas de salas à esquerda (Dealers, New Folder, Chats, Internal), caixa Blast para envio simultâneo, histórico preto com pílulas de ativos clicáveis ($PETR4, $AAPL.US) que carregam o ativo no grupo, caixa de mensagem âmbar (Enter envia e salva localmente; '/ask <pergunta>' consulta a IA), barra NEWS, Live Feed inferior e janelas modais 'New Chat' (+) e 'IB Search' (🔍 com filtro Has ▾).",
    "Instant Bloomberg (IB Manager): collapsible chat folders on the left (Dealers, New Folder, Chats, Internal), Blast broadcast box, pure-black chat transcript with clickable $TICKER security pills that load into the link group, solid amber compose box (Enter sends & persists locally; '/ask <question>' queries AI), NEWS ticker banner, bottom Live Feed, plus 'Instant Bloomberg - New Chat' (+) and 'IB Search' (🔍 with Has ▾ filter) modals.",
  ],
  render(v) {
    let rooms = load<IbRoom[]>(ROOMS_KEY, DEFAULT_ROOMS);
    if (!Array.isArray(rooms) || !rooms.length) rooms = DEFAULT_ROOMS.map((r) => ({ ...r, messages: [...r.messages] }));
    const persist = () => save(ROOMS_KEY, rooms);

    let activeId = rooms.find((r) => r.id === "research-dept")?.id ?? rooms[0].id;
    let topTab: "manager" | "all" = "manager";
    let sideFilter = "";
    let showBlast = true;
    let muted = false;
    let quoteReply: string | null = null;
    let feedFilter = "";
    let feedRoom = "all";
    let feedClearedAt = 0;
    let newsBannerText = "Oracle Jumps on Report of $10 Billion Cloud Deal With Musk's xAI";
    let showNewsBanner = true;
    const collapsedFolders = new Set<FolderId>();
    const blastTargets = new Set<string>(rooms.slice(0, 3).map((r) => r.id));

    const currentRoom = () => rooms.find((r) => r.id === activeId) ?? rooms[0];

    // Load live top headline for the NEWS preview strip (non-blocking)
    api("/api/news?limit=5", { signal: v.signal }).then((d: any) => {
      const top = d?.groups?.[0]?.title;
      if (top) {
        newsBannerText = String(top);
        paintNewsBar();
      }
    }).catch(() => {});

    // ---- Top IB Manager bar
    const tabMgr = el("button", { type: "button", class: "ib-toptab on", onclick: () => { topTab = "manager"; paintHeaderTabs(); paintTree(); } }, "IB Manager");
    const tabAll = el("button", { type: "button", class: "ib-toptab", onclick: () => { topTab = "all"; paintHeaderTabs(); paintTree(); } }, "◉ All Chats");
    const muteBtn = el("button", {
      type: "button", class: "ib-topic", title: t("Silenciar alertas", "Toggle mute"),
      onclick: () => { muted = !muted; muteBtn.textContent = muted ? "🔕" : "🔔"; toast(muted ? t("IB silenciado", "IB muted") : t("Alertas IB ativos", "IB alerts on")); },
    }, "🔔");
    const optBtn = el("button", {
      type: "button", class: "ib-optbtn",
      onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, [
        { label: t("Novo Chat (New Chat)…", "Start New IB Chat…"), run: () => openNewChatModal() },
        { label: t("Buscar em IB (IB Search)…", "Open IB Search…"), run: () => openSearchModal() },
        { label: t("Mostrar/ocultar painel Blast", "Toggle Blast Panel"), checked: showBlast, run: () => { showBlast = !showBlast; blastBox.hidden = !showBlast; } },
        { label: t("Mostrar banner NEWS", "Show NEWS Banner"), checked: showNewsBanner, run: () => { showNewsBanner = !showNewsBanner; paintNewsBar(); } },
        { label: t("Restaurar salas padrão", "Reset Default Rooms"), sep: true, run: () => { rooms = DEFAULT_ROOMS.map((r) => ({ ...r, messages: [...r.messages] })); persist(); activeId = rooms[4]?.id ?? rooms[0].id; paintAll(); } },
      ], { plain: true, alignRight: true }),
    }, "☰ Options ▾");

    const paintHeaderTabs = () => {
      tabMgr.classList.toggle("on", topTab === "manager");
      tabAll.classList.toggle("on", topTab === "all");
    };

    v.tool.replaceChildren(el("div", { class: "ib-topbar" }, tabMgr, tabAll, muteBtn, el("span", { class: "ib-sp" }), optBtn));

    // ---- Main layout containers
    const findIn = el("input", { class: "ib-find", placeholder: "Start/Find Chats", spellcheck: "false" }) as HTMLInputElement;
    findIn.addEventListener("input", () => { sideFilter = findIn.value.trim().toLowerCase(); paintTree(); });
    findIn.addEventListener("keydown", (e) => e.stopPropagation());

    const addChatBtn = el("button", { type: "button", class: "ib-sideic", title: "Start New IB Chat", onclick: () => openNewChatModal() }, "+");
    const searchChatBtn = el("button", { type: "button", class: "ib-sideic", title: "IB Search", onclick: () => openSearchModal() }, "🔍");

    const treeEl = el("div", { class: "ib-tree" });

    // Blast box bottom-left
    const blastArea = el("textarea", { class: "ib-blast-in", placeholder: t("Blast para salas selecionadas (Enter)…", "Blast message to selected chats (Enter)…"), spellcheck: "false" }) as HTMLTextAreaElement;
    blastArea.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        const txt = blastArea.value.trim();
        if (!txt) return;
        const targets = rooms.filter((r) => blastTargets.has(r.id));
        const list = targets.length ? targets : [currentRoom()];
        const msgBase = { sender: "YOU", time: nowClock(), date: todayShort(), text: txt, attachments: detectAttachments(txt) };
        for (const rm of list) {
          rm.messages.push({ ...msgBase, id: `m${Date.now()}_${Math.random().toString(36).slice(2, 6)}` });
        }
        persist();
        blastArea.value = "";
        toast(t(`Blast enviado para ${list.length} salas`, `Blast sent to ${list.length} chats`));
        paintChat();
        paintFeed();
      }
    });
    const blastBox = el("div", { class: "ib-blast" },
      el("div", { class: "ib-blast-h" },
        el("span", {}, "Blast"),
        el("span", { class: "ib-sp" }),
        el("span", { class: "ib-blast-cnt", title: t("Salas selecionadas para Blast", "Rooms selected for Blast") }, `${blastTargets.size}`),
        el("button", {
          type: "button", class: "ib-mini", title: t("Escolher salas do Blast", "Pick Blast rooms"),
          onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, rooms.map((r) => ({
            label: r.name,
            checked: blastTargets.has(r.id),
            run: () => {
              if (blastTargets.has(r.id)) blastTargets.delete(r.id);
              else blastTargets.add(r.id);
              const cnt = blastBox.querySelector(".ib-blast-cnt");
              if (cnt) cnt.textContent = String(blastTargets.size);
            },
          })), { plain: true }),
        }, "☰▾")),
      blastArea);

    const sidePane = el("div", { class: "ib-side" },
      el("div", { class: "ib-findrow" }, findIn, addChatBtn, searchChatBtn),
      treeEl,
      blastBox);

    // Chat pane (right)
    const chatHead = el("div", { class: "ib-chat-h" });
    const chatLog = el("div", { class: "ib-log" });
    const quoteBar = el("div", { class: "ib-quote", hidden: true });
    const compose = el("textarea", {
      class: "ib-compose",
      placeholder: t("Digite mensagem ($PETR4 para ativo, /ask <pergunta> para IA)…", "Type message ($AAPL.US for security pill, /ask <question> for AI)…"),
      spellcheck: "false",
    }) as HTMLTextAreaElement;
    const newsBar = el("div", { class: "ib-newsbar" });

    const sendCurrent = async () => {
      const txt = compose.value.trim();
      if (!txt) return;
      const rm = currentRoom();
      const msg: IbMessage = {
        id: `m${Date.now()}`,
        sender: "YOU",
        time: nowClock(),
        date: todayShort(),
        text: txt,
        quote: quoteReply ?? undefined,
        attachments: detectAttachments(txt),
      };
      rm.messages.push(msg);
      compose.value = "";
      quoteReply = null;
      paintQuoteBar();
      persist();
      paintChat();
      paintFeed();

      if (txt.toLowerCase().startsWith("/ask ")) {
        const q = txt.slice(5).trim();
        if (!q) return;
        try {
          const r = await post("/api/ask", { question: q }, {}, { signal: v.signal });
          const ans = String(r?.answer ?? r?.text ?? r?.summary ?? t("Resposta recebida do motor ASK.", "Response received from ASK engine."));
          rm.messages.push({ id: `ai${Date.now()}`, sender: "BLOOMBERG AI", time: nowClock(), date: todayShort(), text: ans.slice(0, 600) });
        } catch {
          rm.messages.push({
            id: `ai${Date.now()}`,
            sender: "BLOOMBERG AI",
            time: nowClock(),
            date: todayShort(),
            text: t(`Desk AI: consulta "${q}" registrada. Use o comando ASK para análise completa com fontes.`, `Desk AI: logged "${q}". Run ASK in any panel for full sourced analysis.`),
          });
        }
        persist();
        paintChat();
        paintFeed();
      }
    };

    compose.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        void sendCurrent();
      }
    });

    const paintQuoteBar = () => {
      if (!quoteReply) {
        quoteBar.hidden = true;
        quoteBar.replaceChildren();
        return;
      }
      quoteBar.hidden = false;
      quoteBar.replaceChildren(
        el("span", {}, `❝ ❝ [${quoteReply}]`),
        el("button", { type: "button", class: "ib-qx", onclick: () => { quoteReply = null; paintQuoteBar(); } }, "×"),
      );
    };

    const paintNewsBar = () => {
      if (!showNewsBanner) {
        newsBar.hidden = true;
        return;
      }
      newsBar.hidden = false;
      newsBar.replaceChildren(
        el("span", { class: "ib-news-tag" }, "NEWS"),
        el("span", { class: "ib-news-hl", title: newsBannerText, onclick: () => v.run("TOP") }, newsBannerText),
        el("button", { type: "button", class: "ib-mini", title: t("Inserir na mensagem", "Insert into chat"), onclick: () => { compose.value = `${compose.value ? compose.value + " " : ""}NEWS: ${newsBannerText}`; compose.focus(); } }, "↗"),
        el("button", { type: "button", class: "ib-mini", title: t("Fechar", "Dismiss"), onclick: () => { showNewsBanner = false; paintNewsBar(); } }, "×"),
      );
    };

    const composeWrap = el("div", { class: "ib-compwrap" },
      el("div", { class: "ib-compbox" }, quoteBar, compose),
      el("div", { class: "ib-compacts" },
        el("button", { type: "button", class: "ib-mini", title: t("Enviar (Enter)", "Send (Enter)"), onclick: () => void sendCurrent() }, "⌃"),
        el("button", { type: "button", class: "ib-mini", title: t("Anexar notícia", "Attach NEWS"), onclick: () => { showNewsBanner = true; paintNewsBar(); } }, "💬")),
    );

    const chatPane = el("div", { class: "ib-chat" }, chatHead, chatLog, composeWrap, newsBar);

    // Bottom Live Feed
    const feedFilterIn = el("input", { class: "ib-feed-in", placeholder: "Filter Posts", spellcheck: "false" }) as HTMLInputElement;
    feedFilterIn.addEventListener("input", () => { feedFilter = feedFilterIn.value.trim().toLowerCase(); paintFeed(); });
    feedFilterIn.addEventListener("keydown", (e) => e.stopPropagation());

    const feedSel = el("select", { class: "ib-feed-sel" }) as HTMLSelectElement;
    feedSel.onchange = () => { feedRoom = feedSel.value; paintFeed(); };

    const feedBody = el("div", { class: "ib-feed-body" });
    const feedPane = el("div", { class: "ib-feed" },
      el("div", { class: "ib-feed-h" },
        el("span", { class: "ib-feed-title" }, "Live Feed"),
        el("span", { class: "ib-sp" }),
        feedFilterIn,
        feedSel,
        el("button", { type: "button", class: "ib-gbtn", onclick: () => { feedClearedAt = Date.now(); paintFeed(); } }, "Clear All"),
        el("button", { type: "button", class: "ib-mini", title: "IB Search", onclick: () => openSearchModal() }, "☰▾")),
      feedBody);

    const modalHost = el("div", { class: "ib-modal-host" });
    const root = el("div", { class: "ib-root" },
      el("div", { class: "ib-main" }, sidePane, chatPane),
      feedPane,
      modalHost);
    v.body.replaceChildren(root);

    // ---- Renderers
    const paintTree = () => {
      const shown = rooms.filter((r) => !sideFilter || r.name.toLowerCase().includes(sideFilter) || r.members.some((m) => m.toLowerCase().includes(sideFilter)));
      const nodes: HTMLElement[] = [];
      if (topTab === "all") {
        for (const r of shown) nodes.push(roomRow(r));
      } else {
        for (const f of FOLDERS) {
          const inF = shown.filter((r) => r.folder === f);
          const col = collapsedFolders.has(f);
          nodes.push(el("div", {
            class: `ib-folder${f === "Chats" && inF.length ? " green" : ""}`,
            onclick: () => { if (col) collapsedFolders.delete(f); else collapsedFolders.add(f); paintTree(); },
          }, el("span", { class: "ib-fcaret" }, col ? "▸" : "▾"), el("span", {}, f), inF.length ? el("span", { class: "ib-fcnt" }, String(inF.length)) : null));
          if (!col) for (const r of inF) nodes.push(roomRow(r));
        }
      }
      treeEl.replaceChildren(...nodes);
      // Sync Live Feed room selector
      feedSel.replaceChildren(
        el("option", { value: "all" }, "All Chats"),
        ...rooms.map((r) => el("option", { value: r.id, selected: feedRoom === r.id }, r.name)),
      );
    };

    const roomRow = (r: IbRoom) => {
      const on = r.id === activeId;
      const icon = r.kind === "direct" ? el("span", { class: "ib-dot-on" }, "●") : el("span", { class: "ib-dot-grp" }, "◎");
      return el("div", {
        class: `ib-room${on ? " on" : ""}`,
        onclick: () => { activeId = r.id; paintTree(); paintChat(); },
      },
        icon,
        el("span", { class: "ib-rname", title: r.name }, r.name),
        on ? el("button", {
          type: "button", class: "ib-rx", title: t("Fechar sala", "Close chat"),
          onclick: (e: Event) => {
            e.stopPropagation();
            if (rooms.length <= 1) return;
            rooms = rooms.filter((x) => x.id !== r.id);
            activeId = rooms[0].id;
            persist();
            paintAll();
          },
        }, "×") : null);
    };

    const paintChat = () => {
      const rm = currentRoom();
      chatHead.replaceChildren(
        el("span", { class: "ib-roomchip" }, rm.kind === "direct" ? el("span", { class: "ib-dot-on" }, "● ") : "◎ ", rm.name),
        el("span", { class: "ib-sp" }),
        el("span", { class: "ib-members", title: rm.members.join(", ") }, `∧ ${rm.members.length}/${rm.members.length}`),
        el("button", { type: "button", class: "ib-mini", title: "IB Search", onclick: () => openSearchModal(rm.name) }, "☰▾"),
      );

      const items: HTMLElement[] = [
        el("div", { class: "ib-histrow" }, el("button", { type: "button", class: "ib-cyanlink", onclick: () => openSearchModal(rm.name) }, "View History")),
        el("div", { class: "ib-datediv" }, el("span", {}, todayBanner())),
      ];
      for (const m of rm.messages) {
        items.push(el("div", { class: `ib-msg${m.sender === "YOU" ? " me" : ""}` },
          el("span", { class: "ib-mtime" }, m.time),
          el("span", { class: `ib-msender${m.sender === "BLOOMBERG AI" ? " ai" : ""}` }, m.sender),
          el("div", { class: "ib-mbody" },
            m.quote ? el("div", { class: "ib-mquote" }, `❝ ${m.quote}`) : null,
            el("span", {}, ...richText(v, m.text))),
          el("span", { class: "ib-macts" },
            el("button", { type: "button", class: "ib-mini", title: t("Responder com citação", "Quote reply"), onclick: () => { quoteReply = `@${m.sender}`; paintQuoteBar(); compose.focus(); } }, "❝"),
            el("button", { type: "button", class: `ib-mini${m.starred ? " star" : ""}`, title: t("Marcar", "Star"), onclick: () => { m.starred = !m.starred; persist(); paintChat(); } }, m.starred ? "★" : "☆")),
        ));
      }
      chatLog.replaceChildren(...items);
      chatLog.scrollTop = chatLog.scrollHeight;
      v.subtitle(rm.name);
      v.status({ source: "Instant Bloomberg", base: `${rooms.length} ${t("salas", "chats")} · ${rm.messages.length} msgs`, badge: "fresh", badgeText: "IB" });
    };

    const paintFeed = () => {
      const allMsgs: { room: IbRoom; m: IbMessage }[] = [];
      for (const rm of rooms) {
        if (feedRoom !== "all" && rm.id !== feedRoom) continue;
        for (const m of rm.messages) {
          if (feedClearedAt && Number(m.id.replace(/\D/g, "")) < feedClearedAt) continue;
          if (feedFilter && !`${m.sender} ${m.text} ${rm.name}`.toLowerCase().includes(feedFilter)) continue;
          allMsgs.push({ room: rm, m });
        }
      }
      allMsgs.reverse();
      feedBody.replaceChildren(
        el("div", { class: "ib-feed-hist" },
          el("button", { type: "button", class: "ib-cyanlink", onclick: () => openSearchModal() }, "Click here to search for Historical Content")),
        ...allMsgs.slice(0, 40).map(({ room, m }) => el("div", {
          class: "ib-frow",
          onclick: () => { activeId = room.id; paintTree(); paintChat(); },
        },
          el("span", { class: "ib-ftime" }, m.time),
          el("span", { class: "ib-fsender" }, m.sender),
          el("span", { class: "ib-ftext" }, m.text),
          el("span", { class: "ib-froom" }, room.name))),
      );
    };

    // ---- Modal 1: Instant Bloomberg - New Chat (Image 1)
    function openNewChatModal() {
      const recipients = ["ROBERT HAYES"];
      let persistent = true;
      let scope: "cross" | "internal" = "cross";

      const nameIn = el("input", { class: "ib-m-white", value: "Terminal Essentials", spellcheck: "false" }) as HTMLInputElement;
      const descIn = el("textarea", { class: "ib-m-amber-ta", placeholder: "", spellcheck: "false" }) as HTMLTextAreaElement;
      const recIn = el("input", { class: "ib-m-recin", placeholder: t("Adicionar contato…", "Add recipient…"), spellcheck: "false" }) as HTMLInputElement;
      const recRow = el("div", { class: "ib-m-recbar" });

      const paintRecs = () => {
        recRow.replaceChildren(
          ...recipients.map((name) => el("span", { class: "ib-m-pill" },
            el("span", { class: "ib-dot-on" }, "●"),
            ` ${name} `,
            el("button", { type: "button", onclick: () => { const i = recipients.indexOf(name); if (i >= 0) recipients.splice(i, 1); paintRecs(); } }, "×"))),
          recIn,
        );
      };
      recIn.addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "Enter" && recIn.value.trim()) {
          e.preventDefault();
          recipients.push(recIn.value.trim().toUpperCase());
          recIn.value = "";
          paintRecs();
        }
      });
      paintRecs();

      const persCk = el("input", { type: "checkbox", checked: true }) as HTMLInputElement;
      persCk.onchange = () => { persistent = persCk.checked; };

      const rCross = el("input", { type: "radio", name: "ibscope", checked: true }) as HTMLInputElement;
      const rInt = el("input", { type: "radio", name: "ibscope" }) as HTMLInputElement;
      rCross.onchange = () => { scope = "cross"; };
      rInt.onchange = () => { scope = "internal"; };

      const close = () => modalHost.replaceChildren();
      const start = () => {
        const title = nameIn.value.trim();
        if (!title) { nameIn.focus(); return; }
        const id = `room_${Date.now()}`;
        const folder: FolderId = scope === "internal" ? "Internal" : "Chats";
        const newRm: IbRoom = {
          id,
          name: title,
          folder,
          kind: "group",
          persistent,
          internalOnly: scope === "internal",
          description: descIn.value.trim(),
          members: [...recipients, "YOU"],
          messages: [{
            id: `m${Date.now()}`,
            sender: "SYSTEM",
            time: nowClock(),
            date: todayShort(),
            text: `${title} created (${scope === "internal" ? "Internal-Only Forum" : "Cross-Firm Chat"})${descIn.value.trim() ? ` — ${descIn.value.trim()}` : ""}.`,
          }],
        };
        rooms.push(newRm);
        activeId = id;
        persist();
        close();
        paintAll();
      };

      for (const x of [nameIn, descIn]) {
        x.addEventListener("keydown", (ev) => {
          const e = ev as KeyboardEvent;
          e.stopPropagation();
          if (e.key === "Escape") close();
          if (e.key === "Enter" && x === nameIn) { e.preventDefault(); start(); }
        });
      }

      const dlg = el("div", { class: "ib-modal ib-newchat", role: "dialog", "aria-label": "Instant Bloomberg - New Chat" },
        el("div", { class: "ib-mtitle" }, el("span", {}, "Instant Bloomberg - New Chat"), el("button", { type: "button", class: "ib-mclose", onclick: close }, "×")),
        el("div", { class: "ib-mbody-dlg" },
          el("div", { class: "ib-mh1" }, "Start New IB Chat"),
          el("label", { class: "ib-mcheck" }, persCk, el("span", { class: "ib-amber" }, "Make Persistent"), el("span", { class: "ib-muted" }, " Autostart, history for added users "), el("span", { class: "ib-qmark" }, "?")),
          el("label", { class: "ib-mradio" }, rCross, el("span", { class: "ib-amber" }, "Cross-Firm Chat"), el("span", { class: "ib-muted" }, " Less history, fewer features")),
          el("label", { class: "ib-mradio" }, rInt, el("span", { class: "ib-amber" }, "Internal-Only Forum"), el("span", { class: "ib-muted" }, " More history, more features")),
          recRow,
          el("div", { class: "ib-mgrid" },
            el("label", { class: "ib-mlbl" }, "Chat Name ", el("span", { class: "ib-req" }, "*")),
            nameIn,
            el("label", { class: "ib-mlbl" }, "Chat Description"),
            descIn),
          el("details", { class: "ib-mopts" },
            el("summary", {}, "Chat Options"),
            el("div", { class: "ib-muted", style: { padding: "4px 12px" } }, t("Histórico salvo localmente em pbb.ib.rooms.", "History persisted locally in pbb.ib.rooms."))),
          el("div", { class: "ib-mfoot" },
            el("button", { type: "button", class: "ib-gbtn primary", onclick: start }, "Start Chat"),
            el("button", { type: "button", class: "ib-gbtn", onclick: close }, "Cancel")),
        ));

      modalHost.replaceChildren(el("div", { class: "ib-backdrop", onclick: (e: Event) => { if (e.target === e.currentTarget) close(); } }, dlg));
      nameIn.focus();
      nameIn.select();
    }

    // ---- Modal 2: IB Search (Images 2 & 3)
    function openSearchModal(initialIn?: string) {
      let q = "";
      let userPill = "";
      let inPill = initialIn ?? "";
      let onlyStarred = false;
      let hasOpen = false;
      let hasFilterText = "";
      const hasSelected = new Set<AttachKind | "any">();

      const close = () => modalHost.replaceChildren();
      const sIn = el("input", { class: "ib-s-in", placeholder: t("Buscar usuários, salas ou palavras-chave…", "Search users, rooms or keywords…"), spellcheck: "false" }) as HTMLInputElement;
      const pillHost = el("div", { class: "ib-s-bar" });
      const autoBox = el("div", { class: "ib-s-auto", hidden: true });
      const hasPop = el("div", { class: "ib-has-pop", hidden: true });
      const resBox = el("div", { class: "ib-s-res" });

      const paintPills = () => {
        fill(pillHost,
          userPill ? el("span", { class: "ib-m-pill" }, `user: ${userPill} `, el("button", { type: "button", onclick: () => { userPill = ""; paintSearch(); } }, "×")) : null,
          inPill ? el("span", { class: "ib-m-pill" }, `in: ${inPill} `, el("button", { type: "button", onclick: () => { inPill = ""; paintSearch(); } }, "×")) : null,
          sIn,
          el("button", { type: "button", class: "ib-s-clr", title: "Clear", onclick: () => { q = ""; userPill = ""; inPill = ""; sIn.value = ""; hasSelected.clear(); paintSearch(); } }, "⊗"),
        );
      };

      const paintHasPop = () => {
        hasPop.hidden = !hasOpen;
        if (!hasOpen) return;
        const flt = el("input", { class: "ib-has-flt", value: hasFilterText, placeholder: "Filter List", spellcheck: "false" }) as HTMLInputElement;
        flt.addEventListener("input", () => { hasFilterText = flt.value.trim().toLowerCase(); paintHasPop(); });
        flt.addEventListener("keydown", (e) => e.stopPropagation());
        const list = HAS_TYPES.filter(([, label]) => !hasFilterText || label.toLowerCase().includes(hasFilterText));
        hasPop.replaceChildren(
          flt,
          ...list.map(([k, label]) => {
            const cb = el("input", { type: "checkbox", checked: hasSelected.has(k) }) as HTMLInputElement;
            cb.onchange = () => { if (cb.checked) hasSelected.add(k); else hasSelected.delete(k); paintResults(); };
            return el("label", { class: "ib-has-item" }, cb, " ", label);
          }),
          el("div", { class: "ib-has-foot" }, el("span", { class: "ib-cyanlink", onclick: () => { hasOpen = false; paintHasPop(); } }, "Browse All Types...")),
        );
      };

      const paintAuto = () => {
        if (!q || userPill) {
          autoBox.hidden = true;
          return;
        }
        const ql = q.toLowerCase();
        const users = DIRECTORY.filter((u) => u.name.toLowerCase().includes(ql) || u.firm.toLowerCase().includes(ql)).slice(0, 7);
        const rms = rooms.filter((r) => r.name.toLowerCase().includes(ql)).slice(0, 5);
        autoBox.hidden = false;
        fill(autoBox,
          el("div", { class: "ib-auto-sec" }, "Keywords"),
          el("div", { class: "ib-auto-row on", onclick: () => { autoBox.hidden = true; paintResults(); } }, el("b", {}, q), el("span", { class: "ib-amber" }, "Exact Match")),
          el("div", { class: "ib-auto-row", onclick: () => { autoBox.hidden = true; paintResults(); } }, el("b", {}, `${q}*`), el("span", { class: "ib-amber" }, "Partial Match")),
          users.length ? el("div", { class: "ib-auto-sec" }, "user") : null,
          ...users.map((u) => el("div", { class: "ib-auto-row", onclick: () => { userPill = u.name; q = ""; sIn.value = ""; autoBox.hidden = true; paintSearch(); } },
            el("span", {}, u.name), el("span", { class: "ib-amber" }, u.firm))),
          rms.length ? el("div", { class: "ib-auto-sec" }, "in") : null,
          ...rms.map((r) => el("div", { class: "ib-auto-row", onclick: () => { inPill = r.name; q = ""; sIn.value = ""; autoBox.hidden = true; paintSearch(); } },
            el("span", {}, r.name), el("span", { class: "ib-amber" }, `Group Chat (${r.members[0] ?? "IB"})`))),
        );
      };

      const paintResults = () => {
        const rows: { room: IbRoom; m: IbMessage }[] = [];
        const ql = q.toLowerCase();
        for (const rm of rooms) {
          if (inPill && !rm.name.toLowerCase().includes(inPill.toLowerCase())) continue;
          for (const m of rm.messages) {
            if (userPill && !m.sender.toLowerCase().includes(userPill.toLowerCase())) continue;
            if (onlyStarred && !m.starred) continue;
            if (hasSelected.size) {
              const atts = m.attachments ?? [];
              const ok = hasSelected.has("any") ? atts.length > 0 : [...hasSelected].some((k) => k !== "any" && atts.includes(k));
              if (!ok) continue;
            }
            if (ql && !`${m.sender} ${m.text} ${rm.name}`.toLowerCase().includes(ql)) continue;
            rows.push({ room: rm, m });
          }
        }
        rows.reverse();
        resBox.replaceChildren(...(rows.length ? rows.map(({ room, m }) => el("div", {
          class: "ib-srow",
          onclick: () => { activeId = room.id; close(); paintTree(); paintChat(); },
        },
          el("span", { class: "ib-sdate" }, m.date),
          el("span", { class: "ib-stime" }, m.time),
          el("span", { class: "ib-ssender" }, m.sender),
          el("span", { class: "ib-sstar" }, m.starred ? "★" : "☆"),
          el("span", { class: `ib-stxt${m.url ? " url" : ""}` }, m.text),
          el("span", { class: "ib-sroom" }, room.name)))
          : [el("div", { class: "ib-empty" }, t("Nenhuma mensagem encontrada.", "No matching messages found."))]));
      };

      const paintSearch = () => { paintPills(); paintAuto(); paintResults(); };

      sIn.addEventListener("input", () => { q = sIn.value.trim(); paintAuto(); paintResults(); });
      sIn.addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "Escape") close();
        if (e.key === "Enter") { autoBox.hidden = true; paintResults(); }
      });

      const hasBtn = el("button", { type: "button", class: "ib-gbtn", onclick: () => { hasOpen = !hasOpen; autoBox.hidden = true; paintHasPop(); } }, "Has ▾");
      const starBtn = el("button", { type: "button", class: "ib-gbtn", title: "Starred only", onclick: () => { onlyStarred = !onlyStarred; starBtn.classList.toggle("on", onlyStarred); paintResults(); } }, "★");

      const filterBar = el("div", { class: "ib-s-fbar" },
        el("button", {
          type: "button", class: "ib-gbtn",
          onclick: (e: Event) => openMenu(e.currentTarget as HTMLElement, [
            { label: "All Rooms", checked: !inPill, run: () => { inPill = ""; paintSearch(); } },
            ...rooms.map((r) => ({ label: r.name, checked: inPill === r.name, run: () => { inPill = r.name; paintSearch(); } })),
          ], { plain: true }),
        }, "In ▾"),
        hasBtn,
        starBtn,
        el("button", { type: "button", class: "ib-gbtn" }, "All Keywords ▾"),
        el("button", { type: "button", class: "ib-gbtn" }, "Sent & Received ▾"),
        el("button", { type: "button", class: "ib-gbtn" }, "Last 60 days ▾"),
      );

      const dlg = el("div", { class: "ib-modal ib-search-dlg", role: "dialog", "aria-label": "IB Search" },
        el("div", { class: "ib-mtitle" }, el("span", {}, "IB Search"), el("button", { type: "button", class: "ib-mclose", onclick: close }, "×")),
        pillHost,
        filterBar,
        el("div", { class: "ib-s-stage" }, resBox, autoBox, hasPop),
      );

      modalHost.replaceChildren(el("div", { class: "ib-backdrop", onclick: (e: Event) => { if (e.target === e.currentTarget) close(); } }, dlg));
      paintSearch();
      sIn.focus();
    }

    const paintAll = () => {
      paintHeaderTabs();
      paintTree();
      paintChat();
      paintNewsBar();
      paintFeed();
    };
    paintAll();
  },
});
