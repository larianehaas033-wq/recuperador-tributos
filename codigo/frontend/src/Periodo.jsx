import React, { useEffect, useState } from 'react'
import { api, brl, competencia } from './api'
import { Aviso, Icon } from './ui'

const mes = (p) => `${p.slice(5, 7)}/${p.slice(0, 4)}`
const n = (v) => v.toLocaleString('pt-BR')
const lista = (ms) => ms.map(mes).join(', ')
const SIT = {
  OK: ['Completo', 'bg-green-50 text-ok'],
  INCOMPLETO: ['Incompleto', 'bg-amber-100 text-amber-800'],
  FORA_EFD: ['Vendas fora da EFD', 'bg-red-50 text-bad'],
  SEM_DADOS: ['Falta arquivo', 'bg-red-50 text-bad'],
  CONFERIDO: ['Conferido', 'bg-navy-100 text-navy'],
  ECD: ['Resolvido pela ECD', 'bg-sky-50 text-sky-800'],
  PEQUENO: ['Valor pequeno', 'bg-slate-100 text-muted'],
}
// Última coluna do mês a mês: o mês entra inteiro no cálculo (✓) ou falta algo (✗), com o motivo
function Calculo({ m }) {
  const mm = mes(m.periodo)
  const semVendas = !m.vendas && !m.consolidada
  // o que buscar para o mês entrar inteiro no cálculo
  const r = {
    SEM_DADOS: m.simples
      ? [`faltam as notas de venda de ${mm}`, `Baixe a planilha de itens das NF-e/NFC-e de ${mm} no SAT (DF-e) e importe.`]
      : [`falta a EFD-Contribuições de ${mm}`, `Baixe no ReceitanetBX (SPED Contribuições, período ${mm}). Se não aparecer, ela não foi entregue: precisa ser transmitida. Se há NFC-e do mês, a análise estima o valor por elas.`],
    INCOMPLETO: [`faltam os produtos de ${n(m.vendas - m.vendas_com_itens)} nota(s)`, `Baixe a planilha de itens das NFC-e/NF-e de ${mm} no SAT (DF-e) e importe. Se já importou, são notas canceladas ou de outro mês: veja a malha.`],
    FORA_EFD: semVendas
      ? [`EFD de ${mm} entregue sem as vendas`, `Procure retificadora de ${mm} no ReceitanetBX e importe. Se não existir, não há arquivo a buscar: a EFD precisa ser retificada com as vendas (confira o imposto na DCTF/DCTFWeb).`]
      : [`${n(m.fora_efd)} nota(s) fora da EFD (${brl(m.valor_fora_efd)})`, m.fora_efd <= 20
        ? 'Notas soltas: confira no portal da SEFAZ se foram canceladas. Não há arquivo a buscar; se valem, a EFD precisa ser retificada.'
        : `Procure retificadora de ${mm} no ReceitanetBX e importe. Se não existir, a EFD precisa ser retificada com essas vendas.`],
    CONFERIDO: [`conferido; ${n(m.fora_efd)} venda(s) fora da EFD não entram no cálculo`, `Só entram depois que a EFD de ${mm} for retificada e importada.`],
  }[m.situacao]
  if (m.situacao === 'ECD') {
    const t = 'Apuração recomposta: a análise refaz o PIS/COFINS do mês pelas NFC-e/NF-e, cupons (ECF) e compras do SPED Fiscal, com as regras da data, e compara com o DARF pago e a ECD. Para pedir, retificar a EFD e a DCTF do mês.'
    return (
      <span className="inline-flex items-start gap-2" title={t}>
        <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-sky-100 text-base font-bold text-sky-700">↻</span>
        <span className="max-w-[15rem] text-xs leading-tight"><span className="font-semibold text-sky-800">recomposto pela ECD</span><br /><span className="text-muted">Calculado com prova contábil. Para pedir: {m.efd_contrib ? 'retificar a EFD' : 'entregar a EFD de ' + mm} e a DCTF.</span></span>
      </span>
    )
  }
  if (m.fora_efd > 0 && (m.situacao === 'FORA_EFD' || m.situacao === 'CONFERIDO')) {
    const t = `Calculado por estimativa: as ${n(m.fora_efd)} venda(s) fora da EFD entram pela NFC-e/NF-e${semVendas ? ' e o crédito das compras pelo SPED Fiscal' : ''}. Sai separado, fora dos totais. ${r[1]}`
    return (
      <span className="inline-flex items-start gap-2" title={t}>
        <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-amber-100 text-base font-bold text-amber-700">!</span>
        <span className="max-w-[15rem] text-xs leading-tight"><span className="font-semibold text-amber-800">estimado pela NFC-e{semVendas ? ' e SPED Fiscal' : ''}</span><br /><span className="text-muted">{r[1]}</span></span>
      </span>
    )
  }
  if (m.situacao === 'PEQUENO') return (
    <span className="inline-flex items-start gap-2" title="Notas soltas de valor pequeno fora da EFD: não mudam o resultado.">
      <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-green-100 text-base font-bold text-ok">✓</span>
      <span className="max-w-[15rem] text-xs leading-tight text-muted">{n(m.fora_efd)} nota(s) soltas ({brl(m.valor_fora_efd)}): não mudam o resultado</span>
    </span>
  )
  if (!r) return <span title="O mês entra inteiro no cálculo" className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-green-100 text-base font-bold text-ok">✓</span>
  return (
    <span className="inline-flex items-start gap-2" title={r[1]}>
      <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-red-100 text-base font-bold text-bad">✗</span>
      <span className="max-w-[15rem] text-xs leading-tight"><span className="font-semibold text-bad">{r[0]}</span><br /><span className="text-muted">{r[1]}</span></span>
    </span>
  )
}

const MESES = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez']
const NOME_MES = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro']

// Escolha de mês: botão com o mês e um quadro com o ano e os 12 meses. Marca o período escolhido e apaga os meses
// sem arquivo importado (continuam clicáveis).
function MesPicker({ valor, onChange, rotulo, faixa, importado }) {
  const [aberto, setAberto] = useState(false)
  const [ano, setAno] = useState(Number((valor || importado?.[0] || '2024').slice(0, 4)))
  const ref = React.useRef(null)
  useEffect(() => { if (valor) setAno(Number(valor.slice(0, 4))) }, [valor])
  useEffect(() => {
    if (!aberto) return undefined
    const fora = (e) => { if (ref.current && !ref.current.contains(e.target)) setAberto(false) }
    const esc = (e) => { if (e.key === 'Escape') setAberto(false) }
    document.addEventListener('mousedown', fora)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', fora); document.removeEventListener('keydown', esc) }
  }, [aberto])
  const texto = valor ? `${NOME_MES[Number(valor.slice(5, 7)) - 1]} de ${valor.slice(0, 4)}` : 'Escolher mês'
  return (
    <div className="relative" ref={ref}>
      <div className="text-xs text-muted">{rotulo}</div>
      <button type="button" onClick={() => setAberto((x) => !x)}
        className={`mt-1 flex w-48 items-center justify-between rounded-lg border bg-white px-3 py-2 text-sm text-navy shadow-sm transition ${aberto ? 'border-navy ring-2 ring-navy/15' : 'border-line hover:border-navy/50'}`}>
        <span className="font-medium capitalize">{texto}</span>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-muted"><rect x="3" y="5" width="18" height="16" rx="2" /><path d="M3 10h18M8 3v4M16 3v4" /></svg>
      </button>
      {aberto && (
        <div className="absolute left-0 top-full z-50 mt-2 w-64 rounded-xl border border-line bg-white p-3 shadow-xl">
          <div className="mb-2 flex items-center justify-between">
            <button type="button" onClick={() => setAno(ano - 1)} className="flex h-8 w-8 items-center justify-center rounded-full text-lg text-navy hover:bg-navy-50" aria-label="Ano anterior">‹</button>
            <span className="text-base font-bold text-navy">{ano}</span>
            <button type="button" onClick={() => setAno(ano + 1)} className="flex h-8 w-8 items-center justify-center rounded-full text-lg text-navy hover:bg-navy-50" aria-label="Próximo ano">›</button>
          </div>
          <div className="grid grid-cols-3 gap-1.5">
            {MESES.map((m, i) => {
              const v = `${ano}-${String(i + 1).padStart(2, '0')}`
              const sel = v === valor
              const dentro = faixa?.[0] && faixa?.[1] && v >= faixa[0] && v <= faixa[1]
              const temArquivo = importado && v >= importado[0] && v <= importado[1]
              return (
                <button type="button" key={m} onClick={() => { onChange(v); setAberto(false) }}
                  title={temArquivo ? '' : 'Sem arquivo importado neste mês'}
                  className={`rounded-lg py-2 text-sm capitalize transition ${sel ? 'bg-navy font-bold text-white shadow' : dentro ? 'bg-navy-50 font-semibold text-navy hover:bg-navy-100' : temArquivo ? 'text-navy hover:bg-navy-50' : 'text-muted/60 hover:bg-slate-50'}`}>
                  {m}
                </button>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}

const PEQUENO = 1000 // meses com venda fora da EFD abaixo disso vão juntos numa linha

// Vendas fora da EFD: os meses de maior valor primeiro, os pequenos juntos
function ForaEfd({ nd }) {
  const grandes = nd.por_mes.filter((x) => x.valor >= PEQUENO)
  const pequenos = nd.por_mes.filter((x) => x.valor < PEQUENO)
  return (
    <div className="mt-1">
      <b>Vendas fora da EFD-Contribuições:</b> {n(nd.notas)} notas ({brl(nd.valor)}) autorizadas na SEFAZ não estão na EFD importada.
      <ul className="list-disc pl-5">
        {grandes.map((x) => <li key={x.periodo}><b>{mes(x.periodo)}:</b> {n(x.notas)} notas, {brl(x.valor)}</li>)}
        {pequenos.length > 0 && <li>{pequenos.length === 1 ? 'Mais 1 mês' : `Mais ${pequenos.length} meses`} com valores pequenos ({lista(pequenos.map((x) => x.periodo).sort())}): {brl(pequenos.reduce((t, x) => t + x.valor, 0))} no total</li>}
      </ul>
      <div className="text-xs">Se existe retificadora, importe. Se não, confira a DCTF/DCTFWeb e o DARF do mês: o imposto pode ter sido pago, e a EFD precisa ser retificada antes de pedir dinheiro de volta. Já conferiu? Marque o mês como <b>Conferido</b> no mês a mês.</div>
    </div>
  )
}

function Tem({ sim, nao = 'Falta', tom = 'text-bad' }) {
  return sim ? <span className="text-ok">Sim</span> : <span className={`font-semibold ${tom}`}>{nao}</span>
}

function vendas(m) {
  return <>{comProdutos(m)}{m.fora_efd > 0 && <div className="text-xs font-semibold text-bad">{n(m.fora_efd)} fora da EFD ({brl(m.valor_fora_efd)})</div>}</>
}

function comProdutos(m) {
  if (!m.efd_contrib) return <span className="text-muted">—</span>
  if (!m.vendas) return m.consolidada ? <span className="text-ok">Produtos na própria EFD</span> : <span className="text-warn">Nenhuma venda</span>
  const falta = m.vendas - m.vendas_com_itens
  return (
    <span className={falta ? 'font-semibold text-warn' : 'text-ok'}>
      {n(m.vendas_com_itens)} de {n(m.vendas)}{falta ? ` · faltam ${n(falta)} (${brl(m.valor_sem_itens)})` : ''}
    </span>
  )
}

// Resposta da conferência: o que falta, mês a mês, e o que fica de fora. Usada antes de analisar e dentro da análise.
export function Conferencia({ c, aberto = false, onConferir }) {
  const [ver, setVer] = useState(aberto)
  const conferidos = c.conferidos || []
  const pendentes = c.total_meses - c.meses_ok - conferidos.length
  const marcar = (m) => {
    const obs = prompt(`Observação sobre ${mes(m.periodo)} (ex.: imposto declarado na DCTF e pago):`, m.conferido?.obs || 'Imposto declarado na DCTF/DCTFWeb e pago')
    if (obs && obs.trim()) onConferir(m.periodo, obs.trim())
  }
  const essenciais = c.importar.filter((x) => x.essencial)
  const outros = c.importar.filter((x) => !x.essencial)
  const conferir = c.meses.filter((m) => m.conferir.length)
  const fora = c.fora
  return (
    <div className="space-y-3">
      <Aviso tipo={c.completo || pendentes === 0 ? 'ok' : 'alerta'}>
        {c.completo
          ? <><b>Nada falta para o PIS/COFINS de {mes(c.ini)} a {mes(c.fim)}.</b> Todos os {c.total_meses} meses têm o que o cálculo precisa.
            {(c.pela_ecd || []).length > 0 && <> Meses com a EFD sem as vendas foram refeitos pela ECD (apuração recomposta): {lista(c.pela_ecd)}; para pedir, retificar ou entregar a EFD desses meses.</>}
            {c.pequenos?.notas > 0 && <> Notas soltas fora da EFD em {lista(c.pequenos.meses)} ({brl(c.pequenos.valor)}): valor pequeno, não muda o resultado.</>}</>
          : <>
            {pendentes > 0
              ? <><b>Há problema em {pendentes} de {c.total_meses} meses.</b> O valor de PIS/COFINS sai incompleto.</>
              : <><b>Os problemas do período já foram conferidos por você.</b></>}
            {conferidos.length > 0 && <div className="mt-1 text-xs">Conferidos: {conferidos.map((x) => `${mes(x.periodo)} (${x.obs})`).join('; ')}.</div>}
            {(c.pela_ecd || []).length > 0 && <div className="mt-1 text-xs">Resolvidos pela ECD (apuração recomposta): {lista(c.pela_ecd)}. Não falta arquivo; para pedir, falta retificar ou entregar a EFD desses meses.</div>}
            {essenciais.length > 0 && <div className="mt-1">Importe:<ul className="list-disc pl-5">{essenciais.map((x) => <li key={x.tipo}><b>{x.nome}:</b> {lista(x.meses)}</li>)}</ul></div>}
            {c.pequenos?.notas > 0 && <div className="mt-1 text-xs">Notas soltas fora da EFD em {lista(c.pequenos.meses)} ({brl(c.pequenos.valor)}): valor pequeno, não muda o resultado.</div>}
            {c.nao_declaradas.notas > 0 && (c.nao_declaradas.por_mes
              ? <ForaEfd nd={c.nao_declaradas} />
              : <div className="mt-1"><b>Vendas fora da EFD-Contribuições:</b> {n(c.nao_declaradas.notas)} notas ({brl(c.nao_declaradas.valor)}) em {lista(c.nao_declaradas.meses)}.</div>)}
          </>}
      </Aviso>
      {conferir.length > 0 && (
        <div className="text-sm">
          <div className="font-semibold text-navy">Para conferir</div>
          <ul className="mt-1 list-disc pl-5 text-muted">{Object.values(conferir.reduce((acc, m) => {
            // contagens mudam a cada mês; junta só os textos iguais
            for (const x of m.conferir) (acc[x.texto] ||= { texto: x.texto, meses: [] }).meses.push(m.periodo)
            return acc
          }, {})).map((x) => <li key={x.texto}>{x.texto}: {lista(x.meses)}</li>)}</ul>
        </div>
      )}
      {outros.length > 0 && (
        <div className="text-sm">
          <div className="font-semibold text-navy">Só para o ICMS (não afeta o PIS/COFINS)</div>
          <ul className="mt-1 list-disc pl-5 text-muted">{outros.map((x) => <li key={x.tipo}>{x.nome}: {x.meses.length === c.total_meses ? 'todos os meses do período' : lista(x.meses)}</li>)}</ul>
        </div>
      )}
      {(fora.arquivos.length > 0 || fora.notas > 0 || fora.canceladas > 0) && (
        <div className="text-sm">
          <div className="font-semibold text-navy">Fica fora dos valores desta análise</div>
          <ul className="mt-1 list-disc pl-5 text-muted">
            {fora.arquivos.length > 0 && <li>{n(fora.arquivos.length)} arquivo(s) SPED de outros meses: {lista([...new Set(fora.arquivos.map((a) => a.periodo))])}</li>}
            {fora.notas > 0 && <li>{n(fora.notas)} nota(s) de outros meses</li>}
            {fora.canceladas > 0 && <li>{n(fora.canceladas)} nota(s) cancelada(s) do período</li>}
          </ul>
          <div className="mt-1 text-xs text-muted">Nada é apagado. O programa só consulta os outros meses para conferir compras lançadas no mês seguinte e devoluções.</div>
        </div>
      )}
      <button className="text-sm font-semibold text-navy hover:underline" aria-expanded={ver} onClick={() => setVer(!ver)}>
        {ver ? 'Esconder mês a mês' : 'Ver mês a mês'}
      </button>
      {ver && (
        <div className="overflow-x-auto rounded-md border border-line">
          <table className="w-full">
            <thead className="bg-navy-50"><tr>
              <th className="th">Mês</th><th className="th">PIS/COFINS</th><th className="th">EFD-Contribuições</th>
              <th className="th">Vendas com produtos</th><th className="th">EFD ICMS/IPI</th><th className="th">Notas de compra</th>
              {onConferir && <th className="th" />}
              <th className="th" title="✓ o mês entra inteiro no cálculo · ↻ recomposto pela ECD · ! estimado · ✗ falta algo">Cálculo</th>
            </tr></thead>
            <tbody>
              {c.meses.map((m) => (
                <tr key={m.periodo}>
                  <td className="td num font-semibold">{competencia(m.periodo)}</td>
                  <td className="td"><span className={`chip ${SIT[m.situacao][1]}`}>{SIT[m.situacao][0]}</span>{m.conferido && <div className="mt-1 max-w-[14rem] text-xs text-muted">{m.conferido.obs}</div>}</td>
                  <td className="td">{m.simples ? <span className="text-muted">Não precisa (Simples)</span> : <Tem sim={m.efd_contrib} />}</td>
                  <td className="td num">{vendas(m)}</td>
                  <td className="td"><Tem sim={m.efd_icms} nao="Não tem" tom="text-muted" /></td>
                  <td className="td"><Tem sim={m.xml_compra} nao="Não tem" tom="text-muted" /></td>
                  {onConferir && <td className="td whitespace-nowrap text-right">
                    {m.situacao === 'FORA_EFD' && <button className="btn-ghost !px-2 !py-1 text-xs" onClick={() => marcar(m)}>Marcar conferido</button>}
                    {m.situacao === 'CONFERIDO' && <>
                      <button className="text-xs text-navy hover:underline" onClick={() => marcar(m)}>editar</button>
                      <button className="ml-2 text-xs text-muted hover:text-bad" onClick={() => onConferir(m.periodo, '')}>desfazer</button>
                    </>}
                  </td>}
                  <td className="td"><Calculo m={m} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

// Escolha do período. A conferência sai na hora, antes de analisar.
export function PeriodoAnalise({ id, inicial, ocupado, onAnalisar, ir }) {
  const [per, setPer] = useState(inicial || null)
  const [d, setD] = useState(null)
  const [erro, setErro] = useState(null)
  const pronto = /^\d{4}-\d{2}$/.test(per?.[0] || '') && /^\d{4}-\d{2}$/.test(per?.[1] || '')

  const [carregando, setCarregando] = useState(true)
  const [versao, setVersao] = useState(0) // muda ao marcar um mês como conferido: busca de novo

  useEffect(() => {
    if (per && !pronto) { setErro('Informe o mês inicial e o mês final.'); return undefined }
    // a primeira resposta já traz a conferência do período importado: não busca de novo o mesmo período
    if (!versao && per && d?.conferencia && d.conferencia.ini === per[0] && d.conferencia.fim === per[1]) return undefined
    let vale = true // resposta atrasada de um período anterior não pode trocar a tela
    setErro(null)
    setCarregando(true)
    api.get(`/api/empresas/${id}/periodo${per ? `?ini=${per[0]}&fim=${per[1]}` : ''}`)
      .then((r) => { if (vale) { setD(r); if (!per && r.importado) setPer(r.importado) } })
      .catch((e) => { if (vale) setErro(e.message) })
      .finally(() => { if (vale) setCarregando(false) })
    return () => { vale = false }
  }, [id, per?.[0], per?.[1], versao])

  const conferir = async (periodo, obs) => {
    try { await api.post(`/api/empresas/${id}/conferido`, { periodo, obs }) } catch (e) { alert(e.message); return }
    setVersao((v) => v + 1)
  }

  if (!d?.importado) {
    if (erro) return <div className="mb-6"><Aviso tipo="erro">{erro}</Aviso></div>
    return (
      <div className="card mb-6 p-5">
        <div className="mb-2 font-semibold text-navy">Período da análise</div>
        <div className="text-sm text-muted">{carregando ? 'Conferindo os arquivos importados, mês a mês...' : 'Nenhum arquivo importado ainda. Use "Importar mais".'}</div>
      </div>
    )
  }
  const [a, b] = d.importado
  const anos = []
  for (let y = Number(a.slice(0, 4)); y <= Number(b.slice(0, 4)); y++) anos.push([String(y), [`${y}-01`, `${y}-12`]])
  const opcoes = [...anos, ['Tudo o que foi importado', d.importado]]
  const c = d.conferencia
  const atual = c && per && c.ini === per[0] && c.fim === per[1]

  return (
    <div className="card mb-6 p-5">
      <div className="mb-3 font-semibold text-navy">Período da análise</div>
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <MesPicker rotulo="De" valor={per?.[0]} faixa={per} importado={d.importado}
          onChange={(v) => setPer([v, per?.[1] && per[1] >= v ? per[1] : v])} />
        <MesPicker rotulo="Até" valor={per?.[1]} faixa={per} importado={d.importado}
          onChange={(v) => setPer([per?.[0] && per[0] <= v ? per[0] : v, v])} />
        {opcoes.map(([nome, p]) => (
          <button key={nome} onClick={() => setPer(p)}
            className={`rounded-lg border px-3 py-2 text-sm font-semibold shadow-sm transition ${per?.[0] === p[0] && per?.[1] === p[1] ? 'border-navy bg-navy text-white' : 'border-line text-navy hover:bg-navy-50'}`}>{nome}</button>
        ))}
        <div className="ml-auto flex gap-2">
          {atual && c.importar.some((x) => x.essencial) && <button className="btn-ghost" onClick={() => ir('importar')}><Icon name="importar" />Importar o que falta</button>}
          <button className="btn-gold" disabled={ocupado || !atual || !!erro} onClick={() => onAnalisar(per)}>
            <Icon name="play" />{atual && !c.completo && c.total_meses - c.meses_ok - (c.conferidos?.length || 0) > 0 ? 'Analisar mesmo assim' : 'Analisar este período'}
          </button>
        </div>
      </div>
      {erro ? <Aviso tipo="erro">{erro}</Aviso> : atual
        ? <Conferencia c={c} aberto={!c.completo} onConferir={conferir} />
        : <div className="text-sm text-muted">Conferindo {per ? `${mes(per[0])} a ${mes(per[1])}` : 'o período'}...</div>}
    </div>
  )
}
