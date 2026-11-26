// The functions of a commodity root, for right-click menus and the detail of a product (GLCO, COMM, CCRV, CT). No chart import.
import { t } from "../format";
import type { MenuItem } from "../menus";
import type { View } from "../types";

/** A bar button with a number key that is not printed ("Browse", not "95) Browse"), as on these screens. */
export const keyed = (n: number, b: HTMLElement) => { b.dataset.n = String(n); return b; };

export const unitText = (u: string) => u.replace("a.a.", t("a.a.", "p.a."));

/** The functions of a root, for right-click menus and the detail of a product. `sec`: its price series. */
export function rootCommands(v: View, o: { root?: string | null; sec?: string | null; cot?: string | null; b3?: boolean; family?: boolean }): MenuItem[] {
  const go = (code: string, label: string, cmd: string): MenuItem => ({ label: `${code}  ${label}`, run: () => v.run(cmd) });
  return [
    ...(o.sec ? [go("GP", t("Gráfico", "Chart"), `${o.sec} GP`)] : []),
    ...(o.root ? [go("CCRV", t("Curva", "Curve"), `CCRV ${o.root}`), go("CT", t("Tabela de contratos", "Contract table"), o.b3 ? `FUT ${o.root}` : `CT ${o.root}`)] : []),
    ...(o.family && o.root ? [go("CFVL", t("Valores justos", "Fair values"), `CFVL ${o.root}`)] : []),
    ...(o.sec ? [go("SEAG", t("Sazonalidade", "Seasonality"), `${o.sec} SEAG`), go("DES", t("Descrição", "Description"), `${o.sec} DES`)] : []),
    ...(o.cot ? [go("COTR", t("Posições CFTC", "CFTC positions"), `COTR ${o.cot}`)] : []),
  ];
}
