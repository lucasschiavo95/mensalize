// Modo claro/escuro. Carrega antes do CSS e sem defer, para a página não piscar na cor errada.
// Sem escolha guardada, não marca nada: vale o modo do aparelho (color-scheme no CSS).
// A escolha fica no navegador (localStorage), então vale por aparelho.
const Tema = {
  CORES: { claro: "#ffffff", escuro: "#182030" }, // barra do navegador; igual a --color-superficie

  escolhido() {
    try {
      const guardado = localStorage.getItem("tema");
      return guardado in this.CORES ? guardado : "";
    } catch {
      return ""; // navegador sem armazenamento (ex.: modo restrito)
    }
  },

  atual() {
    return document.documentElement.dataset.tema || (matchMedia("(prefers-color-scheme: dark)").matches ? "escuro" : "claro");
  },

  aplicar(tema) {
    if (tema) document.documentElement.dataset.tema = tema;
    else delete document.documentElement.dataset.tema;
    document.querySelectorAll("meta[name=theme-color]").forEach((meta) => {
      meta.content = this.CORES[tema || (meta.media.includes("dark") ? "escuro" : "claro")];
    });
  },

  escolher(tema) {
    try {
      if (tema) localStorage.setItem("tema", tema);
      else localStorage.removeItem("tema");
    } catch {
      // sem armazenamento, vale só nesta página
    }
    this.aplicar(tema);
  },
};
Tema.aplicar(Tema.escolhido());
