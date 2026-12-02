# Handoff de 02/12/2026: landing pública do WillPDV (branch `cursor/landing-willpdv-849c`)

- O site em `/` e `/site` virou uma landing escura (tipografia Instrument, hero com terminal Three.js). Preços, WhatsApp `5511927382887`, teste grátis, checkout, termos, privacidade e o schema continuam os mesmos. Nenhuma variável de ambiente mudou.
- A cena (`backend/site_web/cena.js` + `cena-webgl.js`) e o scroll (`movimento.js`, GSAP, ScrollTrigger, Lenis) só baixam em aparelho capaz. Sem WebGL, com `prefers-reduced-motion`, rede 2G ou pouca memória, fica a foto `/site/balcao.webp`. Tudo é arquivo local: o CSP não deixa CDN.
- Fonte da cena: `backend/site_web/fonte/cena.mjs`. Para reempacotar, com `three@0.170.0` instalado ao lado do fonte: `esbuild cena.mjs --bundle --format=esm --minify --outfile=../cena-webgl.js`. Licenças em `backend/site_web/LICENCAS.txt`.
- Termos, privacidade e retorno usam o mesmo CSS, no tema claro. Rotas da API não mudaram.
- Este PR não faz merge nem deploy.
