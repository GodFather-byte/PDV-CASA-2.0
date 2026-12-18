/* Guarda só a casca da página. Pedido, Pix e foto sempre vêm do caixa. */
const CACHE = "will-totem-2";
const SHELL = ["./index.html", "./app.js", "./estilo.css", "./manifest.json", "./icone-192.png", "./icone-512.png"];

self.addEventListener("install", (evento) => {
  evento.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", (evento) => {
  evento.waitUntil(caches.keys().then((chaves) => Promise.all(
    chaves.filter((chave) => chave !== CACHE).map((chave) => caches.delete(chave))
  )).then(() => self.clients.claim()));
});

self.addEventListener("fetch", (evento) => {
  const url = new URL(evento.request.url);
  if (evento.request.method !== "GET" || url.pathname.includes("/api/") || url.pathname.includes("/foto/")) {
    return;
  }
  evento.respondWith(fetch(evento.request).then((resposta) => {
    const copia = resposta.clone();
    caches.open(CACHE).then((cache) => cache.put(evento.request, copia));
    return resposta;
  }).catch(() => caches.match(evento.request)));
});
