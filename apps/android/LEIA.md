# Aplicativos Android

Três aplicativos do mesmo projeto: **Will Painel** (dono), **Central WB** (fornecedor) e **E&A Superações** (marca exclusiva).
Cada um abre a página da nuvem numa janela própria (Trusted Web Activity), então o que muda na nuvem já vale neles. Só é preciso montar
de novo se mudar nome, ícone, cor ou endereço.

## Publicar

1. Suba `APP_VERSAO` em `.github/workflows/apps-android.yml` (o número interno do Android sai dele).
2. GitHub > Actions > Apps Android > Run workflow, na `main`. Ele monta, assina, abre num Android de mentira e publica.
3. Endereços fixos: `willpdv.com.br/baixar/android/painel`, `/central` e `/ea`.

## Assinatura

A chave não fica guardada em lugar nenhum: `tools/chave_android.py` a calcula, na máquina do GitHub, a partir do segredo
`PDV_ATUALIZACAO_CHAVE`. A mesma semente dá sempre a mesma chave, então quem já instalou consegue atualizar. O site confirma os
aplicativos em `/.well-known/assetlinks.json` (`backend/aplicativos.py`); sem isso o Android mostra a barra de endereço.

## Play Store

Exige a conta de desenvolvedor no nome do dono (US$ 25, uma vez, com documento). Conta pessoal nova precisa de 12 testadores por
14 dias antes de abrir ao público. Na loja quem assina é o Google: copie a impressão digital que o painel de lá mostra para a variável
`PDV_ANDROID_DIGITAIS` do Render.

## Cliente novo com aplicativo próprio

Acrescente um `flavor` em `app/build.gradle` (nome, cor, endereço com `?marca=`), os ícones por `tools/gerar_icones_app.py` e o pacote
em `backend/aplicativos.py`.
