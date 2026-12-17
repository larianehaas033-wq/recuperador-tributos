# Recuperador de Tributos: arquitetura (versão 1.0)

Sistema local para auditoria de arquivos fiscais e identificação de créditos de PIS, COFINS e ICMS
pagos a maior ou não aproveitados nos últimos 60 meses. Roda inteiro no computador da usuária, sem
servidor externo.

## 1. Decisões de arquitetura

| Proposta original | Adotado | Motivo |
|---|---|---|
| Backend Python (FastAPI) | FastAPI | Mantido. API local em 127.0.0.1. |
| Pandas/Polars | Polars | Agrupamentos e filtros em grandes volumes. |
| PostgreSQL | SQLite | Banco embutido no programa: nada para instalar, backup é copiar um arquivo. O esquema é o mesmo (ver `sistema/app/schema.sql`). |
| Redis + Celery | Fila interna (ThreadPoolExecutor) | Um usuário só; importações e análises rodam em segundo plano sem serviço extra. |
| React/Next.js + Tailwind + Recharts | React + Vite + Tailwind + Recharts | Next.js exige servidor Node; Vite gera arquivos estáticos servidos pelo próprio FastAPI. |
| Excel e PDF | openpyxl e fpdf2 | Excel com memória de cálculo completa; PDF de resumo para o cliente. |

Janela própria: o programa abre no Microsoft Edge em modo aplicativo (sem barra de endereço), que
já vem em todo Windows 10/11. Python 3.12 portátil vai junto na pasta, então não há instalação.

## 2. Estrutura de pastas

```
RecuperadorTributos/
├── python/                         Python 3.12 portátil + bibliotecas (Lib/site-packages)
├── sistema/
│   ├── launcher.py                 sobe a API, abre a janela, atualiza a base ao abrir
│   ├── frontend_dist/              interface (React compilado)
│   └── app/
│       ├── main.py                 rotas da API
│       ├── config.py, db.py, schema.sql
│       ├── importador.py           grava SPED e XML no banco (sem duplicar, retificadora substitui original)
│       ├── updater.py              Selic (BCB), pacote de regras, monitoramento de leis
│       ├── parsers/
│       │   ├── sped_common.py      leitura de linhas, números, datas, tipo do arquivo
│       │   ├── efd.py              EFD-Contribuições e EFD ICMS/IPI
│       │   └── nfe_xml.py          NF-e/NFC-e, eventos de cancelamento, pastas e .zip
│       ├── engine/
│       │   ├── comum.py            Credito, prazo de 5 anos, Selic
│       │   ├── pis_cofins.py       MotorPisCofins
│       │   ├── icms.py             MotorIcms (inclui cruzamento XML x SPED)
│       │   └── runner.py           orquestra, aplica limites e grava
│       ├── rules/
│       │   ├── regras_base.json    NCMs, CFOPs, teses, fundamentos, roteiros
│       │   ├── fontes_oficiais.json
│       │   └── loader.py
│       └── reports/relatorios.py   Excel e PDF
├── atualizar_base.py               usado pela tarefa diária do Windows
├── Abrir Recuperador de Tributos.vbs
└── Criar atalho na Area de Trabalho.vbs
```

Dados do usuário: `%LOCALAPPDATA%\RecuperadorTributos` (banco, relatórios, regras atualizadas, log).

## 3. Modelo de dados

Tabelas principais (DDL completo em `sistema/app/schema.sql`):

- `empresas`: CNPJ, raiz do CNPJ (agrupa filiais), UF, regime (lido do registro 0110), atividade.
- `arquivos_sped`: cada arquivo importado, com hash SHA-256 (evita duplicidade) e finalidade.
- `notas_fiscais`: cabeçalho de documento (C100 do SPED ou XML), com chave e situação de cancelamento.
- `itens_nota`: itens com NCM, CFOP, CST de ICMS/PIS/COFINS, bases e valores (C170, C181/C185, C191/C195, XML).
- `apuracoes`: M200/M600 (PIS/COFINS a recolher) e E110 (ICMS).
- `tabela_ncm_regras`: espelho da base de regras (o arquivo JSON é a fonte).
- `analises` e `creditos_identificados`: resultado, com valor apurado, parte restituível, saldo credor,
  valor corrigido, natureza, via, fundamento, confiança e prazo.
- `revisoes_ncm`: decisões da usuária (confirmar/descartar NCM por tese e cliente).
- `selic`, `atualizacoes`, `fontes_monitoradas`: atualização diária e trilha de auditoria.

## 4. Regras implementadas

PIS/COFINS (EFD-Contribuições):
1. Revenda de monofásico com CST tributado (deveria ser 04). Leis 10.147/2000, 10.485/2002, 13.097/2015, 9.718/1998.
2. Venda de alíquota zero com CST tributado (deveria ser 06). Leis 10.865/2004 e 10.925/2004.
3. ICMS destacado na base das saídas (Tema 69 do STF; Pareceres SEI 7.698/2021 e 14.483/2021).
   Quando a EFD está consolidada (C180/C181), estima pelos XMLs.
4. Compras para revenda/insumo sem crédito (CST 70, 98, 99; e 73 quando o NCM não é de alíquota zero).
   Exclui monofásicos para revenda (STJ, Tema 1.093) e compras de pessoa física. Desde 05/2023 a base
   do crédito exclui o ICMS (Lei 14.592/2023).
5. Riscos: crédito sobre monofásico, ICMS na base do crédito após 05/2023, CST 04/06 sem regra.

ICMS (EFD ICMS/IPI + XMLs):
1. Produto que entrou com ST (CST 10/30/60/70 ou CSOSN 201/202/203/500) e saiu com ICMS próprio destacado.
2. Venda a consumidor abaixo da base presumida da ST (STF, Tema 201), por produto e mês, com unidade conferida.
3. Alíquota aplicada acima da interna da UF.
4. Cruzamento XML x SPED: ICMS destacado maior que o escriturado, nota de compra não escriturada,
   nota de venda não escriturada (risco).

Cálculo:
- Limite do recolhido: em PIS/COFINS, o que reduz a contribuição só vira restituição até o valor do
  campo 13 do M200/M600; débito indevido é alocado antes do crédito extemporâneo; o resto é saldo credor.
- Selic: acumulada do mês seguinte ao pagamento até o mês anterior à análise, mais 1%
  (Lei 9.250/1995, art. 39, § 4º). Créditos escriturais não são corrigidos.
- Prazo de 5 anos: do pagamento (restituição) ou da emissão (crédito). CTN, art. 168.
- Confiança: ALTA (regra objetiva), MEDIA (enquadramento ou destinação a confirmar), BAIXA (indício).
  Totais principais só somam ALTA e MEDIA.

## 5. Cadastro tributário sugerido (versão 1.2)

Para cada produto do cliente (cadastro 0200 e itens vendidos), o programa sugere e compara com o que o
cliente usa hoje:
- CST de PIS/COFINS (01, 04 ou 06), pelas mesmas regras e provas das teses de recuperação;
- CST de ICMS (regime normal) e CSOSN (Simples Nacional): 060/500 quando há compra do produto com ST,
  000/102 nos demais casos; a origem vem do CST das compras;
- CST de IBS/CBS e cClassTrib, pela tabela oficial (Informe Técnico 2025.002 v1.71) e pelos anexos da
  LC 214/2025 com as alterações da LC 227/2026: Anexo I (200003), XV (200014), VII (200034), VIII (200035),
  IV (200030), XII (200004), XIII (200007), saúde menstrual art. 147 (200013), medicamentos art. 133
  (200032) e soros/vacinas (200053); sem enquadramento, 000001;
- NBS: só para serviços.
Divergências entre o uso atual (XMLs de venda e EFD) e o sugerido aparecem em destaque.

## 6. Atualização da base

- Ao abrir o programa (se a última atualização tem mais de 20 h), pelo botão "Atualizar agora" e por
  tarefa diária do Agendador do Windows (07:30).
- Selic: API do Banco Central, série SGS 4390.
- Leis monitoradas: o texto oficial (Planalto, Sefaz/SC) é baixado e comparado com a versão anterior;
  mudança gera alerta "revisar regras" e entra como aviso em toda análise até ser marcada como revisada.
- Pacote de regras: se um endereço for configurado, a versão nova do JSON é validada e instalada.
- Cada análise registra a versão das regras, a data da última atualização e a Selic usada.

## 7. Testes

`backend/tests/test_motor.py` monta EFD-Contribuições, EFD ICMS/IPI e XMLs com valores conhecidos e
confere cada tese, o limite do recolhido, a Selic e a não duplicidade de importação.

## Consulta de NCM (versão 1.5.0)

Tela "Consulta de NCM": tributação de IBS, CBS e Imposto Seletivo de qualquer NCM, para qualquer empresa.

- Base: `app/rules/tabela_rfb.json`, gerada por `build/tabela_rfb.py` a partir do repositório oficial
  ReceitaFederal/calculadora-rtc-regime-regular (Portaria Cotec nº 342/2026). Contém NCM, cClassTrib, reduções,
  vínculos NCM × cClassTrib com o texto dos anexos da LC 214/2025, alíquotas de referência e Imposto Seletivo.
  Atualização: o pacote de regras aponta a versão da tabela (`tabela_rfb`) e o programa baixa
  `regras/tabela_rfb.json` quando muda.
- Motor: `engine/consulta_ncm.py`. Cálculo igual ao da Calculadora (CalculoCbsIbsService/ArredondamentoUtils):
  alíquota efetiva com 4 casas, base e tributo com 2 casas, arredondamento meio-par. Conferido com os casos de
  teste da própria Receita (`tests/test_consulta_ncm.py`).
- Lote: `engine/consulta_lote.py`. Planilha (.xlsx/.csv com coluna NCM) ou XMLs; nos XMLs refaz o IBS/CBS de cada
  item e compara com a nota (cálculo e cClassTrib). Saída em Excel.
- 1.5.1: alíquotas de 2027 que a base da Calculadora ainda não traz entram pelo complemento de `build/tabela_rfb.py`
  (CBS 10,4% = 10,5% da Resolução do Senado nº 61/2026 − 0,1 ponto do art. 347 da LC 214; IBS 0,05% + 0,05%,
  art. 344). Quando a base oficial trouxer o ano, vale a da base. A tela e o lote usam 2027 como ano de referência.
- 1.5.3: catálogo de produtos (`engine/catalogo.py`, tabela `catalogo_produtos`). As planilhas e XMLs da consulta em
  lote trazem descrições reais; os produtos novos (descrição + NCM válido) são oferecidos para salvar (todos,
  escolhidos ou nenhum) ou salvos sozinhos se a opção "salvar automaticamente" estiver ligada. A busca por nome usa
  o catálogo primeiro, e planilhas sem NCM recebem o NCM do catálogo (descrição exata ou mesmo código).

## Acesso pela rede e usuários (versão 1.6.0)

- `app/auth.py`: usuários (senha só como hash PBKDF2-SHA256 com sal), sessões por cookie HttpOnly de 12 horas,
  bloqueio de 10 minutos após 5 senhas erradas, administrador x usuário comum, senha provisória trocada no
  primeiro acesso. Sem usuário cadastrado, só o próprio computador entra (uso individual, como antes).
- `app/main.py` (middleware `controle_de_acesso`): exige login quando há usuários; rotas só de administrador
  (configurações, exclusões, catálogo, usuários, atualização do programa); rotas que abrem pasta ou janela no
  servidor (selecionar, importar por caminho, abrir pasta) só no próprio computador. De outro computador, os
  arquivos vão por envio (upload) e os relatórios por download.
- `app/rede.py` e `launcher.py --servidor`: modo servidor na porta 8765, escutando na rede, sem janela, iniciado
  com o Windows (atalho em Inicializar do usuário) e com a porta liberada no Firewall só para rede privada/domínio
  (o Windows pede confirmação de administrador). O atalho do programa no servidor abre a janela no servidor que
  já está rodando; fechar a janela não derruba o servidor. Não fica exposto à internet.
- 1.7.0: escolha do código certo na Consulta de NCM (cClassTrib e NCM por produto), gravada por cliente
  (`engine/correcoes.py`, tabela `correcoes_produtos`: CNPJ do emitente + descrição + NCM informado). Na próxima
  consulta o produto vem como Certo/confirmado. "Gerar planilha para o cliente" monta o que muda no cadastro (NCM,
  cClassTrib e CST, base legal) e a mensagem pronta. Aviso de NCM que não combina com a descrição pelo dicionário
  `sinonimos_ncm`. O XML da nota nunca é alterado (assinatura digital e cópia da SEFAZ).
- 1.8.0: Precificação (`engine/precificacao.py`, tabelas `prec_clientes` e `prec_grupos`). Custo da nota de entrada
  (XML: vProd − desconto + frete, seguro, outras, IPI e ICMS-ST; créditos de ICMS e de IBS/CBS) ou digitado; preço
  pelo markup sobre o preço de venda (ICMS, DAS, IRPJ/CSLL presumidos, comissão, cartão e margem); IBS e CBS de 2027
  por fora sobre (preço − ICMS) com a redução do cClassTrib do produto (correção confirmada do cliente ou sugestão
  da tabela oficial). Regimes: Simples (IBS/CBS no DAS; CBS/IBS da compra viram custo), Simples híbrido, Presumido e
  Real (IRPJ/CSLL estimados sobre o lucro). Margem por cliente e grupo de produto (prefixo de NCM mais específico).

## 1.9.0 — Decisão pela lei (menos "Conferir")
- `ibs_cbs.decisoes` (regras_base.json): para cada cClassTrib condicional, palavras que confirmam, que afastam e que deixam dúvida, com padrão por NCM, motivo e base legal. `consulta_ncm._decidir` aplica antes de mandar conferir: se a lei resolve pela descrição, fica CERTO com "Aplicada a lei pela descrição: ...".
- Fontes usadas: LC 214/2025 Anexos I, IV, V, VI, VII, VIII, IX e XV (texto da tabela oficial), art. 172 (combustíveis); RIPI art. 4º, IV (acondicionamento = industrialização, para afastar "in natura"); IN MAPA 71/2020 (cream cheese) e 53/2000 (petit suisse) como queijos frescos não maturados; Anexo I item do pão francês alcança pré-mistura/massa 1901.20.10 e 1901.20.90.
- Alerta de NCM vira só aviso (não muda a situação) e só dispara quando o produto está no começo da descrição, o capítulo é outro e não há palavra de produto preparado.
- Lote real de 6.979 produtos (supermercado): de 2.153 para conferir → 26.

## 1.9.1 — Listas analisadas
- Cada lote guarda nome, arquivos de origem, data e resumo. `listar_lotes`, `reanalisar` (usa os arquivos originais; se sumiram, os produtos gravados; não pergunta o catálogo de novo) e `excluir_lote` (apaga o lote e a pasta uploads/ncm-* enviada).
- Rotas: GET /api/ncm/lotes, POST /api/ncm/lotes/{lote}/reanalisar, DELETE /api/ncm/lotes/{lote}. Tela: "Listas analisadas" e botão "Analisar de novo".

## 1.9.3 — Servidor se atualiza sozinho
- `launcher._auto_atualizar(porta, servidor)`: além de verificar a versão a cada 30 min, renova regras/tabelas uma vez por dia com o programa aberto (antes só ao abrir). No modo servidor, se houver versão nova, baixa e reinicia sozinho entre 2h e 5h (config `programa_automatico`, padrão ligado). Os computadores da rede usam o programa do servidor pelo navegador, então não precisam atualizar.

## 1.9.4 — Janela de atualização do servidor
- Versão nova do programa no servidor: seg a sex, entre 8h e 9h, até 3 tentativas (8h00, 8h20, 8h40) se a anterior falhar (`launcher.hora_de_tentar`). O laço roda a cada 5 min; a verificação de versão e a renovação diária das regras seguem a cada 30 min.

## 1.9.5 — Janela sem tela antiga em cache
- `abrir_janela` abre `/?v=<versão>`: o Edge não reaproveita o index.html guardado de uma versão anterior (caso real: servidor com backend 1.9.4 mostrando a tela da 1.3.3).

## 1.9.6 — Firewall do servidor
- Regra de entrada da porta 8765 passa a valer em qualquer perfil de rede, restrita a `-RemoteAddress LocalSubnet` (caso real: servidor com a rede marcada como Pública, outros computadores com página de erro). Remove também regras de BLOQUEIO de entrada do pythonw.exe do programa, criadas quando alguém cancela o aviso do Windows.

## 1.9.7 — Consulta de NCM pelo SPED
- `consulta_lote.ler_sped`: .txt que começa com |0000| é lido como SPED (Fiscal ou Contribuições): produtos do 0200 (código, descrição, NCM), todos os tipos de item (1.9.8); emitente = CNPJ do 0000. Para no início do bloco C/A. CSV ilegível agora dá mensagem em português.

## 1.9.9 — Tipo do item do SPED
- O 0200 traz o TIPO_ITEM; a consulta mostra a etiqueta "SPED: 07 - Uso e consumo" (07, 08, 09 em vermelho), filtro "Uso e consumo / ativo no SPED" e coluna "Tipo do item no SPED (0200)" na planilha completa.

## 2.0.0 — Notas do SPED e troca de NCM com aviso
- `ler_sped` junta, por COD_ITEM, as notas do bloco C (C100 + C170: número, série, modelo, data, entrada/saída, participante do 0150, chave). Tela: "ver notas (n)"; planilha para o cliente: coluna "Notas com o produto (SPED)" e aba "Notas com os produtos". NFC-e e cupom não têm C170 no SPED, então não aparecem.
- Troca de NCM em qualquer produto (inclusive "Certo"), com prévia `POST /api/ncm/previa`: NCM inexistente (erro), descrição que não combina, NCM atual já certo pela análise, mudança de capítulo/posição, mudança do tratamento de IBS/CBS; o cClassTrib vem das opções do NCM novo.

## 2.0.2 — Atalho com ícone nos outros computadores
- `GET /api/rede/atalho` (público) devolve "Criar atalho Fiscal - TekHaas.vbs": baixa `/fiscal.ico` do servidor para %LOCALAPPDATA%\FiscalTekHaas e cria na Área de Trabalho um .lnk do Edge em modo app (`--app=http://IP:8765/`) com o ícone; sem Edge, um .url com IconFile. Link na tela de login quando acessado pela rede. Manifest web com ícones 192/512 para "Instalar como aplicativo".

## 2.0.5 — Planilhas .xls
- `_linhas_planilha` identifica o arquivo pelo conteúdo: xlsx (PK), xls antigo (xlrd 2.0.1 levado em app/_vendor, puro Python), planilha XML 2003 e tabela HTML salvas como .xls. Usa a aba que tem NCM/Descrição no cabeçalho (não só a primeira).

## 2.0.6 — Sugerir NCM e tabela com rolagem própria
- `sugerir_ncm` (POST /api/ncm/sugerir): catálogo, NCMs vigentes com o mesmo começo do NCM informado (quando inválido) e busca pela descrição; cada sugestão com descrição (com o "pai" quando é "Outros"), motivo e tratamento de IBS/CBS. Botão "Sugerir NCM" nas linhas com NCM inválido ou suspeito e dentro da edição de NCM.
- Tabelas da Consulta e da Precificação ficam numa área com altura da tela e cabeçalho fixo: a barra horizontal aparece sem precisar descer até o fim da lista.

## 2.0.8 — Barra lateral que acompanha a leitura
- `ui.TabelaRolavel`: a tabela rola para os lados com uma barra própria grudada no pé da tela (sticky bottom dentro do `main`), sincronizada com a tabela; a barra nativa da tabela fica escondida. Usada na Consulta de NCM (vários produtos) e nas entradas da Precificação. A rolagem vertical volta a ser a da página.

## 2.0.9 — Tabela cabe na tela
- A coluna "O que conferir" (texto longo, deixava as linhas altas e a tabela larga) virou um "o que conferir / base legal" embaixo de cada produto, que abre o texto na largura toda. A tabela da Consulta de NCM cabe em telas de 1280 px sem rolar para os lados.

## 2.1.0 — Arrastar a tabela para os lados
- `TabelaRolavel`: com a tabela mais larga que a tela, clicar e arrastar em qualquer ponto (fora de campos, botões e links) move a tabela para os lados (cursor de mãozinha); a barra grudada no pé da tela segue junto.
