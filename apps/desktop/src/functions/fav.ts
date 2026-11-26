// FAV: the favourite commands (shell/favorites.ts keeps them; the ☆ button beside the command line, Options › Favorites and Ctrl+Shift+1…9 run them).
import { register } from "../command";
import { renderFavorites } from "../shell/favorites";

register({
  name: "FAV",
  title: ["Favoritos", "Favorites"],
  usage: "FAV",
  help: [
    "Comandos favoritos (speed keys): clique ou <n> <GO> executa; Ctrl+Shift+1…9 executam os nove primeiros de qualquer lugar. Adicione pelo botão ☆ ao lado da linha de comando (ou Opções › Favoritos; comando do painel ativo) e organize em Gerenciar favoritos.",
    "Favourite commands (speed keys): click or <n> <GO> runs one; Ctrl+Shift+1…9 run the first nine from anywhere. Add them from the ☆ button beside the command line (or Options › Favorites; the active panel's command) and arrange them in Manage favourites.",
  ],
  render: renderFavorites,
});
