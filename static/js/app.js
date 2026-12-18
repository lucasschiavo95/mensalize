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

// Formulário com data-confirmar: pergunta antes de enviar (ex.: "Desfazer importação").
// Envio duplo: o segundo clique em "Importar" ou "Salvar", antes de a página trocar,
// é ignorado. O botão não é desativado, porque um botão desativado não vai no envio
// (e o servidor precisa saber qual foi clicado: name="acao").
document.addEventListener("submit", (evento) => {
  const form = evento.target;
  if (evento.defaultPrevented) return; // o htmx já cuida deste
  if (form.dataset.enviando) {
    evento.preventDefault();
    return;
  }
  if (form.dataset.confirmar && !window.confirm(form.dataset.confirmar)) {
    evento.preventDefault();
    return;
  }
  form.dataset.enviando = "1";
});

// Voltar para a página pelo botão do navegador a traz da memória, ainda marcada como
// "enviando": libera de novo.
window.addEventListener("pageshow", () => {
  document.querySelectorAll("form[data-enviando]").forEach((form) => delete form.dataset.enviando);
});
