# Handoff de 02/12/2026: landing pública do WillPDV (branch `cursor/landing-willpdv-849c`)

- O site em `/` e `/site` virou uma landing escura (tipografia Instrument, hero com terminal Three.js). Preços, WhatsApp `5511927382887`, teste grátis, checkout, termos, privacidade e o schema continuam os mesmos. Nenhuma variável de ambiente mudou.
- A cena (`backend/site_web/cena.js` + `cena-webgl.js`) e o scroll (`movimento.js`, GSAP, ScrollTrigger, Lenis) só baixam em aparelho capaz. Sem WebGL, com `prefers-reduced-motion`, rede 2G ou pouca memória, fica a foto `/site/balcao.webp`. Tudo é arquivo local: o CSP não deixa CDN.
- Fonte da cena: `backend/site_web/fonte/cena.mjs`. Para reempacotar, com `three@0.170.0` instalado ao lado do fonte: `esbuild cena.mjs --bundle --format=esm --minify --outfile=../cena-webgl.js`. Licenças em `backend/site_web/LICENCAS.txt`.
- Termos, privacidade e retorno usam o mesmo CSS, no tema claro. Rotas da API não mudaram.
- A branch já inclui a main com a versão 1.14.37 (vigia de travamento e caixa mais leve). Este PR não faz merge nem deploy.

# Handoff de 02/12/2026: versão 1.14.37, caixa mais leve e vigia de travamento (branch `caixa-leve-vigia-travamento`)

- Queixa do dono: às vezes o caixa trava nos produtos e é preciso fechar e abrir de novo. Os erros da nuvem não mostram nada: travamento não vira exceção. Por isso a primeira peça é o vigia.
- `src/core/vigia_travamento.py`: a tela bate o ponto a cada 1 s (QTimer em `App._tela_viva`); uma thread confere e, com a tela parada há mais de 8 s, grava em `logs/travamento_pendente.json` a pilha da thread da tela (da chamada mais interna para fora, caminhos só dentro do programa). Quando a tela volta, vira um aviso `warning` / módulo `travamento` na fila `erros_caixa` (sobe no lote da nuvem) e o arquivo some. Programa fechado travado: a próxima abertura registra "fechado travado". Suspensão do PC não conta. Ligado em `App._ligar_vigia_travamento` só com os serviços habilitados (não em banco de memória/testes); parado no `finalizar`.
- Ver os episódios: `python scripts/ver_erros_caixa.py --nivel warning` (módulo `travamento`).
- `src/ui_qt/caixa.py`: escolher na lista de produtos achados fecha a lista (popup que prende o teclado) ANTES das perguntas do lançamento (gelada/natural, partes, opções, cascos, senha). A lista calcula a bandeira 2 uma vez só.
- `src/controllers/caixa_controller.py` `itens()`: as partes de todos os itens numa consulta (antes, uma por item).
- `src/database/rede.py` `tolerar_queda`: depois de uma queda da ligação com o principal, as atualizações automáticas param juntas por 15 s (`PAUSA_QUEDA_S`), em vez de cada relógio esperar até 4 s por endereço a cada volta.
- Testes: `tests/test_vigia_travamento.py`, `tests/test_rede_tolerar_queda.py` (ajustado à pausa), `tests/test_qt_busca_produto.py::test_lista_fecha_antes_da_pergunta_do_lancamento`.
- Só vale nos caixas depois de uma versão publicada. Publicar depende do sim do dono.
- Próximo passo: com a versão nas lojas, olhar os avisos `travamento` e atacar o ponto que a pilha mostrar.
