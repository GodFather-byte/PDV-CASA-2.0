'use strict';
/* WhatsApp e Claude: contatos liberados, aviso de fechamento e autorização do conector. Usa api(), elemento(), executar()
   e aviso() do app.js. */
let conectorAtual=null,conectorEditando=null,conectorPedido='';

function erroConector(texto){$('conectorAviso').textContent=texto||'';$('conectorAviso').hidden=!texto;}
function mudarConector(botao,acao){erroConector('');executar(botao,async()=>{try{const r=await acao();if(r&&r.contatos)mostrarConector(r);}catch(e){erroConector(e.message);throw e;}});}

function situacaoDoEnvio(e){
  if(e.entrega==='failed')return 'não entregue';
  if(e.entrega==='read')return 'lida';
  if(e.entrega==='delivered')return 'entregue';
  return {enviando:'enviando',pendente:'vai tentar de novo',enviado:'enviada',incerto:'sem confirmação',falhou:'não saiu'}[e.situacao]||e.situacao;
}

function editarContato(c){
  conectorEditando=c?c.id:null;
  $('conectorContatoTitulo').textContent=c?'Alterar '+c.nome:'Liberar um contato';
  $('contatoNome').value=c?c.nome:'';$('contatoNumero').value=c?c.numero:'';$('contatoAceitou').checked=false;
  for(const m of $('contatoLojas').querySelectorAll('input'))m.checked=!!c&&c.lojas.includes(m.value);
  $('contatoCancelar').hidden=!c;
  if(c)$('contatoNome').focus();
}

function mostrarConector(d){
  conectorAtual=d;
  $('conectorLigado').checked=d.conector_ligado;$('conectorLerTodas').checked=d.ler_todas;$('fechamentoLigado').checked=d.fechamento_ligado;
  $('conectorLimiteHora').value=d.limite_hora;$('conectorLimiteDia').value=d.limite_dia;
  $('conectorEndereco').value=d.endereco;
  $('conectorEstado').textContent=d.conectado?'· Claude conectado':'· nenhum Claude conectado';
  $('conectorDesconectar').hidden=!d.conectado;
  if(!d.meta_configurada)erroConector('Falta o token ou o ID do número da Meta no Render. Sem eles nada é enviado.');
  $('modeloNome').textContent=d.modelo.nome;$('modeloTexto').textContent=d.modelo.texto;

  const nomes=new Map(d.lojas.map(l=>[l.chave,l.nome])),lista=$('conectorContatos');
  lista.replaceChildren();
  for(const c of d.contatos){
    const item=elemento('article',null,'item'),botoes=elemento('div',null,'acoes');
    const alterar=elemento('button','Alterar','secundario'),pausar=elemento('button',c.ativo?'Pausar':'Liberar de novo','secundario'),apagar=elemento('button','Apagar','secundario');
    for(const b of [alterar,pausar,apagar])b.type='button';
    alterar.onclick=()=>editarContato(c);
    pausar.onclick=()=>mudarConector(pausar,()=>api('/conector/contatos',{id:c.id,nome:c.nome,numero:c.numero,lojas:c.lojas,ativo:!c.ativo,aceitou:true}));
    apagar.onclick=()=>{if(apagar.dataset.certeza){mudarConector(apagar,()=>api('/conector/contatos/'+c.id+'/apagar',{}));return;}apagar.dataset.certeza='1';apagar.textContent='Apagar mesmo';};
    botoes.append(alterar,pausar,apagar);
    item.append(elemento('strong',c.nome+(c.ativo?'':' (pausado)')),elemento('small',c.numero),
      elemento('p',c.lojas.length?'Recebe o fechamento de '+c.lojas.map(l=>nomes.get(l)||l).join(', ')+'.':'Não recebe fechamento.'),botoes);
    lista.append(item);
  }
  if(!d.contatos.length)lista.append(elemento('p','Nenhum contato liberado. Sem contato, ninguém recebe mensagem.'));

  $('contatoLojas').replaceChildren();
  for(const l of d.lojas){
    const rotulo=elemento('label',null,'opcao'),marca=elemento('input');
    marca.type='checkbox';marca.value=l.chave;rotulo.append(marca,' '+l.nome);$('contatoLojas').append(rotulo);
  }
  editarContato(null);

  $('conectorEnvios').replaceChildren();
  for(const e of d.envios){
    const item=elemento('article',null,'item');
    item.append(elemento('strong',e.para+' · '+situacaoDoEnvio(e)),elemento('small',data(e.em)+' '+e.em.slice(11,16)+' · '+(e.origem==='conector'?'pelo Claude':'fechamento automático')));
    if(e.detalhe)item.append(elemento('p',e.detalhe));
    $('conectorEnvios').append(item);
  }
  if(!d.envios.length)$('conectorEnvios').append(elemento('p','Nada foi enviado por aqui ainda.'));
}

async function carregarConector(){erroConector('');mostrarConector(await api('/conector'));}

/* O Claude chega em /central/#conector=... Depois de entrar, a central mostra o pedido. Nada sai sem o Autorizar. */
async function verPedidoConector(){
  const achado=/^#conector=([A-Za-z0-9._-]+)$/.exec(location.hash);
  if(!achado)return;
  history.replaceState(null,'',location.pathname);
  try{
    await vista('conector');
    const r=await api('/conector/pedido',{pedido:achado[1]});
    conectorPedido=achado[1];$('conectorDestino').textContent=r.destino;$('conectorPedido').hidden=false;
    $('conectorAutorizar').focus();
  }catch(e){erroConector(e.message);}
}

$('conectorAutorizar').onclick=()=>mudarConector($('conectorAutorizar'),async()=>{const r=await api('/conector/autorizar',{pedido:conectorPedido});conectorPedido='';$('conectorPedido').hidden=true;location.assign(r.destino);});
$('conectorRecusar').onclick=()=>{conectorPedido='';$('conectorPedido').hidden=true;aviso('Nada foi autorizado.');};
$('conectorSalvar').onclick=()=>mudarConector($('conectorSalvar'),async()=>{const r=await api('/conector/config',{conector_ligado:$('conectorLigado').checked,ler_todas:$('conectorLerTodas').checked,fechamento_ligado:$('fechamentoLigado').checked,limite_hora:Number($('conectorLimiteHora').value),limite_dia:Number($('conectorLimiteDia').value)});aviso('Salvo.');return r;});
$('conectorDesconectar').onclick=()=>mudarConector($('conectorDesconectar'),async()=>{const r=await api('/conector/desconectar',{});aviso('O Claude perdeu o acesso.');return r;});
$('conectorNumero').onclick=()=>mudarConector($('conectorNumero'),async()=>{
  const r=await api('/conector/numero',{});
  $('conectorNumeroResposta').textContent=[r.nome,r.numero,r.na_api?'na API oficial':'fora da API oficial',r.no_aplicativo?'também no aplicativo WhatsApp Business':'sem o aplicativo',r.qualidade&&'qualidade '+r.qualidade].filter(Boolean).join(' · ');
  $('conectorNumeroResposta').hidden=false;
});
$('conectorCopiar').onclick=()=>executar($('conectorCopiar'),async()=>{await navigator.clipboard.writeText($('conectorEndereco').value);aviso('Endereço copiado.');});
$('modeloCopiar').onclick=()=>executar($('modeloCopiar'),async()=>{await navigator.clipboard.writeText($('modeloTexto').textContent);aviso('Texto copiado.');});
$('contatoCancelar').onclick=()=>editarContato(null);
$('conectorContato').onsubmit=e=>{e.preventDefault();mudarConector(e.submitter,async()=>{
  const lojas=[...$('contatoLojas').querySelectorAll('input:checked')].map(m=>m.value),corpo={nome:$('contatoNome').value,numero:$('contatoNumero').value,lojas,aceitou:$('contatoAceitou').checked};
  if(conectorEditando!==null)corpo.id=conectorEditando;
  const r=await api('/conector/contatos',corpo);aviso('Contato salvo.');return r;
});};
