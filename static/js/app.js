// Depois que o htmx troca uma linha (ex.: "Dar baixa"), o botão clicado some e o
// foco do teclado voltaria para o começo da página, sem aviso para leitores de tela.
// Aqui o foco vai para a linha nova, que é lida em voz alta ("... Paga 16/12").
document.addEventListener("htmx:afterSettle", (evento) => {
  const id = evento.detail.target && evento.detail.target.id;
  if (!id || document.activeElement !== document.body) return;
  const nova = document.getElementById(id);
  if (!nova) return;
  nova.setAttribute("tabindex", "-1");
  nova.focus();
});
