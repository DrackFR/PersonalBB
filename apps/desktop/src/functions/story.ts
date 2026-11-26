// STORY (internal): one story in the news reader — what the ticker ribbon's headline and a breaking-news card open
// (storyhand.ts hands the story over). The reader is NEWS's own (storyreader.ts): headline, lead, source, time and the link to
// the outlet; nothing else is fetched. With no story handed over it says so and offers NEWS.
import { register } from "../command";
import { t } from "../format";
import { pendingStory } from "../storyhand";
import type { View } from "../types";
import { el, emptyState } from "../ui";
import { newsPrefs } from "./newsai";
import { openStory } from "./storyreader";

register({
  name: "STORY",
  title: ["Notícia", "Story"],
  usage: "(interno) STORY — a notícia escolhida na faixa de cotações ou num aviso",
  help: ["Abre uma notícia no leitor (a manchete clicada na faixa de cotações ou num aviso de notícia urgente).",
         "Opens one story in the reader (the headline clicked on the ticker ribbon or in a breaking-news notice)."],
  render(v: View) {
    const story = pendingStory<{ key: string; title: string; publisher?: string; published_at?: string | null; collected_at?: string | null }>();
    if (!story) {
      emptyState(v, "Nenhuma notícia escolhida. Clique numa manchete da faixa ou abra NEWS.", "No story chosen. Click a headline on the ribbon or open NEWS.");
      v.body.append(el("p", {}, el("button", { type: "button", class: "chip", "data-cmd": "NEWS", onclick: () => v.run("NEWS") }, t("Abrir NEWS", "Open NEWS"))));
      return;
    }
    v.status({ source: story.publisher ?? "NEWS", event: story.published_at ?? story.collected_at ?? null });
    // the reader's own list is the feed: here the list is this one story, and ◂ Voltar leads to NEWS
    v.body.replaceChildren(el("div", { class: "story-hint" }, el("button", { type: "button", class: "chip", "data-cmd": "NEWS", onclick: () => v.run("NEWS") },
      t("Todas as notícias (NEWS)", "All news (NEWS)"))));
    openStory(v, [story], 0, newsPrefs());
  },
});
