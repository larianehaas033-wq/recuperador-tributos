import React, { useEffect, useMemo, useState } from 'react'
import { api, brl, cnpj, competencia } from '../api'
import { Aviso, Icon, Kpi, TabelaRolavel, Titulo } from '../ui'
import { ArquivoGerado, baixar } from './Analise'

const GRAV = { ALTA: ['Alta', 'bg-red-50 text-bad'], MEDIA: ['Média', 'bg-amber-50 text-warn'], BAIXA: ['Baixa', 'bg-navy-50 text-muted'] }
const POR_PAGINA = 100

const dataBR = (d) => (d && d.length >= 10 ? `${d.slice(8, 10)}/${d.slice(5, 7)}/${d.slice(0, 4)}` : d || '')
const valor = (v) => (typeof v === 'number' ? v.toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 4 }) : (v ?? '—'))

// Cruzamento SPED x SEFAZ: a escrituração do cliente contra as notas autorizadas (XML ou planilha do DF-e)
export default function Cruzamento({ id, ir }) {
  const [periodo, setPeriodo] = useState('')
  const [d, setD] = useState(null)
  const [erro, setErro] = useState(null)
  const [empresa, setEmpresa] = useState(null)
  const [filtro, setFiltro] = useState({ gravidade: '', codigo: '', operacao: '', busca: '' })
  const [pag, setPag] = useState(1)
  const [aberto, setAberto] = useState(null)
  const [gerando, setGerando] = useState(false)
  const [arquivo, setArquivo] = useState(null)

  useEffect(() => { api.get(`/api/empresas/${id}`).then((r) => setEmpresa(r.empresa)).catch(() => {}) }, [id])
  useEffect(() => {
    setD(null); setErro(null); setPag(1); setAberto(null)
    api.get(`/api/empresas/${id}/cruzamento${periodo ? `?periodo=${periodo}` : ''}`).then(setD).catch((e) => setErro(e.message))
  }, [id, periodo])

  const lista = useMemo(() => {
    if (!d) return []
    const q = filtro.busca.trim().toUpperCase()
    return d.inconsistencias.filter((a) => (!filtro.gravidade || a.gravidade === filtro.gravidade)
      && (!filtro.codigo || a.codigo === filtro.codigo) && (!filtro.operacao || a.operacao === filtro.operacao)
      && (!q || `${a.numero} ${a.produto} ${a.participante} ${a.chave} ${a.titulo}`.toUpperCase().includes(q)))
  }, [d, filtro])

  const gerarExcel = async () => {
    setGerando(true); setArquivo(null)
    try { const r = await api.post(`/api/empresas/${id}/cruzamento/abrir`, { periodo: periodo || null }); baixar(r); setArquivo(r) }
    catch (e) { setArquivo({ erro: e.message }) }
    finally { setGerando(false) }
  }
  const mudar = (k, v) => { setFiltro((f) => ({ ...f, [k]: v })); setPag(1); setAberto(null) }

  const res = d?.resumo
  const vis = lista.slice((pag - 1) * POR_PAGINA, pag * POR_PAGINA)
  const paginas = Math.max(1, Math.ceil(lista.length / POR_PAGINA))

  return (
    <>
      <button className="mb-3 flex items-center gap-1 text-sm text-muted hover:text-navy" onClick={() => ir('empresa', id)}><Icon name="voltar" />{empresa?.nome || 'Empresa'}</button>
      <Titulo sub={`${empresa ? cnpj(empresa.cnpj) + ' · ' : ''}EFD ICMS/IPI e EFD-Contribuições x notas autorizadas (XML ou planilha do DF-e), nota a nota e produto a produto`}
        acoes={<>
          <select className="input !w-auto !py-1.5" value={periodo} onChange={(e) => setPeriodo(e.target.value)}>
            <option value="">Todos os meses</option>
            {(d?.meses || []).map((m) => <option key={m} value={m}>{competencia(m)}</option>)}
          </select>
          <button className="btn-primary" disabled={gerando || !d} onClick={gerarExcel}><Icon name="excel" />{gerando ? 'Gerando...' : 'Abrir em Excel'}</button>
        </>}>
        Cruzamento SPED x SEFAZ
      </Titulo>

      {arquivo && <div className="mb-4"><ArquivoGerado arquivo={arquivo} /></div>}
      {erro && <Aviso tipo="erro">{erro}</Aviso>}
      {!d && !erro && <div className="card p-6 text-sm text-muted">Cruzando o SPED com as notas do SEFAZ...</div>}

      {d && (
        <>
          {d.avisos.length > 0 && <div className="mb-4 space-y-2">{d.avisos.map((a, i) => <Aviso key={i}>{a}</Aviso>)}</div>}

          {res.notas_conferidas > 0 || res.total > 0 ? (
            <div className="mb-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Kpi rotulo="Notas conferidas" valor={res.notas_conferidas} detalhe={`${res.notas_sped} no SPED · ${res.notas_sefaz} no SEFAZ`} />
              <Kpi rotulo="Itens conferidos" valor={res.itens_conferidos} detalhe={res.cobertura_ini ? `SEFAZ de ${dataBR(res.cobertura_ini)} a ${dataBR(res.cobertura_fim)}` : ''} />
              <Kpi rotulo="Gravidade alta" valor={res.alta} tom={res.alta ? 'risco' : undefined} detalhe="Imposto a menor ou crédito a maior" />
              <Kpi rotulo="Gravidade média" valor={res.media} tom={res.media ? 'verificar' : undefined} detalhe="Dado diferente do documento" />
              <Kpi rotulo="Baixa (conferir)" valor={res.baixa} detalhe="Forma de escriturar ou crédito não usado" />
            </div>
          ) : null}

          {res.por_tipo.length > 0 && (
            <div className="card mb-6 overflow-hidden">
              <div className="flex items-baseline justify-between px-5 py-4">
                <div className="font-semibold text-navy">Resumo por tipo</div>
                <div className="text-xs text-muted">Clique num tipo para ver só ele</div>
              </div>
              <table className="w-full text-sm">
                <thead className="bg-navy-50"><tr>
                  <th className="th">Gravidade</th><th className="th">Inconsistência</th><th className="th">Escrituração</th>
                  <th className="th text-right">Ocorrências</th><th className="th text-right">Notas</th><th className="th text-right">Diferença (SPED − SEFAZ)</th>
                </tr></thead>
                <tbody>
                  {res.por_tipo.map((t) => (
                    <tr key={t.codigo + t.gravidade} onClick={() => mudar('codigo', filtro.codigo === t.codigo ? '' : t.codigo)}
                      className={`cursor-pointer border-t border-line hover:bg-navy-50/60 ${filtro.codigo === t.codigo ? 'bg-gold/10' : ''}`}>
                      <td className="td"><span className={`chip ${GRAV[t.gravidade][1]}`}>{GRAV[t.gravidade][0]}</span></td>
                      <td className="td">{t.titulo}</td><td className="td text-muted">{t.escrituracao}</td>
                      <td className="td num text-right">{t.qtd}</td><td className="td num text-right">{t.notas}</td>
                      <td className="td num text-right">{t.diferenca ? brl(t.diferenca) : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {res.total === 0 && res.notas_conferidas > 0 && <Aviso tipo="ok">Nenhuma inconsistência entre o SPED e as notas do SEFAZ importadas.</Aviso>}

          {res.total > 0 && (
            <div className="card overflow-hidden">
              <div className="flex flex-wrap items-center gap-2 px-5 py-4">
                <div className="mr-auto font-semibold text-navy">Inconsistências ({lista.length})</div>
                <select className="input !w-auto !py-1.5 text-sm" value={filtro.gravidade} onChange={(e) => mudar('gravidade', e.target.value)}>
                  <option value="">Todas as gravidades</option><option value="ALTA">Alta</option><option value="MEDIA">Média</option><option value="BAIXA">Baixa</option>
                </select>
                <select className="input !w-auto !py-1.5 text-sm" value={filtro.operacao} onChange={(e) => mudar('operacao', e.target.value)}>
                  <option value="">Entradas e saídas</option><option value="Entrada">Entradas</option><option value="Saída">Saídas</option>
                </select>
                <input className="input !w-56 !py-1.5 text-sm" placeholder="Nº da nota, produto, CNPJ..." value={filtro.busca} onChange={(e) => mudar('busca', e.target.value)} />
                {filtro.codigo && <button className="btn-ghost !py-1 text-xs" onClick={() => mudar('codigo', '')}>Limpar tipo</button>}
              </div>
              <TabelaRolavel>
                <table className="w-full min-w-[1100px] text-xs">
                  <thead><tr className="bg-navy-50 text-left text-muted">
                    <th className="px-5 py-2">Gravidade</th><th>Inconsistência</th><th>Entrada/Saída</th><th>Data</th><th>Nº da nota</th>
                    <th>Item</th><th>Produto</th><th>Campo</th><th className="text-right">No SPED</th><th className="text-right">No SEFAZ</th><th className="pr-5 text-right">Diferença</th>
                  </tr></thead>
                  <tbody>
                    {vis.map((a, i) => (
                      <React.Fragment key={i}>
                        <tr className="cursor-pointer border-t border-line hover:bg-navy-50/60" onClick={() => setAberto(aberto === i ? null : i)}>
                          <td className="px-5 py-2"><span className={`chip ${GRAV[a.gravidade][1]}`}>{GRAV[a.gravidade][0]}</span></td>
                          <td className="max-w-[280px] pr-2">{a.titulo}</td><td>{a.operacao}</td><td className="num">{dataBR(a.data)}</td>
                          <td className="num">{a.numero}</td><td className="num max-w-[70px] truncate" title={a.num_item || ''}>{a.num_item || '—'}</td>
                          <td className="max-w-[220px] truncate" title={a.produto}>{a.produto || '—'}</td><td>{a.campo}</td>
                          <td className="num text-right">{valor(a.sped)}</td><td className="num text-right">{valor(a.sefaz)}</td>
                          <td className="num pr-5 text-right">{a.diferenca != null ? brl(a.diferenca) : '—'}</td>
                        </tr>
                        {aberto === i && (
                          <tr className="bg-navy-50/40"><td colSpan={11} className="px-5 py-3 leading-relaxed">
                            <div><b>Escrituração:</b> {a.escrituracao} · competência {competencia(a.periodo)}{a.participante ? ` · participante ${cnpj(a.participante)}` : ''}</div>
                            {a.detalhe && <div><b>Detalhe:</b> {a.detalhe}</div>}
                            {a.chave && <div><b>Chave:</b> <span className="num">{a.chave}</span></div>}
                            <div><b>Como corrigir:</b> {a.corrigir}</div>
                            <div><b>Fundamento:</b> {a.fundamento}</div>
                          </td></tr>
                        )}
                      </React.Fragment>
                    ))}
                  </tbody>
                </table>
              </TabelaRolavel>
              {paginas > 1 && (
                <div className="flex items-center justify-end gap-2 border-t border-line px-5 py-3 text-xs">
                  <button className="btn-ghost !py-1" disabled={pag === 1} onClick={() => { setPag(pag - 1); setAberto(null) }}>Anterior</button>
                  <span className="text-muted">Página {pag} de {paginas}</span>
                  <button className="btn-ghost !py-1" disabled={pag === paginas} onClick={() => { setPag(pag + 1); setAberto(null) }}>Próxima</button>
                </div>
              )}
            </div>
          )}
        </>
      )}
    </>
  )
}
