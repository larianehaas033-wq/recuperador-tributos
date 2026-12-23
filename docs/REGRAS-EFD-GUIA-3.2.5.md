# Regras da EFD ICMS/IPI usadas pelo Fiscal TekHaas (Guia Prático 3.2.5, leiaute 020)

Resumo de referência para não reler o Guia a cada erro do PVA. Fonte: Guia Prático da EFD ICMS/IPI versão 3.2.5
(gov.br/sped). Sem dados de clientes.

## Onde as regras estão no programa
| Regra | Arquivo |
|---|---|
| Campos de 236 registros (nome, tipo N/C, tamanho, tamanho fixo, decimais, valores válidos) | `codigo/backend/app/rules/leiaute_efd.json` (conferido em `Validador._leiaute`, códigos `LEIAUTE_<REG>_<CAMPO>`) |
| Filhos do C100 permitidos por modelo | `MODELOS_FILHO` em `validador_sped.py` |
| Tabela CEST do PVA (SPEDFISCAL_GLOBAL COD_CEST, versão 18, com vigência) | `codigo/backend/app/rules/cest_sped.txt` |
| Código de receita do E116 por UF | `cod_rec_ok` em `validador_sped.py` |
| Municípios IBGE | `codigo/backend/app/rules/municipios_ibge.json` |

Registros fora da conferência genérica de leiaute (o número de campos no Guia diverge do usado pelo programa ou
a tabela do Guia não é sequencial): 0015, 0500, C113, C114, C191, C197, E111, E116. O campo 17 do C100 também fica de
fora dos valores válidos.

## Arquivo
- ISO-8859-1 (Latin-1), sem BOM, primeira linha `|0000|`. O PVA recusa outro formato ("0000 não encontrado").
- Números com vírgula decimal e sem separador de milhar. Datas em DDMMAAAA.
- Bloco 9: o 9900 conta cada registro, o 9999 conta as linhas.

## C100: situação do documento (COD_SIT, tabela 4.1.2)
- 00/01/06/07/08: documento completo.
- 02 (cancelado), 03 (cancelado extemporâneo): **Exceção 1**. Só REG, IND_OPER, IND_EMIT, COD_MOD, COD_SIT, SER,
  NUM_DOC e CHV_NFE. Nenhum filho.
- 04 (denegado), 05 (inutilizado): descontinuados desde 01/2023. Não são escriturados (a nota sai do arquivo).
- O programa nunca troca sozinho uma chave inválida para 05: a escolha é feita na tela.

### Nota de terceiro em saída (IND_OPER 1, IND_EMIT 1)
- Guia 3.2.4, C100 campo 03 e Exceção 7: vai com COD_SIT 08, e o PVA continua mostrando a advertência "Documento fiscal
  emitido por terceiros deverá ter indicador de operação = Zero". Ela não impede a validação (Domínio, solução 11046).
- O programa grava 08 na nota de entrada do fornecedor que desfaz ou troca uma compra (decisão de 23/12/2026).
- Trocar só o IND_OPER para 0, mantendo o ICMS, está errado: o débito vira crédito e a guia cai o dobro do valor.
- Em SC, quem devolve, sendo contribuinte, emite a própria nota (RICMS/SC, Anexo 6, art. 76). Orientar o cliente.

### Bem em comodato (fornecedor em 5.908/6.908)
- O programa lança em x908 (CFOP próprio do comodato), sem crédito, CST x90 quando a nota veio tributada.
- Na tela dá para escolher x949, outras entradas (pedido de 23/12/2026): também sem crédito, e a cópia corrigida não volta.

## Filhos do C100 por modelo
- **Exceção 2, NF-e própria (mod 55, IND_EMIT 0)**: só C100 + C190 (+ C101, C105, C110-C116, C120, C185, C191, C195,
  C197). C170 só quando a nota tem C176, C177, C180 ou C181. Sem isso o C170 sai e o C190 fica valendo
  (erro `C170_NFE_PROPRIA`). Os itens para corrigir vêm do XML.
- **Exceção 9, NFC-e (mod 65)**: só C100, C185, C190, C191, C195 e C197. Nada de C170.
- C140/C141 (fatura): só no modelo 01. C160: 01 e 04. C165, C172, C174, C179: só 01.
- Mensagem do PVA "registro não deve ser informado para o modelo do Registro Pai" = filho fora desta tabela.

## C190 e C170
- C190 agrupa por CST + CFOP + alíquota. VL_OPR, VL_BC_ICMS e VL_ICMS somam os itens (C170 ou XML).
- CST 20/70: VL_RED_BC é preenchido (valor da mercadoria menos a base). CST 20 sem redução: trocar o CST ou
  informar a base reduzida (só na entrada).
- CST 40/41/50/60: base, alíquota e ICMS zerados.
- Alíquota zero com CST tributado: advertência `ALIQ_ICMS_ZERO` (o PVA avisa; conferir a nota).
- CFOP: 1/2/3 na entrada, 5/6/7 na saída. 5 e 1 = mesma UF; 6 e 2 = outra UF.

## E110, E116 e guias
- Débitos = E110 campos 2 a 5; créditos = campos 6 a 9; saldo credor anterior = 10; deduções = 12;
  ICMS a recolher = 13; saldo credor a transportar = 14.
- Soma dos E116 = ICMS a recolher + débitos especiais.
- **SC, COD_REC (E116 campo 5)**: 9 dígitos, 4 da receita + 5 da classe de vencimento (Portaria SEF 287/2011).
  Ex.: 1449 ICMS normal, 1473 ICMS-ST: `144910111`. O programa lembra o código usado por CNPJ.
- ST: E200/E210/E250. DIFAL/FCP: E300/E310/E316.

## Cadastros
- 0200: CEST precisa existir na tabela do PVA e estar vigente no período. CEST inexistente (ex.: 0000000) é apagado.
- 0150: CNPJ com 14 posições ou CPF com 11 (nunca os dois). Município pela tabela IBGE.
- 0190: unidade sem uso sai do arquivo.

## Mês da nota e cruzamento com a SEFAZ no Validar SPED (`sefaz_sped.py`)
- Entrada: vai no mês em que a mercadoria chegou; emitida em 31 e recebida no dia 1º é nota regular do mês seguinte
  (Perguntas Frequentes da EFD ICMS/IPI 7.9, item 3.1.1).
- Saída: pelo mês da emissão ou da saída, conforme a lei do Estado (item 3.2.1). Pela emissão, com saída depois do fim do
  período, o DT_E_S fica vazio.
- Nota própria: vale o que foi autorizado. A saída que falta é lançada e base/ICMS ficam iguais, com desfazer.
- Entrada que falta: só com confirmação, nota a nota, com a data de chegada.
- Nota de entrada emitida pelo fornecedor (CFOP 1/2/3 do emitente) não é venda da empresa: devolução vai como saída com débito;
  mercadoria recusada fica fora, com a compra. Sempre com confirmação.
- Item da compra x item da SEFAZ: casa pelo número com o valor da mercadoria, sozinho ou somado a IPI, ST e outras despesas
  (muitos sistemas escrituram assim). CST 00/20/51, alíquota e base seguem a nota; IPI que ficou fora do valor entra no item e
  no total só quando é exatamente o que falta para fechar.
- Comodato (5.908/6.908 do fornecedor): entra em 1.908/2.908, sem base e sem crédito, na data da chegada, porque o bem é
  emprestado e não é compra. CST da nota quando já é sem imposto (x40, x41, x50); se veio tributado, x90. Produto novo no 0200 com
  TIPO_ITEM 99. O Guia e as Perguntas Frequentes 7.9 não têm regra própria de comodato; não testado no PVA.
- Venda que o próprio fornecedor desfez com nota de entrada (CFOP 1/2), sem a compra lançada: as duas ficam fora, sem perguntar.
- Uso e consumo com crédito (autorizado pela Lariane, 22/12/2026): item que já veio em x556/x407 e não foi vendido perde o
  crédito sozinho, embalagem incluída (RICMS/SC, art. 82, I); o que aparece em vendas volta para revenda (x102/x403) com o
  crédito da nota. Os dois têm desfazer. Sem saber o que foi vendido, continua como lista para confirmar.
- ICMS do mês (regra da Lariane, 22/12/2026): o esperado pela SEFAZ é o ICMS total das saídas da empresa (NF-e e NFC-e das
  planilhas), sem descontar crédito. As saídas têm de bater, sem tolerância; nas entradas, a diferença
  entre emissão e entrada é normal e aparece explicada. Com esse número ela avalia os créditos das
  entradas (destacado, o que sai por motivo, aceito) e chega à guia: débitos menos créditos aceitos.
- CFOP e CST item por item (regra da Lariane, 22/12/2026; avaliacao_itens.py): cada item das planilhas da SEFAZ é comparado com a
  regra. Nenhuma correção muda o ICMS das saídas.
  - NF-e própria: CST e CFOP errados mudam no SPED, com desfazer e aviso de CC-e (Perguntas Frequentes 7.9, item 11.1.8.1:
    a nota é escriturada já com as alterações da carta de correção). CST 90 não é trocado.
  - NFC-e: não tem CC-e. O SPED segue a nota autorizada; o erro vira orientação para o cadastro do produto.
  - Compra (CST do declarante, item 1.11.1): fornecedor com ST em x102 vai para x403; venda do fornecedor lançada como devolução
    (x202) vira compra; bonificação lançada como compra vira x910.
  - Imposto destacado a mais fica no débito e vai para "Para orientar o cliente", com nota, valor e como emitir. Quando a regra do
    produto tem confiança média (12% da Seção II, carne temperada, massa fresca), a lista pede confirmação.
- Meses anteriores (SPED importados ou já validados): entrada cuja chave está num SPED ASSINADO de mês anterior foi lançada em dobro e
  sai sozinha, com desfazer. Produto em x556 que entrou 2 ou mais vezes nos meses anteriores, sempre como revenda, volta
  para revenda. Item que já veio em x556 com CST 90 e sem crédito não é mexido.
- Compra com ST e crédito: RICMS/SC, art. 34, II, veda, salvo art. 23-A do Anexo 3.
  Exceções (texto lido em 22/12/2026): matéria-prima ou material secundário de indústria com produto tributado; produção
  agropecuária; exportação; ativo permanente; transporte interestadual/intermunicipal; refeição de bar/restaurante com saída
  tributada; estoque de mercadoria excluída do regime. § 2º: furto, roubo, extravio ou deterioração dão crédito só do imposto
  retido por ST, conforme o art. 180 do Anexo 5 (não lido). Bebida para revenda em supermercado não entra em nenhuma.
  O programa tira sozinho (Lariane, 22/12/2026), CST x60, no CFOP 1.403 e em outros com CST de ST (1.910, 2.403). Item em 1.403 que veio sem ST (CST 00/20) e é
  vendido com débito vai para 1.102 e mantém o crédito. "Desfazer" na tela devolve tudo e fica
  guardado por empresa.
- Crédito das compras (regra da Lariane, 22/12/2026): o ICMS segue o destacado na nota, inclusive em bonificação (1.910) e outras
  entradas (1.949). O programa iguala sozinho, com desfazer, quando os itens do SPED são os da nota (mesmo número e valor).
  Ficam sem o crédito: uso e consumo e ativo (x556, x407, x551, x406) e mercadoria com ST. Fornecedor do Simples não é mexido (o
  crédito vai por ajuste). As sugestões pela regra (cesta básica, 12%) só avisam na compra.

## Crédito de fornecedor do Simples Nacional em SC (22/12/2026)
- Forma: C170/C190 com CST x90, sem base, alíquota e ICMS; depois do C190, C195 (observação do 0460) + um C197 por produto,
  código SC10000099 (desde 05/2022; antes dele o programa não mexe). Soma no E110, campo 07 (VL_AJ_CREDITOS).
  Fontes: SEF/SC, Perguntas Frequentes, item 1.7.1; Tabela 5.3 de SC; RICMS/SC, art. 29, § 5º.
- DCIP tipo 2, subtipo 92 = soma dos C197 SC10000099 (tabelas da DCIP da SEF/SC). O crédito não pode ficar também no C190.
- Valor: vCredICMSSN do item; sem ele (ou zerado), o texto do infCpl e do infAdFisco; "não gera direito a crédito" no texto vence o pCredSN; sem XML, o que está no SPED, conferido com a
  alíquota do fornecedor no último SPED assinado. CSOSN 102/202: sem crédito. Teto usado na leitura do texto: 5%.
- Domínio: a página do leiaute de importação (suporte.dominioatendimento.com, código 6725) lê base, alíquota e ICMS do C197 quando
  o acumulador tem "Crédito na aquisição de empresa do Simples Nacional", mas cita o código SC10000034. Não confirmado com
  SC10000099. O E111 não foi achado nesse leiaute.

## Troca de bem em comodato (2.1.29)
- A nota de entrada do fornecedor só desfaz uma compra emitida ANTES dela (data; no mesmo dia e série, o número). A chave
  referenciada, quando existe, vale mais que o valor igual.
- Nota só de comodato (x908/x909) nunca é casada por valor: levar o bem velho e deixar o novo gera duas notas parecidas.
- Retorno de comodato emitido pelo fornecedor fica fora do SPED do cliente (sem ICMS) e vira orientação: quem devolve, sendo
  contribuinte, emite a nota em 5.909/6.909. Texto específico de SC sobre comodato não foi lido; a base é a regra geral de
  devolução (RICMS/SC Anexo 6, art. 76, pela Lefisc) e a descrição do CFOP.

## Itens das compras x itens da SEFAZ (2.1.29, regra trocada na 2.1.31)
- 2.1.31, regra em vigor (contadora, 23/12/2026): o produto do SPED (código, descrição, unidade, quantidade, 0200) fica o do cliente. O
  programa só compara com a nota (mesmo produto, NCM, quantidade, valor) e mostra a diferença; sozinho, corrige só o valor do item.
  Usar o item da nota é escolha na tela, uma ou várias notas de uma vez. As trocas feitas pela 2.1.29 e 2.1.30 voltam sozinhas. O texto
  abaixo descreve a troca, que hoje só acontece por escolha.
- Regra da contadora (23/12/2026): o SPED reflete a nota da SEFAZ, inclusive o produto, e o programa troca sozinho, com desfazer por nota.
- C170, campo 04 (DESCR_COMPL): descrição do item como no documento fiscal. O complemento que o sistema já trazia fica depois dela.
- 0200: o código é da empresa e um código não pode servir a produtos diferentes. Item em produto errado vai para o cadastro com o mesmo
  código de barras ou para um novo, "<8 dígitos do CNPJ do fornecedor>-<código do fornecedor>", sempre o mesmo código em todos os meses.
- É o mesmo produto quando o código de barras bate; sem ele, pelo NCM e pelo nome. Na dúvida, cadastro novo com os dados da nota.
- O NCM do 0200 segue a nota. Notas do mês que discordam entre si, ou produto do inventário (H010, K200): só o item que discorda ganha
  cadastro próprio. A troca é feita depois das regras das vendas, para não mexer no ICMS das saídas.
- Unidade da nota: entra no 0190 e, se não é a do 0200, no 0220 com o fator que o SPED já usava. Fica a unidade do SPED quando a nota diz
  UN para uma caixa ou fardo e o cadastro também é em UN: trocar mudaria a quantidade em estoque.
- Quantidade, valor do item e VL_DOC: os da nota (duplicata e litros arredondados são os casos comuns).
- Uso e consumo, revenda e ST: decididos pelo produto certo; se o NCM é o mesmo, valem as vendas do cadastro antigo.

## Compra do mês anterior fora do SPED entregue (2.1.29)
- Compra emitida no mês anterior, que não está no SPED ASSINADO daquele mês (nem pela chave, nem por fornecedor e número) nem no deste
  mês, entra sozinha neste, na data do dia 1º (a SEFAZ não informa a entrada; a tela permite mudar) e com desfazer.
- Ficam fora: cancelada, venda desfeita pelo fornecedor, retorno de comodato e o que a pessoa mandou deixar fora.
- Sem o SPED assinado do mês anterior, nada é lançado: a tela avisa. Precisa também da planilha de itens (ou XML) daquele mês.

## Espaço no início ou no fim do campo (2.1.30)
- O PVA dá ERRO: "Campo não pode conter espaços em branco no início nem no final". Aparece quando um texto é cortado no limite.
- O programa aponta (CAMPO_ESPACO), corrige em qualquer campo e garante de novo na hora de gravar o TXT.
