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
// (e o servidor precisa saber qual foi clicado: name="acao"); só fica esmaecido
// (veja form[data-enviando] em assets/tailwind.css).
const ESPERA_ENVIO = 10000; // ms
let prazoEnvio;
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
  clearTimeout(prazoEnvio);
  prazoEnvio = setTimeout(liberarFormularios, ESPERA_ENVIO); // rede ruim: dá para tentar de novo sem recarregar
});

function liberarFormularios() {
  document.querySelectorAll("form[data-enviando]").forEach((form) => delete form.dataset.enviando);
}

// Interromper o carregamento (botão X do navegador ou Esc) libera na hora. O
// navigateerror não existe em todo navegador; onde falta, valem o Esc e o prazo acima.
if (window.navigation) navigation.addEventListener("navigateerror", liberarFormularios);
document.addEventListener("keydown", (evento) => {
  if (evento.key === "Escape") liberarFormularios();
});

// Voltar para a página pelo botão do navegador pode trazê-la da memória, ainda marcada como
// "enviando": libera de novo.
window.addEventListener("pageshow", liberarFormularios);

// Botão "Copiar" (data-copiar="id do texto"). O navegador de dentro do WhatsApp e os mais
// antigos podem recusar a área de transferência: aí tenta do jeito antigo e, se nem assim,
// deixa o texto selecionado e diz o que fazer.
document.addEventListener("click", async (evento) => {
  const botao = evento.target.closest("[data-copiar]");
  if (!botao) return;
  const alvo = document.getElementById(botao.dataset.copiar);
  botao.dataset.rotulo ||= botao.textContent;
  let copiou = true;
  try {
    await navigator.clipboard.writeText(alvo.textContent.trim());
  } catch {
    getSelection().selectAllChildren(alvo);
    copiou = document.execCommand("copy");
  }
  botao.textContent = copiou ? botao.dataset.copiado : "Segure o dedo no texto acima e toque em Copiar";
  if (copiou) setTimeout(() => (botao.textContent = botao.dataset.rotulo), 4000);
});

// Campo de senha com "Mostrar", para conferir o que foi digitado. Sem JavaScript, fica o
// campo comum.
document.querySelectorAll("input[type=password]").forEach((campo) => {
  const comFoco = document.activeElement === campo;
  const caixa = document.createElement("span");
  caixa.className = "campo-senha";
  const botao = document.createElement("button");
  campo.replaceWith(caixa);
  caixa.append(campo, botao);
  botao.type = "button";
  const rotular = (visivel) => {
    campo.type = visivel ? "text" : "password";
    botao.textContent = visivel ? "Ocultar" : "Mostrar";
    botao.setAttribute("aria-label", visivel ? "Ocultar senha" : "Mostrar senha");
  };
  rotular(false);
  botao.addEventListener("click", () => rotular(campo.type === "password"));
  // Enviada à mostra, o navegador guardaria a senha como texto comum nas sugestões
  campo.form.addEventListener("submit", () => rotular(false));
  if (comFoco) campo.focus();
});

// Modo claro/escuro (veja tema.js): o botão do topo e as opções em Configurações.
function mostrarTema() {
  const outro = Tema.atual() === "escuro" ? "claro" : "escuro";
  document.querySelectorAll("[data-tema-alternar]").forEach((botao) => {
    botao.hidden = false;
    botao.title = `Mudar para o modo ${outro}`;
    botao.setAttribute("aria-label", botao.title);
  });
  document.querySelectorAll("[data-tema-opcoes]").forEach((opcoes) => {
    opcoes.hidden = false;
    const escolhido = document.documentElement.dataset.tema || "";
    opcoes.querySelectorAll("input").forEach((opcao) => (opcao.checked = opcao.value === escolhido));
  });
}
document.addEventListener("click", (evento) => {
  if (!evento.target.closest("[data-tema-alternar]")) return;
  Tema.escolher(Tema.atual() === "escuro" ? "claro" : "escuro");
  mostrarTema();
});
document.addEventListener("change", (evento) => {
  if (!evento.target.closest("[data-tema-opcoes]")) return;
  Tema.escolher(evento.target.value);
  mostrarTema();
});
// Mudou em outra aba, no aparelho, ou a página voltou da memória do navegador
const reaplicarTema = () => {
  Tema.aplicar(Tema.escolhido());
  mostrarTema();
};
window.addEventListener("storage", reaplicarTema);
window.addEventListener("pageshow", reaplicarTema);
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", mostrarTema);
mostrarTema();
