// FAV: the favourite commands (shell/favorites.ts keeps them; ★ FAV in the top bar and Ctrl+Shift+1…9 run them).
import { register } from "../command";
import { renderFavorites } from "../shell/favorites";

register({
  name: "FAV",
  title: ["Favoritos", "Favorites"],
  usage: "FAV",
  help: [
    "Comandos favoritos (speed keys): clique ou <n> <GO> executa; Ctrl+Shift+1…9 executam os nove primeiros de qualquer lugar. Adicione pelo ★ FAV da barra de cima (comando do painel ativo) e organize em Gerenciar favoritos.",
    "Favourite commands (speed keys): click or <n> <GO> runs one; Ctrl+Shift+1…9 run the first nine from anywhere. Add them from ★ FAV in the top bar (the active panel's command) and arrange them in Manage favourites.",
  ],
  render: renderFavorites,
});
