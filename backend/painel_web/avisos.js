/* Liga e desliga a notificação neste aparelho. Serve ao painel do dono e à central: quem usa passa o registro do service
 * worker e a função que fala com a nuvem. Nada é pedido ao navegador antes do toque do usuário. */
(function () {
  "use strict";

  const iphone = /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const instalado = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

  function motivoDeNaoTer() {
    if ("serviceWorker" in navigator && "PushManager" in window && "Notification" in window) return "";
    if (iphone && !instalado) {
      return "No iPhone, primeiro instale: no Safari, toque em Compartilhar e em Adicionar à Tela de Início. Abra pelo ícone novo e volte aqui.";
    }
    return "Este navegador não recebe notificações. Use o Chrome, o Edge ou o Firefox atualizados.";
  }

  function bytes(base64) {
    const texto = atob((base64 + "=".repeat((4 - base64.length % 4) % 4)).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(texto, (c) => c.charCodeAt(0));
  }

  async function inscricao() {
    const registro = await navigator.serviceWorker.getRegistration();
    return registro ? registro.pushManager.getSubscription() : null;
  }

  async function ligar(chave, enviar) {
    const permissao = await Notification.requestPermission();
    if (permissao !== "granted") throw new Error("O aparelho bloqueou as notificações. Libere nas configurações do navegador, em Notificações, e tente de novo.");
    const registro = await navigator.serviceWorker.ready;
    let atual = await registro.pushManager.getSubscription();
    if (atual) await atual.unsubscribe();                // pode ser de uma chave antiga
    try {
      atual = await registro.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(chave) });
    } catch (_) { throw new Error("O navegador não conseguiu ligar as notificações agora. Confira a internet e tente de novo."); }
    await enviar("/ligar", atual.toJSON());
  }

  async function desligar(enviar) {
    const atual = await inscricao();
    if (!atual) return;
    await enviar("/desligar", { endpoint: atual.endpoint });
    await atual.unsubscribe();
  }

  /** `botao`, `teste` e `situacao` são elementos da página; `enviar(caminho, corpo)` sem corpo é leitura. */
  async function montar({ botao, teste, situacao, enviar, aoLer }) {
    async function pintar(texto) {
      const falta = motivoDeNaoTer();
      let ligado = false, dados = null;
      if (!falta) ligado = !!(await inscricao().catch(() => null)) && Notification.permission === "granted";
      try { dados = await enviar(""); } catch (erro) { situacao.textContent = erro.message; return; }
      if (aoLer) aoLer(dados);
      botao.hidden = !!falta || !dados.chave;
      botao.textContent = ligado ? "Desligar neste aparelho" : "Ligar neste aparelho";
      botao.dataset.ligado = ligado ? "1" : "";
      teste.hidden = !ligado;
      situacao.textContent = texto || falta || (!dados.chave ? "Os avisos ainda não estão prontos no servidor."
        : ligado ? "Ligado neste aparelho." : dados.aparelhos ? "Desligado aqui. Ligado em outro(s) " + dados.aparelhos + " aparelho(s)." : "Desligado.");
    }
    botao.onclick = async () => {
      botao.disabled = true;
      let texto = "";
      try {
        if (botao.dataset.ligado) await desligar(enviar);
        else {
          await ligar((await enviar("")).chave, enviar);
          await enviar("/teste", {});
          texto = "Ligado. Mandei um aviso de teste: ele deve aparecer em instantes.";
        }
      } catch (erro) { texto = erro.message; }
      await pintar(texto);
      botao.disabled = false;
    };
    teste.onclick = async () => {
      teste.disabled = true;
      try { await enviar("/teste", {}); situacao.textContent = "Aviso de teste enviado."; }
      catch (erro) { situacao.textContent = erro.message; }
      teste.disabled = false;
    };
    await pintar();
  }

  window.AvisosWill = { montar };
})();
