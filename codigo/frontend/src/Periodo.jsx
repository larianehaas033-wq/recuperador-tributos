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
}
// O que se sabe das vendas fora da EFD-Contribuições do mês, para dizer a causa e o que fazer
function foraTexto(m, mm) {
  const fora = m.fora_efd - m.fora_no_fiscal
  const partes = []
  if (m.fora_no_fiscal > 0) partes.push(`${m.fora_no_fiscal === m.fora_efd ? (m.fora_efd === 1 ? 'A nota está' : `As ${n(m.fora_efd)} notas estão`) : `${n(m.fora_no_fiscal)} (${brl(m.valor_fora_no_fiscal)}) estão`} no SPED Fiscal.`)
  if (fora > 0) partes.push(`${fora === 1 ? (m.fora_efd === 1 ? 'A nota não está' : '1 não está') : `${n(fora)} não estão`} nem no SPED Fiscal: confira no portal da SEFAZ.`)
  partes.push(`Retificar a EFD-Contribuições de ${mm}.`)
  return partes.join(' ')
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
      : [`${n(m.fora_efd)} nota(s) fora da EFD (${brl(m.valor_fora_efd)})`, foraTexto(m, mm)],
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
    const t = `As ${n(m.fora_efd)} venda(s) fora da EFD entram no cálculo pela NFC-e/NF-e${semVendas ? ' e o crédito das compras pelo SPED Fiscal' : ''}. Sai separado, fora dos totais. ${r[1]}`
    return (
      <span className="inline-flex items-start gap-2" title={t}>
        <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-amber-100 text-base font-bold text-amber-700">!</span>
        <span className="max-w-[19rem] text-xs leading-snug"><span className="font-semibold text-amber-800">{semVendas ? 'EFD sem as vendas' : 'a EFD deixou vendas de fora'}</span><br /><span className="text-muted">{r[1]}</span></span>
      </span>
    )
  }
  if (!r) return <span title="O mês entra inteiro no cálculo" className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-green-100 text-base font-bold text-ok">✓</span>
  return (
    <span className="inline-flex items-start gap-2" title={r[1]}>
      <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-red-100 text-base font-bold text-bad">✗</span>
      <span className="max-w-[15rem] text-xs leading-tight"><span className="font-semibold text-bad">{r[0]}</span><br /><span className="text-muted">{r[1]}</span></span>
    </span>
  )
}

const MESES = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez']

const MES_CURTO = (v) => `${MESES[Number(v.slice(5, 7)) - 1]}/${v.slice(0, 4)}`
const qtdMeses = (a, b) => (Number(b.slice(0, 4)) - Number(a.slice(0, 4))) * 12 + Number(b.slice(5, 7)) - Number(a.slice(5, 7)) + 1
const somaMes = (v, n) => { const t = Number(v.slice(0, 4)) * 12 + Number(v.slice(5, 7)) - 1 + n; return `${Math.floor(t / 12)}-${String((t % 12) + 1).padStart(2, '0')}` }

function IconeCalendario({ className = '' }) {
  return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" className={className}><rect x="3" y="4.5" width="18" height="16.5" rx="3" /><path d="M3 9.5h18M8 2.5v4M16 2.5v4" /><circle cx="8" cy="14" r=".9" fill="currentColor" /><circle cx="12" cy="14" r=".9" fill="currentColor" /><circle cx="16" cy="14" r=".9" fill="currentColor" /></svg>
}

// Um ano do calendário: 12 meses em 3 colunas. O período escolhido aparece como uma faixa contínua, com o primeiro e o
// último mês em destaque; o ponto dourado marca mês com arquivo importado.
function AnoGrade({ ano, ini, fim, hover, onMes, onHover, importado }) {
  const ate = fim || (ini && hover && hover >= ini ? hover : null)
  return (
    <div className="w-[15.5rem]">
      <div className="mb-3 text-center text-sm font-bold tracking-wide text-navy">{ano}</div>
      <div className="grid grid-cols-3 gap-y-1.5">
        {MESES.map((m, i) => {
          const v = `${ano}-${String(i + 1).padStart(2, '0')}`
          const ponta = v === ini || v === ate
          const meio = ini && ate && v > ini && v < ate
          const col = i % 3
          const faixa = (meio || (ponta && ini && ate && ini !== ate))
          const esq = faixa && (v === ini || col === 0) ? 'rounded-l-full' : ''
          const dir = faixa && (v === ate || col === 2) ? 'rounded-r-full' : ''
          const tem = importado && v >= importado[0] && v <= importado[1]
          return (
            <div key={m} className={`relative flex h-11 items-center justify-center ${faixa ? `bg-navy-100 ${esq} ${dir}` : ''}`}>
              <button type="button" onClick={() => onMes(v)} onMouseEnter={() => onHover(v)}
                title={tem ? '' : 'Sem arquivo importado neste mês'}
                className={`relative z-10 flex h-10 w-[4.6rem] flex-col items-center justify-center rounded-full text-sm capitalize transition
                  ${ponta ? 'bg-navy font-bold text-white shadow-md shadow-navy/25' : meio ? 'font-semibold text-navy hover:bg-white/70' : tem ? 'font-medium text-ink hover:bg-navy-50' : 'text-muted/50 hover:bg-navy-50'}`}>
                {m}
                <span className={`mt-0.5 h-1 w-1 rounded-full ${tem ? (ponta ? 'bg-gold' : 'bg-gold/80') : 'bg-transparent'}`} />
              </button>
            </div>
          )
        })}
      </div>
    </div>
  )
}

// Escolha do período: um campo só ("jan/2024 → dez/2025 · 24 meses") que abre atalhos à esquerda e dois anos lado a
// lado. Primeiro clique marca o início, o segundo o fim; "Aplicar" confirma.
function PeriodoPicker({ per, onChange, importado }) {
  const [aberto, setAberto] = useState(false)
  const [ini, setIni] = useState(per?.[0] || null)
  const [fim, setFim] = useState(per?.[1] || null)
  const [hover, setHover] = useState(null)
  const anoBase = (v) => Number((v || importado?.[0] || '2024').slice(0, 4))
  const [ano, setAno] = useState(anoBase(per?.[0]))
  const ref = React.useRef(null)
  const abrir = () => { setIni(per?.[0] || null); setFim(per?.[1] || null); setAno(anoBase(per?.[0])); setAberto(true) }
  useEffect(() => {
    if (!aberto) return undefined
    const fora = (e) => { if (ref.current && !ref.current.contains(e.target)) setAberto(false) }
    const esc = (e) => { if (e.key === 'Escape') setAberto(false) }
    document.addEventListener('mousedown', fora)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', fora); document.removeEventListener('keydown', esc) }
  }, [aberto])
  const clicar = (v) => {
    if (!ini || fim) { setIni(v); setFim(null) } else if (v < ini) { setFim(ini); setIni(v) } else setFim(v)
  }
  const aplicar = (a, b) => { onChange([a, b]); setAberto(false) }
  const atalhos = []
  if (importado) {
    atalhos.push(['Tudo o que foi importado', importado])
    for (let y = Number(importado[1].slice(0, 4)); y >= Number(importado[0].slice(0, 4)); y--) atalhos.push([`Ano de ${y}`, [`${y}-01`, `${y}-12`]])
    atalhos.push(['Últimos 12 meses importados', [somaMes(importado[1], -11), importado[1]]])
  }
  const igual = (p) => p && per && p[0] === per[0] && p[1] === per[1]
  const fimVer = fim || (ini && hover && hover >= ini ? hover : null)
  return (
    <div className="relative" ref={ref}>
      <button type="button" onClick={() => (aberto ? setAberto(false) : abrir())}
        className={`group flex items-center gap-3 rounded-xl border bg-white py-2 pl-2 pr-4 text-left shadow-sm transition ${aberto ? 'border-navy ring-4 ring-navy/10' : 'border-line hover:border-navy/40 hover:shadow'}`}>
        <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-navy text-gold"><IconeCalendario /></span>
        <span>
          <span className="block text-[11px] font-semibold uppercase tracking-wider text-muted">Período da análise</span>
          <span className="flex items-center gap-2 text-[15px] font-bold text-navy">
            {per ? <>{MES_CURTO(per[0])}<span className="font-normal text-muted">→</span>{MES_CURTO(per[1])}</> : 'Escolher período'}
            {per && <span className="rounded-full bg-gold-100 px-2 py-0.5 text-xs font-semibold text-gold-600">{qtdMeses(per[0], per[1])} {qtdMeses(per[0], per[1]) === 1 ? 'mês' : 'meses'}</span>}
          </span>
        </span>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className={`ml-2 text-muted transition ${aberto ? 'rotate-180' : ''}`}><path d="m6 9 6 6 6-6" /></svg>
      </button>
      {aberto && (
        <div className="absolute left-0 top-full z-50 mt-2 flex overflow-hidden rounded-2xl border border-line bg-white shadow-2xl shadow-navy/15">
          <div className="w-52 border-r border-line bg-paper p-3">
            <div className="mb-2 px-2 text-[11px] font-semibold uppercase tracking-wider text-muted">Atalhos</div>
            {atalhos.map(([nome, p]) => (
              <button type="button" key={nome} onClick={() => aplicar(p[0], p[1])}
                className={`mb-1 flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm transition ${igual(p) ? 'bg-navy font-semibold text-white' : 'text-ink hover:bg-white hover:shadow-sm'}`}>
                {nome}{igual(p) && <span>✓</span>}
              </button>
            ))}
          </div>
          <div className="p-5">
            <div className="relative flex gap-8">
              <button type="button" onClick={() => setAno(ano - 1)} aria-label="Anos anteriores"
                className="absolute -left-1 top-0 flex h-7 w-7 items-center justify-center rounded-full border border-line text-navy hover:bg-navy-50">‹</button>
              <button type="button" onClick={() => setAno(ano + 1)} aria-label="Próximos anos"
                className="absolute -right-1 top-0 flex h-7 w-7 items-center justify-center rounded-full border border-line text-navy hover:bg-navy-50">›</button>
              {[ano, ano + 1].map((y) => <AnoGrade key={y} ano={y} ini={ini} fim={fim} hover={hover} onMes={clicar} onHover={setHover} importado={importado} />)}
            </div>
            <div className="mt-4 flex items-center justify-between gap-4 border-t border-line pt-4">
              <div className="text-sm text-muted">
                {!ini ? 'Clique no mês inicial.' : !fim ? <>De <b className="text-navy">{MES_CURTO(ini)}</b> até… clique no mês final.</>
                  : <>De <b className="text-navy">{MES_CURTO(ini)}</b> até <b className="text-navy">{MES_CURTO(fim)}</b> · {qtdMeses(ini, fim)} {qtdMeses(ini, fim) === 1 ? 'mês' : 'meses'}</>}
                <div className="mt-1 flex items-center gap-1.5 text-xs"><span className="h-1.5 w-1.5 rounded-full bg-gold" />mês com arquivo importado</div>
              </div>
              <div className="flex gap-2">
                <button type="button" className="btn-ghost" onClick={() => setAberto(false)}>Cancelar</button>
                <button type="button" className="btn-gold" disabled={!ini} onClick={() => aplicar(ini, fim || fimVer || ini)}>Aplicar</button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

// Vendas fora da EFD: todos os meses, um por linha, do maior valor para o menor. Nenhum valor é pequeno demais.
function ForaEfd({ nd }) {
  return (
    <div className="mt-1">
      <b>Vendas fora da EFD-Contribuições:</b> {n(nd.notas)} notas ({brl(nd.valor)}) autorizadas na SEFAZ não estão na EFD importada.
      <ul className="list-disc pl-5">
        {nd.por_mes.map((x) => <li key={x.periodo}><b>{mes(x.periodo)}:</b> {n(x.notas)} {x.notas === 1 ? 'nota' : 'notas'}, {brl(x.valor)}{x.no_fiscal > 0 && <span className="text-xs"> — {x.no_fiscal === x.notas ? 'todas estão' : `${n(x.no_fiscal)} (${brl(x.valor_no_fiscal)}) estão`} no SPED Fiscal do mês: a EFD-Contribuições deixou de fora</span>}{x.no_fiscal < x.notas && <span className="text-xs"> — {n(x.notas - x.no_fiscal)} não {x.notas - x.no_fiscal === 1 ? 'está' : 'estão'} nem no SPED Fiscal</span>}</li>)}
      </ul>
      <div className="text-xs">Se existe retificadora, importe. Se não, confira a DCTF/DCTFWeb e o DARF do mês: o imposto pode ter sido pago, e a EFD precisa ser retificada antes de pedir dinheiro de volta. Já conferiu? Marque o mês como <b>Conferido</b> no mês a mês, com a explicação.</div>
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
            {(c.pela_ecd || []).length > 0 && <> Meses com a EFD sem as vendas foram refeitos pela ECD (apuração recomposta): {lista(c.pela_ecd)}; para pedir, retificar ou entregar a EFD desses meses.</>}</>
          : <>
            {pendentes > 0
              ? <><b>Há problema em {pendentes} de {c.total_meses} meses.</b> O valor de PIS/COFINS sai incompleto.</>
              : <><b>Os problemas do período já foram conferidos por você.</b></>}
            {conferidos.length > 0 && <div className="mt-1 text-xs">Conferidos: {conferidos.map((x) => `${mes(x.periodo)} (${x.obs})`).join('; ')}.</div>}
            {(c.pela_ecd || []).length > 0 && <div className="mt-1 text-xs">Resolvidos pela ECD (apuração recomposta): {lista(c.pela_ecd)}. Não falta arquivo; para pedir, falta retificar ou entregar a EFD desses meses.</div>}
            {essenciais.length > 0 && <div className="mt-1">Importe:<ul className="list-disc pl-5">{essenciais.map((x) => <li key={x.tipo}><b>{x.nome}:</b> {lista(x.meses)}</li>)}</ul></div>}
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
              <th className="th">Vendas com produtos</th><th className="th">EFD ICMS/IPI</th><th className="th" title="XML ou planilha das compras: usado só no ICMS e no cruzamento com o SPED Fiscal. O PIS/COFINS usa as compras da EFD.">Notas de compra<div className="text-[10px] font-normal normal-case">(só ICMS)</div></th>
              {onConferir && <th className="th" />}
              <th className="th" title="✓ o mês entra inteiro no cálculo · ↻ recomposto pela ECD · ! venda fora da EFD (entra pela NFC-e) · ✗ falta algo">Cálculo</th>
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
  const c = d.conferencia
  const atual = c && per && c.ini === per[0] && c.fim === per[1]

  return (
    <div className="card mb-6 p-5">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <PeriodoPicker per={per} onChange={setPer} importado={d.importado} />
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
