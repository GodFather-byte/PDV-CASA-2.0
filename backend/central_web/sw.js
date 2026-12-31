/* Service worker da central: só recebe notificação. Não guarda página nem dado nenhum no aparelho. */
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (evento) => evento.waitUntil(self.clients.claim()));

// Notificação do servidor (backend/avisos_celular.py). O navegador exige mostrar alguma coisa a cada aviso que chega.
self.addEventListener("push", (evento) => {
  let dados = {};
  try { dados = evento.data ? evento.data.json() : {}; } catch (_) { /* aviso sem texto legível: mostra o padrão */ }
  evento.waitUntil(self.registration.showNotification(dados.titulo || "WillPDV", {
    body: dados.texto || "Abra o painel para ver.", icon: "/painel/icones/icone-192.png", badge: "/painel/icones/icone-192.png",
    tag: dados.marca || undefined, data: { url: dados.url } }));
});

self.addEventListener("notificationclick", (evento) => {
  evento.notification.close();
  const destino = new URL((evento.notification.data || {}).url || self.registration.scope, self.location.origin);
  if (destino.origin !== self.location.origin) return;
  evento.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((abas) => {
    const aberta = abas.find((a) => new URL(a.url).pathname.startsWith(destino.pathname));
    return aberta ? aberta.focus() : self.clients.openWindow(destino.href);
  }));
});
