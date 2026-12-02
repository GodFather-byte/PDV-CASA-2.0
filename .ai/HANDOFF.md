# Handoff de 02/12/2026: hero 3D impossível de ignorar (branch `cursor/hero-3d-protagonista-849c`)

- No ar, a landing do #204 servia o Three.js, mas `cena.js` recusava a cena com `prefers-reduced-motion`, `saveData`, `deviceMemory <= 2` ou `hardwareConcurrency <= 2`. No Mac do dono (e no celular, se o sistema pede menos movimento) só aparecia a foto. Quando a cena rodava, era um terminal pequeno, com giro de poucos graus.
- Agora o canvas ocupa o hero inteiro. O terminal tem material físico, chão espelhado, anel e cartões dos planos girando. O mouse inclina a cena; o scroll afasta a tela da base. O celular usa a mesma cena, mais leve. A foto do balcão só entra se não houver WebGL ou a cena falhar. Com movimento reduzido o terminal aparece parado.
- Preços e WhatsApp `5511927382887` não mudaram. Sem merge e sem deploy.
- Reempacotar a cena, com `three@0.170.0` ao lado de `backend/site_web/fonte/cena.mjs`: `esbuild cena.mjs --bundle --format=esm --minify --outfile=../cena-webgl.js`.
