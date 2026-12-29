import { useMemo, useState } from 'react'

// Manual de uso do Fiscal - TekHaas. Texto simples, por objetivo ("o que eu quero fazer") e por tela.
// Ao mudar uma tela do programa, atualizar o trecho dela aqui.

const OBJETIVOS = [
  {
    id: 'pis-cofins',
    titulo: 'Recuperar PIS e COFINS pagos a mais',
    quando: 'Cliente que pagou PIS/COFINS sobre produto monofásico, de alíquota zero ou com a redução da LC 224 aplicada errado. Vale para os últimos 5 anos.',
    passos: [
      'Em "Importar arquivos", arraste a EFD-Contribuições TRANSMITIDA de cada mês (a que tem a assinatura no fim do arquivo; sem ela, baixe pelo ReceitaNet BX) e os XMLs de compra e venda. Sem XML, use as planilhas de ITENS de NF-e e de NFC-e do SAT (a planilha "só de notas" não serve).',
      'Pode mandar tudo junto, até 60 meses: o programa separa por empresa (CNPJ), por tipo e por mês.',
      'No Painel, abra a empresa. Em "Período da análise", clique no campo do período: à esquerda há atalhos (tudo o que foi importado, cada ano, últimos 12 meses); à direita, dois anos lado a lado — clique no mês inicial e no final (a faixa fica marcada; o ponto dourado indica mês com arquivo importado) e em "Aplicar". Embaixo aparece só o arquivo que falta importar para o PIS/COFINS, ou que nada falta. Se faltar, clique em "Importar o que falta".',
      'Venda fora da EFD, nota cancelada declarada como válida, NFC-e só no resumo: nada disso pede ação sua. A análise refaz o mês com todas as notas e explica cada centavo no quadro mês a mês.',
      'No quadro "PIS/COFINS mês a mês" da análise, clique no mês para abrir de onde vem o valor: em verde o que é direito do cliente (venda isenta que foi tributada, crédito que ele tinha e não tomou, compra que a EFD deixou de fora, pago a mais que o declarado...) e em vermelho o que ele usou e não devia (crédito de monofásico, venda que a EFD deixou de fora, bonificação...). Verde menos vermelho dá exatamente o "a recuperar" do mês. Linha em laranja "a conferir" é diferença que o programa ainda não sabe explicar. A compra que está no SPED Fiscal e faltou na EFD-Contribuições entra com os produtos do SPED Fiscal e as mesmas regras de crédito; nota cancelada ou emitida pela própria empresa não dá crédito. Se faltarem cupons do ECF no SPED Fiscal e na EFD de um mês, importe a EFD-Contribuições gerada pelo sistema da empresa (sem assinatura): a transmitida continua valendo e, dela, só entram as reduções Z e os itens dos cupons (linha "Cupons do ECF que faltavam"). Se o arquivo for o SPED Fiscal gerado pelo sistema, os cupons entram pelo totalizador de cada produto e o ICMS deles aparece como "ICMS a regularizar na SEFAZ", também no dossiê.',
      'Lucro Real, com a EFD-Contribuições e o SPED Fiscal do mês importados: o programa refaz sozinho o PIS/COFINS de cada mês (quadro "PIS/COFINS refeito mês a mês" na análise). Ele junta todas as notas e os cupons, inclusive os que ficaram fora da EFD, cobra a venda sem imposto que a lei tributa, dá o crédito da compra com ICMS-ST (sem a parcela da ST), trata o cigarro (2402.20.00) como substituição tributária do PIS/COFINS: venda sem imposto (CST 05) e compra sem crédito; tira o crédito sem direito (monofásico, alíquota zero, IPI, pessoa física, aluguel de pessoa física ou de veículo), soma a bonificação recebida em nota separada e a receita financeira que está só na contabilidade, e compara com o que foi pago. Importe também a ECD do ano: sem ela, receita financeira, aluguel e luz não são conferidos. Na dúvida, o programa segue a Receita, que é o menor risco.',
      'Nesse quadro, "A pedir" é o mês que entra no total; "Sem valor a pedir" é o mês em que o devido passa do pago; "Conferir antes" fica fora do total e diz o motivo (por exemplo, falta redução Z do ECF: o programa percebe pelo contador do equipamento). Clique no mês para ver o que estava diferente. Se aparecer a pergunta "Quem recebe o aluguel da loja?", responda: sem resposta, o crédito fica fora. A conta de luz sem crédito aparece embaixo como estimativa, fora do total.',
      'Na aba "Dossiê e contrato" da análise: o cadastro da empresa vem dos arquivos do cliente (SPED Fiscal, EFD e ECD) e pode ser corrigido; os dados da contabilidade são cadastrados uma vez e valem para todas as empresas. O botão "Baixar dossiê (PDF)" junta identificação, valores mês a mês, o ponto a ponto com a lei, os achados de cada mês, as pendências e o roteiro de transmissão. O contrato vem preenchido com o cadastro e os valores: edite na tela, salve e gere o PDF (ou baixe para o Word).',
      'O botão "Baixar EFD retificadas" gera um arquivo por mês, separado em pastas, com um LEIA-ME. Para um mês só, mais rápido, use o botão "Baixar .txt" na linha do mês: sai só a EFD daquele mês, em poucos segundos. Valide cada um no PVA antes de transmitir. Se o nome do arquivo importado não for o do ReceitaNet BX, o número do recibo anterior sai em branco: preencha no PVA.',
      'Meses com a EFD-Contribuições vazia (ou não entregue) e sem o SPED Fiscal, ou que o quadro acima não refaz: importe a ECD (SPED Contábil, ReceitanetBX) junto com os outros arquivos. A análise faz a "Apuração recomposta": refaz o PIS/COFINS do mês pelas NFC-e/NF-e, pelos cupons (ECF) do SPED Fiscal e pelas compras do SPED Fiscal, com as regras da data, e compara com o DARF pago e com a ECD. A receita da ECD tem de bater com as vendas usadas (aparece "✓ bate"). Na coluna Cálculo esses meses mostram ↻.',
      'A estimativa sai num quadro separado na análise ("Estimativa dos meses em que a EFD-Contribuições não traz as vendas"), mês a mês, com o DARF pago, o encontrado, o crédito errado e o líquido. Não entra nos totais nem no PER/DCOMP: a fonte certa é o relatório da apuração de quem fez a escrita, e para pedir na Receita a EFD do mês precisa ser retificada.',
      'Clique em "Analisar este período" (ou "Analisar mesmo assim", se faltar dado: o resultado sai marcado como incompleto). O resultado mostra o "Líquido a recuperar", com o detalhe item por item, corrigido pela Selic, separado por tese e por mês.',
      'Confira o quadro "Do valor encontrado ao valor líquido": do total encontrado sai o crédito de PIS/COFINS tomado errado nas compras (produto monofásico, alíquota zero e ICMS na base do crédito). Nos meses refeitos, a diferença sai numa linha só. O valor para passar ao cliente é o LÍQUIDO. Análise antiga, sem esse quadro: clique em "Analisar de novo".',
      'Em "Downloads", baixe o Excel e o PDF para o cliente. Só entra no total o que a lei E o documento confirmam; o resto aparece como "Não comprovado", para conferir.',
    ],
    cuidado: 'Nas vendas por NFC-e a EFD-Contribuições só traz o resumo (C175). Sem XML ou planilha de itens das NFC-e, o programa avisa e não calcula as vendas. Vendas por cupom fiscal (ECF, com Redução Z, como em 2023): não existe XML; os produtos vendidos estão na própria EFD-Contribuições (C481/C485 ou C491/C495) e o programa já usa esses registros. Basta importar a EFD-Contribuições transmitida.',
  },
  {
    id: 'perdcomp',
    titulo: 'Pedir o PIS/COFINS de volta na Receita (PER/DCOMP) e provar',
    quando: 'Depois da análise, quando o cliente autorizar o pedido. O programa prepara o valor e as provas; o pedido é feito por você no e-CAC.',
    passos: [
      'Na análise, abra a aba "Provas PER/DCOMP". Cada linha é um pedido: a Receita exige um para cada DARF, com PIS e COFINS separados.',
      'No e-CAC, em Consulta Comprovante de Pagamento, baixe o PDF da lista de pagamentos de PIS (6912) e de COFINS (5856). A partir de 2025 o PIS e a COFINS podem ter sido pagos no DARF da DCTFWeb (código 1410): nesse caso baixe a lista sem filtro de receita; o programa acha o PIS e a COFINS pelo valor (o maior é cerca de 4,6 vezes o menor) e deixa de fora o INSS, o IRPJ e a CSLL. Clique em "Enviar lista do e-CAC (PDF)" e escolha os dois: o programa preenche a data, o valor e o número de cada DARF. O prazo de 5 anos conta dessa data. Se preferir, clique na linha e preencha à mão.',
      'Se aparecer "Pode haver imposto em aberto", confira a Situação Fiscal no e-CAC antes de pedir: havendo dívida, a Receita pode usar a restituição para abater.',
      'A lista não serve como comprovante. Baixe também o comprovante de cada DARF e guarde no pacote.',
      'Clique em "Baixar pacote de provas" ANTES de importar a EFD retificadora no programa. O ZIP traz o passo a passo, o memorial, o cálculo item a item, as EFD transmitidas e as notas.',
      'Retifique a EFD-Contribuições: corrija os itens pagos a mais E o crédito errado das compras, no mesmo mês. As listas estão no Excel do pacote.',
      'Retifique a declaração: DCTF até 12/2024, DCTFWeb (pelo MIT) de 01/2025 em diante. O valor certo do mês aparece na linha.',
      'Se aparecer o aviso vermelho de vendas que não estão na EFD, resolva primeiro: confira se a DCTF ou a DCTFWeb do mês traz esse PIS/COFINS. Se traz, falta retificar a EFD; se não traz, o imposto é devido e pode passar do que há a recuperar.',
      'Quando o DARF mostrar saldo no e-CAC, faça o PER/DCOMP Web como "Pagamento Indevido ou a Maior", com o valor original, sem Selic. Anote o número do pedido na linha.',
    ],
    cuidado: 'Retifique antes de pedir. Sem a declaração retificada, o DARF aparece todo usado e o pedido tende a ser negado. Depois de uma intimação, o PER/DCOMP não pode mais ser corrigido.',
  },
  {
    id: 'sped-icms',
    titulo: 'Corrigir o SPED ICMS do cliente antes de transmitir',
    quando: 'Todo mês, antes de importar no Domínio e transmitir a EFD ICMS/IPI.',
    passos: [
      'Importe as planilhas de itens das NF-e e NFC-e do SAT (ou os XMLs) do mês. Com a captura ligada, elas já chegam sozinhas.',
      'Abra "Validar SPED" e escolha o arquivo do cliente. O programa confere pelas regras do Guia Prático (as mesmas do PVA) e corrige sozinho o que tem correção certa pela lei ou pelas notas.',
      'Leia a tela de cima para baixo: "Apuração do ICMS e guias" (arquivo recebido x corrigido), "Ajustar pela tela" (o que precisa da sua escolha), "Por que o programa não corrigiu" e "Crédito do Simples para a DCIP".',
      'Se algo ficou errado, use "Desfazer" no item, ou escolha outra correção e clique em "Aplicar e validar de novo".',
      'Baixe o arquivo corrigido e o Excel. Passe o arquivo corrigido no PVA, importe no Domínio e confira se a guia bate. Transmita o MESMO arquivo que passou no PVA.',
    ],
    cuidado: 'O ICMS destacado nas notas que o cliente emitiu não muda: o programa corrige CST e CFOP, e o erro vira orientação ao cliente (aba "Orientar o cliente"). Código, descrição e unidade dos produtos ficam como estão no cadastro do cliente.',
  },
  {
    id: 'cruzamento',
    titulo: 'Achar o que está diferente entre o SPED e as notas da SEFAZ',
    quando: 'Para saber, nota por nota e produto por produto, o que o SPED do cliente tem de diferente das notas autorizadas (CFOP, CST, base, ICMS, ST, notas que faltam).',
    passos: [
      'Importe o SPED do mês e as planilhas ou XMLs da SEFAZ.',
      'Na empresa, clique em "Cruzamento SPED x SEFAZ" e escolha o mês no alto da página.',
      'Veja o "Resumo por tipo" e clique num tipo para filtrar. Cada linha diz o que está no SPED, o que a SEFAZ tem, como corrigir e o fundamento.',
      'Para gerar o arquivo acertado, use "Corrigir SPED pelo SEFAZ (EFD ICMS/IPI)" e marque nas caixinhas o que aplicar.',
    ],
    cuidado: 'Só entram notas da SEFAZ emitidas no mês e do mesmo CNPJ do SPED. A SEFAZ conta pela emissão e o SPED pela entrada da mercadoria: uma diferença pequena entre meses é normal.',
  },
  {
    id: 'malha',
    titulo: 'Ver o risco de malha fiscal',
    quando: 'Ao importar EFD ICMS/IPI e EFD-Contribuições, o programa procura o que costuma levar o cliente para a malha: devoluções escrituradas errado, notas fora do SPED, crédito a mais, números faltando.',
    passos: [
      'Importe os SPEDs (e, se tiver, as notas da SEFAZ) e analise a empresa.',
      'O quadro de malha mostra um resumo por tipo de alerta: gravidade, meses, quantidade e valor. Clique no tipo para ver o fundamento, como corrigir e as notas de cada mês; clique na nota para ver o detalhe e a chave.',
      'A lista também sai na aba "Malha fiscal" do Excel completo, com todos os números de nota e de Redução Z (na tela aparecem os 15 primeiros).',
    ],
    cuidado: 'Venda sem PIS/COFINS aparece em dois alertas: "imposto a menor" (produto sem previsão legal para ficar sem imposto, com o PIS/COFINS estimado e os produtos principais) e "NCM provavelmente errado" (a descrição indica produto com benefício, como ovos ou café, mas o NCM do cadastro é de outro produto: corrija o NCM). Perdas e descartes não entram. Isso é risco, não crédito: o crédito a recuperar fica na análise.',
  },
  {
    id: 'credito-nao-usado',
    titulo: 'Achar crédito de ICMS que o cliente não aproveitou',
    quando: 'Compras com ICMS destacado pelo fornecedor que não viraram crédito na EFD.',
    passos: [
      'Importe a EFD ICMS/IPI transmitida e os XMLs ou planilhas de compra.',
      'Analise a empresa. No resultado, o painel "Todos os produtos de compra: destacado pelo fornecedor x creditado na EFD" mostra item por item.',
      'Em "Achados nas compras", confirme ou descarte cada um. O que for confirmado entra como "Crédito a aproveitar".',
    ],
  },
  {
    id: 'ncm',
    titulo: 'Saber a tributação de um produto na reforma (IBS, CBS e Imposto Seletivo)',
    quando: 'Para responder ao cliente ou revisar o cadastro de produtos para 2027.',
    passos: [
      'Abra "Consulta de NCM". Em "Um produto", digite o NCM ou a descrição e clique no NCM certo: aparecem CBS, IBS, Imposto Seletivo, cClassTrib, CST, o texto da lei e o ICMS de SC.',
      'Em "Vários produtos", arraste a planilha de produtos do cliente ou os XMLs. O programa decide pela lei, anexo por anexo da LC 214/2025, e marca o que precisa conferir.',
      'Se o NCM do cadastro estiver errado, use "Sugerir NCM" e escolha a sugestão (sempre confira antes de salvar).',
      'Clique em "Gerar planilha para o cliente" para entregar o resultado.',
    ],
    cuidado: 'A tabela usada é a oficial da Calculadora de Tributos da Receita. Quando a lei depende do uso do produto, o programa não chuta: marca "conferir".',
  },
  {
    id: 'preco',
    titulo: 'Calcular o preço de venda com os impostos de 2027',
    quando: 'Cliente que quer saber quanto cobrar a partir do custo, já com CBS e IBS.',
    passos: [
      'Abra "Precificação" e clique em "Novo cliente". Informe o CNPJ (liga às notas de entrada) e o regime.',
      'Em "Margens por grupo de produto", informe a margem por começo de NCM (e o ICMS, se quiser).',
      'Digite o preço de custo de um produto, ou envie as notas de entrada (XML ou SPED Fiscal): sai um preço por produto, pela última compra.',
      'Confira a alíquota do DAS, as margens e os grupos na aba "Regime e margens" e clique em "Abrir planilha".',
    ],
    cuidado: 'Cesta Básica Nacional (LC 214/2025, Anexo I) sai com IBS e CBS zero; produtos de cesta de SC com ICMS de 7%. Combustíveis são monofásicos.',
  },
  {
    id: 'captura',
    titulo: 'Receber as NFC-e e NF-e dos clientes durante o mês',
    quando: 'Para corrigir as notas no mesmo mês, sem esperar o cliente mandar os arquivos.',
    passos: [
      'No servidor, entre no Windows com o usuário que abre o programa e dê dois cliques no arquivo .pfx do e-CPF A1 do contador ("Usuário atual"). O programa não guarda arquivo nem senha.',
      'Em "Configurações → Captura das NFC-e e NF-e (SEF/SC)", informe o CPF do contador, marque os clientes e clique em "Ligar a captura".',
      'Todo dia, ao ligar o servidor, o programa baixa as NFC-e e as NF-e (emitidas e recebidas) e importa. A tabela mostra quantas vieram, a última consulta, a próxima e a resposta da SEF/SC.',
    ],
    cuidado: 'A nota chega com até 1 dia de atraso. Depois de baixar tudo, a SEF/SC só deixa consultar de novo em 12 horas. Ficam disponíveis o mês atual e os dois anteriores. O contador tem de estar vinculado ao cliente no SAT; se não estiver, a resposta diz "Requisitante não é Contabilista".',
  },
  {
    id: 'comparar',
    titulo: 'Comparar duas listas de notas',
    quando: 'Por exemplo, a planilha da SEFAZ com a do sistema do cliente, ou com o SPED.',
    passos: [
      'Abra "Comparar notas" e coloque uma lista em A e a outra em B (o CNPJ é opcional).',
      'O resultado separa "Só em A: faltam em B" e "Só em B: faltam em A", em saídas e entradas.',
    ],
  },
]

const TELAS = [
  ['Painel', 'Todas as empresas, com o último resultado e o aviso quando a base legal está desatualizada. Clique na empresa para abrir; a lixeira na linha (só o administrador) exclui a empresa com todos os arquivos e análises.'],
  ['Empresa', 'Cobertura dos 60 meses, linha por tipo de documento (EFD-Contribuições, EFD ICMS/IPI, NF-e de entrada e de saída, NFC-e, cupom ECF e NFC-e só no resumo, em amarelo quando faltam os itens), regime (automático pelos arquivos ou escolhido), período da análise com o que falta em cada mês, "Importar mais" e "Cruzamento SPED x SEFAZ".'],
  ['Análise', 'Valor bruto, desconto do crédito tomado errado nas compras e líquido a recuperar. Resultado por tese, tributo e mês: comprovado e não comprovado, compras auditadas, cadastro de produtos (CST de PIS/COFINS, ICMS, IBS/CBS) e downloads em Excel e PDF. A aba "Provas PER/DCOMP" lista um pedido por DARF, o que falta em cada um e baixa o pacote de provas.'],
  ['Importar arquivos', 'EFD-Contribuições, EFD ICMS/IPI, XMLs (soltos, em pasta ou em zip) e planilhas de itens do SAT. Arraste tudo junto.'],
  ['Consulta de NCM', 'Tributação da reforma de um produto ou de uma lista, catálogo de produtos já consultados e planilha para o cliente.'],
  ['Comparar notas', 'Duas listas de notas lado a lado.'],
  ['Validar SPED', 'Validação e correção da EFD ICMS/IPI no padrão do PVA, com apuração e guias, ajustes pela tela, desfazer, crédito do Simples para a DCIP e orientação ao cliente.'],
  ['Precificação', 'Preço de venda pelo custo, com os impostos de 2027 e o regime do cliente.'],
  ['Base legal e atualizações', 'As regras usadas, as fontes oficiais acompanhadas e o histórico das atualizações.'],
  ['Configurações', 'Atualização do programa, usuários e acesso pela rede, cópia automática dos arquivos, captura da SEF/SC e onde ficam os dados.'],
]

const REGRAS = [
  'O programa segue a lei e a SEFAZ, com as exceções de Santa Catarina (RICMS/SC, Anexos 1, 2 e 3).',
  'Ele corrige sozinho o que a regra manda, sempre com "Desfazer". Você só mexe se ele errar.',
  'O ICMS destacado nas notas que o cliente emitiu não muda; vira orientação ao cliente.',
  'O produto do cliente (código, descrição, unidade) fica como está no cadastro dele.',
  'Ele também aponta crédito a que o cliente tem direito e não usou.',
  'Nada vai para o total só com um indício: precisa da lei e do documento concordando.',
  'Use sempre o SPED transmitido (com a assinatura no fim). O arquivo do sistema do cliente, sem assinatura, não é o que o fisco cruza.',
]

const DUVIDAS = [
  ['O programa transmite o SPED?', 'Não. Ele entrega o arquivo corrigido; você passa no PVA, assina e transmite.'],
  ['A guia no Domínio não bateu com o programa.', 'Confira as notas que o Domínio não importa (por exemplo, saída emitida por terceiro, como retorno de troca). Lance à mão ou faça o ajuste no Domínio, sem mexer no arquivo que vai ser transmitido.'],
  ['Como atualizo o programa?', 'No servidor: Configurações → "Procurar atualização do programa". Ele também atualiza sozinho de segunda a sexta, entre 8h e 9h. Janela que ficou aberta durante a atualização recarrega sozinha em até 1 minuto (ou ao voltar para ela); se não recarregar, aperte Ctrl + F5.'],
  ['Onde ficam os dados?', 'No servidor, em %LOCALAPPDATA%\\RecuperadorTributos. Antes de uma atualização grande, copie essa pasta com o programa fechado.'],
  ['Esqueci a senha do administrador.', 'Use o recuperador de senha do pacote de continuidade, no próprio servidor.'],
]

function Bloco({ o, aberto, alternar }) {
  return (
    <div className="card p-0">
      <button className="flex w-full items-center justify-between px-5 py-4 text-left" onClick={alternar}>
        <span className="font-semibold text-navy">{o.titulo}</span>
        <span className="text-muted">{aberto ? '−' : '+'}</span>
      </button>
      {aberto && (
        <div className="border-t border-line px-5 pb-5 pt-3 text-sm">
          {o.quando && <p className="text-muted">{o.quando}</p>}
          <ol className="mt-3 list-decimal space-y-1.5 pl-5">
            {o.passos.map((p, i) => <li key={i}>{p}</li>)}
          </ol>
          {o.cuidado && <p className="mt-3 rounded-md bg-gold-100 px-3 py-2"><b>Atenção:</b> {o.cuidado}</p>}
        </div>
      )}
    </div>
  )
}

export default function Manual() {
  const [busca, setBusca] = useState('')
  const [abertos, setAbertos] = useState({})
  const b = busca.trim().toLowerCase()
  const lista = useMemo(() => OBJETIVOS.filter((o) => !b || JSON.stringify(o).toLowerCase().includes(b)), [b])
  const tudo = Object.keys(abertos).length === OBJETIVOS.length
  return (
    <div className="mx-auto max-w-4xl space-y-6 manual">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-navy">Manual de uso</h1>
          <p className="text-sm text-muted">O que o Fiscal - TekHaas faz e como chegar em cada resultado, passo a passo.</p>
        </div>
        <div className="flex gap-2 whitespace-nowrap print:hidden">
          <input className="input w-56" placeholder="Procurar no manual" value={busca} onChange={(e) => setBusca(e.target.value)} />
          <button className="btn-ghost" onClick={() => setAbertos(tudo ? {} : Object.fromEntries(OBJETIVOS.map((o) => [o.id, 1])))}>{tudo ? 'Fechar tudo' : 'Abrir tudo'}</button>
          <button className="btn-ghost" onClick={() => { setAbertos(Object.fromEntries(OBJETIVOS.map((o) => [o.id, 1]))); setTimeout(() => window.print(), 100) }}>Imprimir ou salvar PDF</button>
        </div>
      </div>

      <section>
        <h2 className="mb-2 text-lg font-semibold text-navy">O que eu quero fazer</h2>
        <div className="space-y-2">
          {lista.map((o) => (
            <Bloco key={o.id} o={o} aberto={!!abertos[o.id] || !!b}
              alternar={() => setAbertos((a) => { const n = { ...a }; if (n[o.id]) delete n[o.id]; else n[o.id] = 1; return n })} />
          ))}
          {lista.length === 0 && <p className="text-sm text-muted">Nada encontrado para "{busca}".</p>}
        </div>
      </section>

      {!b && (
        <>
          <section className="card p-5">
            <h2 className="text-lg font-semibold text-navy">As regras que o programa segue</h2>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">{REGRAS.map((r) => <li key={r}>{r}</li>)}</ul>
          </section>
          <section className="card p-5">
            <h2 className="text-lg font-semibold text-navy">Cada tela, em uma linha</h2>
            <table className="mt-2 w-full text-sm"><tbody>
              {TELAS.map(([t, d]) => <tr key={t}><td className="td w-48 font-medium">{t}</td><td className="td">{d}</td></tr>)}
            </tbody></table>
          </section>
          <section className="card p-5">
            <h2 className="text-lg font-semibold text-navy">Dúvidas comuns</h2>
            <dl className="mt-2 space-y-3 text-sm">
              {DUVIDAS.map(([p, r]) => <div key={p}><dt className="font-medium">{p}</dt><dd className="text-muted">{r}</dd></div>)}
            </dl>
          </section>
        </>
      )}
    </div>
  )
}
