import React, { useEffect, useState } from 'react'
import { api } from './api'
import { Aviso, Icon } from './ui'

const mes = (p) => `${p.slice(5, 7)}/${p.slice(0, 4)}`
const n = (v) => v.toLocaleString('pt-BR')
const lista = (ms) => ms.map(mes).join(', ')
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

// Resposta da conferência, antes de analisar e dentro da análise: só o arquivo que falta importar para o PIS/COFINS.
// Venda fora da EFD, nota sem produto e o resto não precisam de ação: a análise refaz o mês e explica cada centavo
// no quadro mês a mês (verde e vermelho).
export function Conferencia({ c }) {
  const essenciais = (c.importar || []).filter((x) => x.essencial)
  if (!essenciais.length) {
    return <Aviso tipo="ok"><b>Nada falta importar para o PIS/COFINS de {mes(c.ini)} a {mes(c.fim)}.</b></Aviso>
  }
  return (
    <Aviso tipo="alerta">
      <b>Falta importar:</b>
      <ul className="list-disc pl-5">{essenciais.map((x) => <li key={x.tipo}><b>{x.nome}:</b> {lista(x.meses)}</li>)}</ul>
    </Aviso>
  )
}

// Escolha do período. A conferência sai na hora, antes de analisar.
export function PeriodoAnalise({ id, inicial, ocupado, onAnalisar, ir }) {
  const [per, setPer] = useState(inicial || null)
  const [d, setD] = useState(null)
  const [erro, setErro] = useState(null)
  const pronto = /^\d{4}-\d{2}$/.test(per?.[0] || '') && /^\d{4}-\d{2}$/.test(per?.[1] || '')

  const [carregando, setCarregando] = useState(true)
  const versao = 0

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
            <Icon name="play" />{atual && c.importar.some((x) => x.essencial) ? 'Analisar mesmo assim' : 'Analisar este período'}
          </button>
        </div>
      </div>
      {erro ? <Aviso tipo="erro">{erro}</Aviso> : atual
        ? <Conferencia c={c} />
        : <div className="text-sm text-muted">Conferindo {per ? `${mes(per[0])} a ${mes(per[1])}` : 'o período'}...</div>}
    </div>
  )
}
