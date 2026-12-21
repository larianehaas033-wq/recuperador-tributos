import React, { useMemo, useRef, useState } from 'react'
import { aguardar, api, brl, cnpj } from '../api'
import { Aviso, Icon, Kpi, Progresso, TabelaRolavel, Titulo } from '../ui'
import { ArquivoGerado, baixar } from './Analise'

const dataBR = (d) => (d && d.length >= 10 ? `${d.slice(8, 10)}/${d.slice(5, 7)}/${d.slice(0, 4)}` : d || '')

function Lado({ rotulo, arquivos, setArquivos }) {
  const input = useRef(null)
  return (
    <div className="card flex-1 p-5">
      <div className="mb-1 font-semibold text-navy">{rotulo}</div>
      <div className="mb-3 text-xs text-muted">Planilha (.xlsx, .xls, .csv), planilha de itens do SEFAZ, SPED (.txt) ou XMLs (.xml, .zip). Pode escolher mais de um arquivo.</div>
      <button className="btn-ghost" onClick={() => input.current.click()}><Icon name="arquivo" />Escolher arquivos</button>
      <input ref={input} type="file" multiple className="hidden" onChange={(e) => setArquivos([...e.target.files])} />
      {arquivos.length > 0 && <ul className="mt-3 space-y-0.5 text-sm">{arquivos.map((f) => <li key={f.name} className="truncate">• {f.name}</li>)}</ul>}
    </div>
  )
}

function Lista({ notas, titulo, vazio }) {
  const [busca, setBusca] = useState('')
  const q = busca.trim().toUpperCase()
  const vis = useMemo(() => notas.filter((n) => !q || `${n.numero} ${n.nome} ${n.cnpj} ${n.chave}`.toUpperCase().includes(q)), [notas, q])
  return (
    <div className="card mb-6 overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 px-5 py-4">
        <div className="mr-auto font-semibold text-navy">{titulo} ({notas.length})</div>
        <input className="input !w-64 !py-1.5 text-sm" placeholder="Número, fornecedor, CNPJ..." value={busca} onChange={(e) => setBusca(e.target.value)} />
      </div>
      {notas.length === 0 ? <div className="px-5 pb-5 text-sm text-muted">{vazio}</div> : (
        <TabelaRolavel>
          <table className="w-full min-w-[900px] text-xs">
            <thead><tr className="bg-navy-50 text-left text-muted">
              <th className="px-5 py-2">Número</th><th>Série</th><th>Data</th><th>CNPJ/CPF</th><th>Fornecedor/cliente</th><th className="text-right">Valor</th><th className="pl-4">Situação</th><th>Chave de acesso</th>
            </tr></thead>
            <tbody>{vis.slice(0, 500).map((n, i) => (
              <tr key={i} className="border-t border-line">
                <td className="num px-5 py-1.5">{n.numero}</td><td className="num">{n.serie}</td><td className="num">{dataBR(n.data)}</td>
                <td className="num">{cnpj(n.cnpj)}</td><td className="max-w-[260px] truncate" title={n.nome}>{n.nome || '—'}</td>
                <td className="num text-right">{n.valor != null ? brl(n.valor) : '—'}</td><td className="pl-4">{n.cancelada ? 'Cancelada' : ''}</td>
                <td className="num text-muted">{n.chave}</td>
              </tr>
            ))}</tbody>
          </table>
          {vis.length > 500 && <div className="px-5 py-2 text-xs text-muted">Mostrando 500 de {vis.length}. A lista completa está no Excel.</div>}
        </TabelaRolavel>
      )}
    </div>
  )
}

// Comparar duas listas de notas: o que está numa e falta na outra, com número, valor, fornecedor e data
export default function Comparar() {
  const [a, setA] = useState([])
  const [b, setB] = useState([])
  const [filtro, setFiltro] = useState({ cnpj: '', de: '', ate: '' })
  const [job, setJob] = useState(null)
  const [res, setRes] = useState(null)
  const [erro, setErro] = useState(null)

  const comparar = async () => {
    setErro(null); setRes(null)
    const fd = new FormData()
    a.forEach((f) => fd.append('a', f))
    b.forEach((f) => fd.append('b', f))
    const q = new URLSearchParams(Object.entries(filtro).filter(([, v]) => v)).toString()
    try {
      const { job: j } = await api.upload(`/api/comparar${q ? `?${q}` : ''}`, fd)
      const r = await aguardar(j, setJob)
      setRes(r)
      baixar(r.excel)
    } catch (e) { setErro(e.message) } finally { setJob(null) }
  }

  const r = res?.resumo
  return (
    <>
      <Titulo sub="Compara duas listas de notas fiscais (por exemplo, a planilha do SEFAZ com a do sistema do cliente ou com o SPED) e mostra o que está numa e falta na outra">
        Comparar notas
      </Titulo>
      <div className="mb-4 flex flex-col gap-4 md:flex-row">
        <Lado rotulo="Lista A" arquivos={a} setArquivos={setA} />
        <Lado rotulo="Lista B" arquivos={b} setArquivos={setB} />
      </div>
      <div className="card mb-6 flex flex-wrap items-end gap-3 p-5">
        <label className="text-sm text-muted">CNPJ do fornecedor/cliente (opcional)
          <input className="input mt-1 !w-56" value={filtro.cnpj} onChange={(e) => setFiltro({ ...filtro, cnpj: e.target.value })} placeholder="só as notas desse CNPJ" /></label>
        <label className="text-sm text-muted">Emitidas de
          <input type="date" className="input mt-1 !w-44" value={filtro.de} onChange={(e) => setFiltro({ ...filtro, de: e.target.value })} /></label>
        <label className="text-sm text-muted">até
          <input type="date" className="input mt-1 !w-44" value={filtro.ate} onChange={(e) => setFiltro({ ...filtro, ate: e.target.value })} /></label>
        <button className="btn-gold ml-auto" disabled={!a.length || !b.length || !!job} onClick={comparar}><Icon name="play" />{job ? 'Comparando...' : 'Comparar'}</button>
      </div>
      {job && <div className="mb-4"><Progresso job={job} /></div>}
      {erro && <div className="mb-4"><Aviso tipo="erro">{erro}</Aviso></div>}
      {res && (
        <>
          <div className="mb-3 text-xs text-muted"><b>A:</b> {res.nome_a}<br /><b>B:</b> {res.nome_b}</div>
          {res.avisos.map((x, i) => <div key={i} className="mb-2"><Aviso>{x}</Aviso></div>)}
          <div className="mb-4"><ArquivoGerado arquivo={res.excel} /></div>
          <div className="mb-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
            <Kpi rotulo="Notas em A" valor={r.notas_a} detalhe={brl(r.valor_a)} />
            <Kpi rotulo="Notas em B" valor={r.notas_b} detalhe={brl(r.valor_b)} />
            <Kpi rotulo="Nas duas" valor={r.nas_duas} />
            <Kpi rotulo="Só em A (faltam em B)" valor={r.so_a} detalhe={brl(r.valor_so_a)} tom={r.so_a ? 'risco' : undefined} />
            <Kpi rotulo="Só em B (faltam em A)" valor={r.so_b} detalhe={brl(r.valor_so_b)} tom={r.so_b ? 'risco' : undefined} />
          </div>
          <Lista notas={res.so_a} titulo="Só em A: faltam em B" vazio="Todas as notas de A estão em B." />
          <Lista notas={res.so_b} titulo="Só em B: faltam em A" vazio="Todas as notas de B estão em A." />
          <div className="card mb-6 overflow-hidden">
            <div className="px-5 py-4 font-semibold text-navy">Nas duas com valor, data ou situação diferente ({res.diferentes.length})</div>
            {res.diferentes.length > 0 && (
              <TabelaRolavel>
                <table className="w-full min-w-[900px] text-xs">
                  <thead><tr className="bg-navy-50 text-left text-muted">
                    <th className="px-5 py-2">Número</th><th>Fornecedor/cliente</th><th>Data A</th><th>Data B</th><th className="text-right">Valor A</th><th className="text-right">Valor B</th><th className="text-right">Diferença (A − B)</th><th className="pl-4">O que difere</th>
                  </tr></thead>
                  <tbody>{res.diferentes.slice(0, 500).map((d, i) => (
                    <tr key={i} className="border-t border-line">
                      <td className="num px-5 py-1.5">{d.a.numero}</td><td className="max-w-[240px] truncate">{d.a.nome || d.b.nome || cnpj(d.a.cnpj)}</td>
                      <td className="num">{dataBR(d.a.data)}</td><td className="num">{dataBR(d.b.data)}</td>
                      <td className="num text-right">{d.a.valor != null ? brl(d.a.valor) : '—'}</td><td className="num text-right">{d.b.valor != null ? brl(d.b.valor) : '—'}</td>
                      <td className="num text-right">{brl(d.diferenca)}</td><td className="pl-4">{d.campos.join(', ')}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </TabelaRolavel>
            )}
          </div>
        </>
      )}
    </>
  )
}
