import React, { useEffect, useMemo, useState } from 'react'
import { api, brl, competencia } from '../api'

const COR = { ALTA: 'bg-red-50 text-bad', MEDIA: 'bg-amber-50 text-warn' }

// Quadro de alertas de possível malha fiscal (cruzamentos que o fisco faz com a escrituração do cliente)
export function ResumoMalha({ itens, ir }) {
  const com = itens.filter((m) => m && (m.total > 0 || m.erro))
  if (!com.length) return null
  return (
    <div className="mb-6 rounded-xl border border-red-200 bg-red-50/60 p-5">
      <div className="mb-1 font-semibold text-bad">⚠ Atenção: possível malha fiscal</div>
      <div className="mb-3 text-sm text-ink">
        A escrituração importada tem pontos que o fisco cruza automaticamente (notas x EFD, devoluções, créditos
        vedados, apuração). Corrija ou retifique antes que a SEF ou a Receita intimem o cliente.
      </div>
      {com.map((m) => (
        <div key={m.empresa_id} className="mb-3 rounded-lg bg-white p-3">
          <div className="flex items-center justify-between">
            <div className="text-sm font-semibold">{m.nome}: {m.alta} alerta(s) de gravidade alta · {m.media} média</div>
            {ir && <button className="btn-ghost !py-1 text-xs" onClick={() => ir('empresa', m.empresa_id)}>Ver todos</button>}
          </div>
          <ul className="mt-2 space-y-1 text-xs">
            {(m.principais || []).map((a, i) => (
              <li key={i}><span className={`mr-2 rounded px-1.5 py-0.5 font-semibold ${COR[a.gravidade]}`}>{a.gravidade === 'ALTA' ? 'Alta' : 'Média'}</span>
                {a.titulo} — {competencia(a.periodo)}{a.operacao ? ` · ${a.operacao}` : ''}{a.numero ? ` · nº ${a.numero}` : ''} · {a.documento}{a.valor != null ? ` · ${brl(a.valor)}` : ''}</li>
            ))}
          </ul>
          {m.erro && <div className="mt-1 text-xs text-bad">Não foi possível concluir a conferência: {m.erro}</div>}
        </div>
      ))}
    </div>
  )
}

export function MalhaEmpresa({ empresaId }) {
  const [d, setD] = useState(undefined)
  const [tipo, setTipo] = useState(null)      // grupo aberto
  const [aberto, setAberto] = useState(null)  // alerta aberto dentro do grupo
  const [limite, setLimite] = useState(50)
  useEffect(() => { setD(undefined); api.get(`/api/empresas/${empresaId}/malha`).then(setD).catch(() => setD(null)) }, [empresaId])
  // um resumo por tipo de alerta; o detalhe abre ao clicar
  const grupos = useMemo(() => {
    const g = {}
    for (const a of d?.alertas || []) {
      const x = (g[a.codigo || a.titulo] ||= { chave: a.codigo || a.titulo, titulo: a.titulo, gravidade: a.gravidade, itens: [], meses: new Set(), valor: 0 })
      x.itens.push(a); if (a.periodo) x.meses.add(a.periodo); x.valor += a.valor || 0
      if (a.gravidade === 'ALTA') x.gravidade = 'ALTA'
    }
    return Object.values(g).sort((a, b) => (a.gravidade === b.gravidade ? b.valor - a.valor : a.gravidade === 'ALTA' ? -1 : 1))
  }, [d])
  if (d === undefined) return <div className="card mb-6 px-5 py-4 text-sm text-muted">Malha fiscal: conferindo os arquivos importados...</div>
  if (!d) return null
  const faixa = (ms) => { const l = [...ms].sort(); return l.length ? (l.length === 1 ? competencia(l[0]) : `${competencia(l[0])} a ${competencia(l[l.length - 1])} (${l.length} meses)`) : '—' }
  return (
    <div className={`card mb-6 overflow-hidden ${d.total ? 'border-red-200' : ''}`}>
      <div className="flex items-baseline justify-between px-5 py-4">
        <div className={`font-semibold ${d.total ? 'text-bad' : 'text-navy'}`}>
          {d.total ? `⚠ Possível malha fiscal: ${d.alta} alerta(s) de gravidade alta · ${d.media} média` : 'Malha fiscal: nenhum indício nos arquivos importados'}
        </div>
        <div className="text-xs text-muted">Clique num tipo para ver as notas · lista completa na aba "Malha fiscal" do Excel</div>
      </div>
      {d.total > 0 && (
        <table className="w-full text-xs">
          <thead><tr className="bg-navy-50 text-left text-muted">
            <th className="px-5 py-2">Gravidade</th><th>Tipo de alerta</th><th>Competências</th><th className="text-right">Alertas</th><th className="pr-5 text-right">Valor</th>
          </tr></thead>
          <tbody>
            {grupos.map((g) => (
              <React.Fragment key={g.chave}>
                <tr className="cursor-pointer border-t border-line hover:bg-navy-50/60" onClick={() => { setTipo(tipo === g.chave ? null : g.chave); setAberto(null); setLimite(50) }}>
                  <td className="px-5 py-2"><span className={`rounded px-1.5 py-0.5 font-semibold ${COR[g.gravidade]}`}>{g.gravidade === 'ALTA' ? 'Alta' : 'Média'}</span></td>
                  <td className="font-medium">{tipo === g.chave ? '▾ ' : '▸ '}{g.titulo}</td><td>{faixa(g.meses)}</td>
                  <td className="num text-right">{g.itens.length.toLocaleString('pt-BR')}</td>
                  <td className="num pr-5 text-right">{brl(g.valor)}</td>
                </tr>
                {tipo === g.chave && (
                  <tr><td colSpan={5} className="bg-navy-50/30 px-5 py-3">
                    <div className="mb-2 leading-relaxed"><b>Fundamento:</b> {g.itens[0].fundamento}<br /><b>Como corrigir:</b> {g.itens[0].corrigir}</div>
                    <table className="w-full">
                      <thead><tr className="text-left text-muted"><th className="py-1">Competência</th><th>Entrada/Saída</th><th>Nº da nota</th><th>Documento</th><th className="text-right">Valor</th></tr></thead>
                      <tbody>
                        {g.itens.slice(0, limite).map((a, i) => (
                          <React.Fragment key={i}>
                            <tr className="cursor-pointer border-t border-line hover:bg-white" onClick={() => setAberto(aberto === i ? null : i)}>
                              <td className="py-1.5">{competencia(a.periodo)}</td><td>{a.operacao || '—'}</td>
                              <td className="max-w-[220px] truncate" title={a.numero}>{a.numero || '—'}</td><td>{a.documento}</td>
                              <td className="num text-right">{a.valor != null ? brl(a.valor) : '—'}</td>
                            </tr>
                            {aberto === i && (a.detalhe || a.chave || (a.numero && a.numero.includes(','))) && (
                              <tr><td colSpan={5} className="pb-2 leading-relaxed text-muted">
                                {a.numero && a.numero.includes(',') && <div><b>Notas:</b> {a.numero}</div>}
                                {a.detalhe && <div><b>Detalhe:</b> {a.detalhe}</div>}
                                {a.chave && <div><b>Chave:</b> {a.chave}</div>}
                              </td></tr>
                            )}
                          </React.Fragment>
                        ))}
                      </tbody>
                    </table>
                    {g.itens.length > limite && <button className="mt-2 text-xs font-semibold text-navy hover:underline" onClick={() => setLimite(limite + 200)}>Mostrar mais ({g.itens.length - limite} restantes)</button>}
                  </td></tr>
                )}
              </React.Fragment>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
