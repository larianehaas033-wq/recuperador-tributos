import React, { Fragment, useEffect, useState } from 'react'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { aguardar, api, brl, cnpj, competencia, dataHora, NATUREZA, VIA } from '../api'
import { Aviso, Confianca, Icon, Kpi, Progresso, Titulo } from '../ui'
import { Conferencia } from '../Periodo'
import ProvasPerdcomp from './ProvasPerdcomp'

const CORES = { PIS: '#0B1F3A', COFINS: '#4E6A93', ICMS: '#C9A24B' }

function Itens({ id, filtroInicial, teses, operacao }) {
  const [f, setF] = useState({ tese: '', tributo: '', natureza: '', confianca: '', busca: '', ...filtroInicial })
  const [pag, setPag] = useState(1)
  const [d, setD] = useState({ total: 0, itens: [] })

  useEffect(() => { setF((x) => ({ ...x, ...filtroInicial })); setPag(1) }, [filtroInicial])
  useEffect(() => {
    const q = new URLSearchParams({ pagina: pag, por_pagina: 50 })
    Object.entries(f).forEach(([k, v]) => v && q.set(k, v))
    if (operacao) q.set('operacao', operacao)
    api.get(`/api/analises/${id}/creditos?${q}`).then(setD)
  }, [id, f, pag, operacao])

  const set = (k) => (e) => { setPag(1); setF({ ...f, [k]: e.target.value }) }
  const paginas = Math.max(1, Math.ceil(d.total / 50))

  return (
    <div className="card overflow-hidden">
      <div className="grid gap-2 border-b border-line p-4 md:grid-cols-5">
        <select className="input" value={f.tese} onChange={set('tese')}>
          <option value="">Todas as teses</option>
          {Object.entries(teses).map(([k, v]) => <option key={k} value={k}>{v.nome}</option>)}
        </select>
        <select className="input" value={f.tributo} onChange={set('tributo')}>
          <option value="">Todos os tributos</option><option>PIS</option><option>COFINS</option><option>ICMS</option>
        </select>
        <select className="input" value={f.natureza} onChange={set('natureza')}>
          <option value="">Toda natureza</option>
          {Object.entries(NATUREZA).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select className="input" value={f.confianca} onChange={set('confianca')}>
          <option value="">Comprovados e não comprovados</option><option value="ALTA">Comprovados</option><option value="BAIXA">Não comprovados</option>
        </select>
        <input className="input" placeholder="Buscar chave, NCM, produto" value={f.busca} onChange={set('busca')} />
      </div>
      <div className="overflow-x-auto">
        <table className="w-full whitespace-nowrap">
          <thead className="bg-navy-50"><tr>
            <th className="th">Nota (chave, número e item) / Data</th><th className="th">Produto</th><th className="th">NCM</th><th className="th">CFOP</th>
            <th className="th">CST</th><th className="th text-right">Base original</th><th className="th text-right">Valor pago</th>
            <th className="th text-right">A recuperar</th><th className="th text-right">Corrigido</th><th className="th">Tese</th><th className="th">Situação</th>
          </tr></thead>
          <tbody>
            {d.itens.map((c) => (
              <tr key={c.id} className={c.prescrito || c.excluido ? 'opacity-50' : ''} title={c.observacao || ''}>
                <td className="td"><div className="font-mono text-[11px]">{c.chave || '(consolidado)'}</div><div className="text-xs text-muted">{c.num_doc ? `Nota ${c.num_doc}${c.num_item ? ` · item ${Number(c.num_item) || c.num_item}` : ''} · ` : ''}{c.data} · {c.tributo}</div></td>
                <td className="td max-w-[220px] truncate">{c.descricao || '—'}<div className="text-xs text-muted">{c.cod_item}</div></td>
                <td className="td num">{c.ncm || '—'}</td>
                <td className="td num">{c.cfop || '—'}</td>
                <td className="td num">{c.cst_escriturado || '—'}{c.cst_correto && c.cst_correto !== c.cst_escriturado ? <span className="text-ok"> → {c.cst_correto}</span> : ''}</td>
                <td className="td num text-right">{brl(c.base_original)}</td>
                <td className="td num text-right">{brl(c.valor_pago)}</td>
                <td className={`td num text-right font-semibold ${c.natureza === 'RISCO' ? 'text-bad' : ''}`}>{brl(c.valor_recuperar)}</td>
                <td className="td num text-right">{c.natureza === 'RISCO' ? '—' : brl(c.valor_corrigido + c.valor_saldo_credor)}</td>
                <td className="td text-xs">{teses[c.tese]?.nome || c.tese}{c.prescrito ? <span className="chip ml-1 bg-red-50 text-bad">prescrito</span> : ''}</td>
                <td className="td"><Confianca v={c.confianca === 'ALTA' ? 'ALTA' : 'BAIXA'} />{c.confianca !== 'ALTA' && c.observacao && <Obs texto={c.observacao} />}</td>
              </tr>
            ))}
            {d.itens.length === 0 && <tr><td className="td py-8 text-center text-muted" colSpan={11}>Nenhum item com esses filtros.</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="flex items-center justify-between border-t border-line px-4 py-3 text-sm text-muted">
        <span className="num">{d.total} itens</span>
        <div className="flex items-center gap-2">
          <button className="btn-ghost !py-1" disabled={pag <= 1} onClick={() => setPag(pag - 1)}>Anterior</button>
          <span className="num">{pag} / {paginas}</span>
          <button className="btn-ghost !py-1" disabled={pag >= paginas} onClick={() => setPag(pag + 1)}>Próxima</button>
        </div>
      </div>
    </div>
  )
}

const COR_SIT = { MENOR: 'bg-red-50 text-bad', FORA_EFD: 'bg-red-50 text-bad', MAIOR: 'bg-amber-50 text-warn', SEM_C170: 'bg-amber-50 text-warn', SEM_XML: 'bg-amber-50 text-warn', CREDITADO: 'bg-emerald-50 text-emerald-700' }

function Compras({ id }) {
  const [sit, setSit] = useState('')
  const [busca, setBusca] = useState('')
  const [pag, setPag] = useState(1)
  const [d, setD] = useState(null)
  useEffect(() => {
    const q = new URLSearchParams({ pagina: pag, por_pagina: 50 })
    if (sit) q.set('situacao', sit)
    if (busca) q.set('busca', busca)
    api.get(`/api/analises/${id}/compras?${q}`).then(setD)
  }, [id, sit, busca, pag])
  if (!d) return null
  const paginas = Math.max(1, Math.ceil(d.total / 50))
  const v = (x) => (x == null ? '—' : brl(x))
  return (
    <div className="card overflow-hidden">
      <div className="border-b border-line p-4">
        <div className="mb-3 font-semibold">Todos os produtos de compra: destacado pelo fornecedor x creditado na EFD</div>
        <div className="flex flex-wrap gap-2">
          <button className={`chip ${!sit ? 'bg-navy text-white' : 'bg-navy-100 text-navy'}`} onClick={() => { setSit(''); setPag(1) }}>Todos</button>
          {d.resumo.map((r) => (
            <button key={r.situacao} className={`chip ${sit === r.situacao ? 'bg-navy text-white' : COR_SIT[r.situacao] || 'bg-navy-100 text-navy'}`}
              onClick={() => { setSit(r.situacao); setPag(1) }}>
              {r.nome}: {r.itens} itens · destacado {brl(r.destacado)} · creditado {brl(r.creditado)}
            </button>
          ))}
        </div>
        <input className="input mt-3 w-full md:w-96" placeholder="Buscar produto, NCM, nº da nota ou chave" value={busca}
          onChange={(e) => { setBusca(e.target.value); setPag(1) }} />
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr>
            {['Nota', 'Data', 'Item', 'Produto', 'NCM', 'CFOP', 'CST fornecedor', 'CST na EFD', 'Valor', 'ICMS destacado', 'ICMS creditado', 'Diferença', 'Situação'].map((h) => <th key={h} className="th">{h}</th>)}
          </tr></thead>
          <tbody>
            {d.itens.map((r, i) => (
              <tr key={i}>
                <td className="td num">{r.nota}</td>
                <td className="td num">{r.data}</td>
                <td className="td num">{r.item}</td>
                <td className="td">{r.descricao}</td>
                <td className="td num">{r.ncm}</td>
                <td className="td num">{r.cfop}</td>
                <td className="td num">{r.cst_fornecedor || '—'}</td>
                <td className="td num">{r.cst_efd || '—'}</td>
                <td className="td num text-right">{v(r.valor)}</td>
                <td className="td num text-right">{v(r.destacado)}</td>
                <td className="td num text-right">{v(r.creditado)}</td>
                <td className={`td num text-right ${r.diferenca > 0.009 ? 'font-semibold text-bad' : ''}`}>{v(r.diferenca)}</td>
                <td className="td"><span className={`chip ${COR_SIT[r.situacao] || 'bg-navy-100 text-navy'}`}>{d.situacoes[r.situacao]}</span></td>
              </tr>
            ))}
            {d.itens.length === 0 && <tr><td className="td py-8 text-center text-muted" colSpan={13}>Nenhum produto de compra no período.</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="flex items-center justify-between border-t border-line px-4 py-3 text-sm text-muted">
        <span className="num">{d.total} itens</span>
        <div className="flex items-center gap-2">
          <button className="btn-ghost !py-1" disabled={pag <= 1} onClick={() => setPag(pag - 1)}>Anterior</button>
          <span className="num">{pag} / {paginas}</span>
          <button className="btn-ghost !py-1" disabled={pag >= paginas} onClick={() => setPag(pag + 1)}>Próxima</button>
        </div>
      </div>
    </div>
  )
}

function Operacao({ id, op, dados, teses }) {
  const saida = op === 'SAIDA'
  if (!dados) return <Aviso tipo="info">Analise de novo para ver este painel.</Aviso>
  return (
    <div className="space-y-4">
      {saida && dados.notas_sem_produtos > 0 && (
        <Aviso tipo="erro">
          {dados.notas_sem_produtos} notas de venda ({brl(dados.valor_sem_produtos)}) estão só resumidas na EFD-Contribuições (NFC-e, registro C175), sem os produtos. Importe os XMLs dessas NFC-e e analise de novo: o valor a recuperar vai mudar.
        </Aviso>
      )}
      <div className="grid gap-3 md:grid-cols-4">
        <Kpi rotulo={saida ? 'Vendas examinadas' : 'Compras examinadas'} valor={brl(dados.valor_operacoes)}
          detalhe={`${dados.notas} notas · ${dados.itens} itens`} />
        <Kpi rotulo="A recuperar comprovado" valor={brl(dados.recuperar_corrigido)} detalhe="Corrigido pela Selic" destaque />
        <Kpi rotulo="Não comprovado" valor={brl(dados.nao_comprovado)} detalhe="Fora dos totais" tom="verificar" />
        <Kpi rotulo="Riscos comprovados" valor={brl(dados.riscos)} detalhe="Podem ser cobrados" tom="risco" />
      </div>
      {!saida && <div className="text-sm font-semibold">Achados nas compras</div>}
      <Itens id={id} filtroInicial={{}} teses={teses} operacao={op} />
      {!saida && <Compras id={id} />}
    </div>
  )
}

function RevisaoNcm({ id, ncms, teses, onMudou }) {
  const [job, setJob] = useState(null)
  const decidir = async (n, decisao) => {
    const { job: j } = await api.post(`/api/analises/${id}/revisao`, { ncm: n.ncm, tese: n.tese, decisao })
    await aguardar(j, setJob)
    setJob(null)
    onMudou()
  }
  return (
    <div className="space-y-3">
      <Aviso tipo="ok">Esta conferência é opcional. O programa já confere cada NCM pela lista legal, pela descrição do produto e pelos XMLs de compra. Use os botões só se quiser corrigir um caso específico: <b>Confirmar</b> leva o NCM para os totais, <b>Descartar</b> tira o NCM desta tese para este cliente.</Aviso>
      {job && <Progresso job={job} />}
      <div className="card overflow-hidden">
        <table className="w-full">
          <thead className="bg-navy-50"><tr>
            <th className="th">NCM</th><th className="th">Produto (exemplo)</th><th className="th">Tese</th><th className="th">Itens</th>
            <th className="th text-right">Valor</th><th className="th">Situação</th><th className="th text-right">Ajuste manual</th>
          </tr></thead>
          <tbody>
            {ncms.map((n) => (
              <tr key={n.ncm + n.tese}>
                <td className="td num font-semibold">{n.ncm}</td>
                <td className="td max-w-[260px] truncate">{n.descricao}</td>
                <td className="td text-xs">{teses[n.tese]?.nome}</td>
                <td className="td num">{n.itens}</td>
                <td className="td num text-right">{brl(n.valor)}</td>
                <td className="td"><Confianca v={n.decisao === 'CONFIRMADO' ? 'ALTA' : (n.confianca === 'ALTA' ? 'ALTA' : 'BAIXA')} /></td>
                <td className="td text-right">
                  {n.decisao ? (
                    <span className="inline-flex items-center gap-2 text-xs">
                      <span className={n.decisao === 'CONFIRMADO' ? 'font-semibold text-ok' : 'font-semibold text-bad'}>{n.decisao === 'CONFIRMADO' ? 'Confirmado' : 'Descartado'}</span>
                      <button className="text-muted underline" disabled={!!job} onClick={() => decidir(n, 'LIMPAR')}>desfazer</button>
                    </span>
                  ) : (
                    <span className="inline-flex gap-1">
                      <button className="btn-ghost !px-2 !py-1 text-xs text-ok" disabled={!!job} onClick={() => decidir(n, 'CONFIRMADO')}><Icon name="check" className="h-3.5 w-3.5" />Confirmar</button>
                      <button className="btn-ghost !px-2 !py-1 text-xs text-bad" disabled={!!job} onClick={() => decidir(n, 'DESCARTADO')}><Icon name="x" className="h-3.5 w-3.5" />Descartar</button>
                    </span>
                  )}
                </td>
              </tr>
            ))}
            {ncms.length === 0 && <tr><td className="td py-8 text-center text-muted" colSpan={7}>Nada a revisar.</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  )
}

export function ArquivoGerado({ arquivo }) {
  if (arquivo.erro) return <Aviso tipo="erro">Não foi possível gerar o arquivo: {arquivo.erro}</Aviso>
  if (arquivo.remoto) return <Aviso tipo="ok"><b>{arquivo.nome}</b> foi baixado para a sua pasta <b>Downloads</b>.</Aviso>
  return (
    <Aviso tipo="ok">
      <b>{arquivo.nome}</b> foi salvo na sua pasta <b>Downloads</b>{arquivo.aberto ? ' e aberto' : ''}. Cópia em {arquivo.caminho}.{' '}
      <button className="font-semibold underline" onClick={() => api.post('/api/abrir-pasta')}>Abrir pasta</button>
    </Aviso>
  )
}

function Cadastro({ empresaId }) {
  const [d, setD] = useState(null)
  const [so, setSo] = useState(true)
  const [busca, setBusca] = useState('')
  const [pag, setPag] = useState(1)
  const [gerando, setGerando] = useState(false)
  const [arquivo, setArquivo] = useState(null)
  useEffect(() => { setD(null); api.get(`/api/empresas/${empresaId}/cadastro`).then(setD) }, [empresaId])
  const gerarExcel = async () => {
    setGerando(true); setArquivo(null)
    try { const r = await api.post(`/api/empresas/${empresaId}/cadastro/abrir`); baixar(r); setArquivo(r) }
    catch (err) { setArquivo({ erro: err.message }) }
    finally { setGerando(false) }
  }
  if (!d) return <div className="card p-6 text-sm text-muted">Montando o cadastro dos produtos...</div>
  const q = busca.trim().toUpperCase()
  const linhas = d.linhas.filter((l) => (!so || l.divergencias.length) &&
    (!q || `${l.cod_item} ${l.descricao} ${l.ncm}`.toUpperCase().includes(q)))
  const vis = linhas.slice((pag - 1) * 50, pag * 50)
  const paginas = Math.max(1, Math.ceil(linhas.length / 50))
  const Cel = ({ atual, novo }) => (
    <span className="num">{atual && atual !== novo ? <><span className="text-bad line-through">{atual}</span> <span className="font-semibold text-ok">{novo}</span></> : novo}</span>
  )
  return (
    <div className="space-y-3">
      {arquivo && <ArquivoGerado arquivo={arquivo} />}
      <div className="grid gap-3 md:grid-cols-4">
        <Kpi rotulo="Produtos" valor={String(d.resumo.produtos)} />
        <Kpi rotulo="Com divergência" valor={String(d.resumo.com_divergencia)} tom="risco" detalhe="Cadastro atual diferente do sugerido" />
        <Kpi rotulo="Não comprovados" valor={String(d.resumo.nao_comprovados)} tom="verificar" detalhe="Motivo na linha" />
        <Kpi rotulo="Tabela cClassTrib" valor="v1.71" detalhe={d.resumo.tabela_cclasstrib} />
      </div>
      <div className="card overflow-hidden">
        <div className="flex flex-wrap items-center gap-3 border-b border-line p-4">
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" className="h-4 w-4 accent-navy" checked={so} onChange={(e) => { setSo(e.target.checked); setPag(1) }} />Só produtos com divergência</label>
          <input className="input max-w-xs" placeholder="Buscar código, descrição ou NCM" value={busca} onChange={(e) => { setBusca(e.target.value); setPag(1) }} />
          <button className="btn-primary ml-auto" disabled={gerando} onClick={gerarExcel}><Icon name="excel" />{gerando ? 'Gerando...' : 'Abrir cadastro em Excel'}</button>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full whitespace-nowrap">
            <thead className="bg-navy-50"><tr>
              <th className="th">Produto</th><th className="th">NCM</th><th className="th">CST PIS/COFINS</th><th className="th">CST ICMS</th>
              <th className="th">CSOSN</th><th className="th">CST IBS/CBS</th><th className="th">cClassTrib</th><th className="th">Redução</th>
              <th className="th">NBS</th><th className="th">Situação</th>
            </tr></thead>
            <tbody>
              {vis.map((l) => (
                <tr key={l.cod_item} className="align-top" title={l.observacao}>
                  <td className="td max-w-[260px]"><div className="truncate font-medium">{l.descricao || '—'}</div><div className="text-xs text-muted">{l.cod_item} · {l.tipo_item}</div>
                    {l.divergencias.length > 0 && <div className="mt-1 whitespace-normal text-[11px] font-semibold text-bad">{l.divergencias.join(' · ')}</div>}</td>
                  <td className="td num">{l.ncm || '—'}</td>
                  <td className="td"><Cel atual={l.atual_cst_pis_cofins} novo={l.cst_pis_cofins} /><div className="max-w-[160px] truncate text-[11px] text-muted">{l.grupo_pis_cofins}</div></td>
                  <td className="td"><Cel atual={l.atual_cst_icms && l.atual_cst_icms.length === 3 ? l.atual_cst_icms : null} novo={l.cst_icms} /></td>
                  <td className="td num">{l.csosn}</td>
                  <td className="td num">{l.cst_ibscbs}</td>
                  <td className="td"><Cel atual={l.atual_cclasstrib} novo={l.cclasstrib} /><div className="max-w-[200px] truncate text-[11px] text-muted">{l.grupo_ibscbs}</div></td>
                  <td className="td num">{l.reducao_ibscbs == null ? '—' : `${l.reducao_ibscbs}%`}</td>
                  <td className="td text-xs text-muted">{l.nbs}</td>
                  <td className="td">{l.comprovacao === 'Revisar NCM' ? <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[11px] font-semibold text-amber-800">Revisar NCM</span> : <Confianca v={l.comprovacao === 'ALTA' ? 'ALTA' : 'BAIXA'} />}{l.comprovacao !== 'ALTA' && l.observacao && <Obs texto={l.observacao} />}</td>
                </tr>
              ))}
              {vis.length === 0 && <tr><td className="td py-8 text-center text-muted" colSpan={10}>{so ? 'Nenhum produto com divergência.' : 'Nenhum produto.'}</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="flex items-center justify-between border-t border-line px-4 py-3 text-sm text-muted">
          <span className="num">{linhas.length} produtos</span>
          <div className="flex items-center gap-2">
            <button className="btn-ghost !py-1" disabled={pag <= 1} onClick={() => setPag(pag - 1)}>Anterior</button>
            <span className="num">{pag} / {paginas}</span>
            <button className="btn-ghost !py-1" disabled={pag >= paginas} onClick={() => setPag(pag + 1)}>Próxima</button>
          </div>
        </div>
      </div>
      <p className="text-xs text-muted">CST ICMS para empresas do regime normal; CSOSN para empresas do Simples Nacional. NBS só se aplica a serviços. cClassTrib conforme a tabela oficial da NF-e e os anexos da LC 214/2025 (texto com as alterações da LC 227/2026).</p>
    </div>
  )
}

// observação longa não pode esticar a linha da tabela: mostra o começo e abre o resto no clique
function Obs({ texto }) {
  const [aberto, setAberto] = React.useState(false)
  const curto = texto.length > 140 && !aberto
  return (
    <div className="mt-1 w-[240px] whitespace-normal text-[11px] text-muted">
      {curto ? texto.slice(0, 140) + '…' : texto}
      {texto.length > 140 && (
        <button className="ml-1 font-semibold text-navy underline" onClick={(e) => { e.stopPropagation(); setAberto(!aberto) }}>
          {aberto ? 'menos' : 'ver tudo'}
        </button>
      )}
    </div>
  )
}

export function baixar(arquivo) {
  if (!arquivo?.nome) return
  const a = document.createElement('a')
  a.href = `/api/relatorios/${encodeURIComponent(arquivo.nome)}`
  a.download = arquivo.nome
  document.body.appendChild(a); a.click(); a.remove()
}

function Liquido({ l, verItens }) {
  const linha = 'flex items-baseline justify-between gap-4 py-1.5 text-sm'
  return (
    <div className="card mb-6 p-5">
      <div className="mb-2 font-semibold text-navy">Do valor encontrado ao valor líquido</div>
      <div className={linha}><span>Encontrado (bruto, com Selic)</span><span className="num font-semibold">{brl(l.bruto)}</span></div>
      {l.descontos.map((d) => (
        <button key={d.tese} className={`${linha} w-full text-left hover:bg-navy-50/60`} onClick={() => d.tese === 'APURACAO_REFEITA' ? document.getElementById('apuracao')?.scrollIntoView({ behavior: 'smooth' }) : verItens(d.tese)}>
          <span>(−) {d.nome} <span className="text-xs text-muted">sem Selic: {brl(d.original)} · {d.tese === 'APURACAO_REFEITA' ? 'ver os meses' : 'ver itens'} ›</span></span>
          <span className="num text-bad">{brl(0 - d.corrigido)}</span>
        </button>
      ))}
      {l.descontos.length === 0 && <div className={`${linha} text-muted`}><span>Nenhum crédito tomado errado comprovado nas compras</span><span className="num">{brl(0)}</span></div>}
      <div className={`${linha} mt-1 border-t border-line !pt-3 text-base font-bold text-navy`}><span>Líquido a recuperar</span><span className="num">{brl(l.liquido)}</span></div>
      <div className="mt-1 space-y-1 text-xs text-muted">
        <div>Restituível (dinheiro ou compensação): {brl(l.restituivel)} · Crédito a aproveitar: {brl(l.saldo_credor)}</div>
        {l.a_pagar > 0 && <div className="text-bad">Em {l.meses_a_pagar.map(competencia).join(', ')}, o crédito errado passa do que há a recuperar: {brl(l.a_pagar)} a pagar, já abatido do líquido. A multa não está calculada.</div>}
        {l.a_conferir > 0 && <div className="text-warn">Há mais {brl(l.a_conferir)} de crédito das compras a conferir. Se confirmado, reduz o líquido.</div>}
      </div>
    </div>
  )
}

const SIT = { PEDIR: ['A pedir', 'text-ok'], SEM_VALOR: ['Sem valor a pedir', 'text-muted'], CONFERIR: ['Conferir antes', 'text-warn'] }

// Cada mês refeito com todos os arquivos do cliente: pago x devido, o porquê e a EFD retificada
function Apuracao({ r, id, empresaId, onResponder }) {
  const [aberto, setAberto] = useState(null)
  const [job, setJob] = useState(null)
  const [erro, setErro] = useState(null)
  const [pronto, setPronto] = useState(null)
  const soma = (o) => o.PIS + o.COFINS
  const gerar = async () => {
    setErro(null); setPronto(null); setJob({ etapa: 'Começando', progresso: 0 })
    try {
      const { job: j } = await api.post(`/api/analises/${id}/efd-retificadas`)
      const z = await aguardar(j, setJob)
      baixar(z); setPronto(z)
    } catch (e) { setErro(e.message) } finally { setJob(null) }
  }
  const responder = async (valor) => {
    setErro(null)
    try {
      await api.post(`/api/empresas/${empresaId}/apuracao/resposta`, { pergunta: 'aluguel', valor })
      onResponder()
    } catch (e) { setErro(e.message) }
  }
  const outros = r.meses.filter((m) => m.situacao !== 'PEDIR')
  return (
    <div className="card mb-6 p-5" id="apuracao">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-3xl">
          <div className="font-semibold text-navy">PIS/COFINS refeito mês a mês: {brl(r.pedir)} a pedir em {r.qtd_pedir} {r.qtd_pedir === 1 ? 'mês' : 'meses'}{r.pedir_corrigido > r.pedir ? ` (${brl(r.pedir_corrigido)} com Selic)` : ''}</div>
          <p className="mt-1 text-xs text-muted">O programa refez a conta de cada mês com todas as notas, os cupons e a contabilidade (ECD) e comparou com o que foi pago. Na dúvida, usa o entendimento da Receita. Clique no mês para ver o que estava diferente.</p>
        </div>
        <button className="btn-primary" disabled={!!job} onClick={gerar}><Icon name="excel" />{job ? 'Gerando...' : 'Baixar EFD retificadas'}</button>
      </div>
      {job && <div className="mb-3"><Progresso job={job} /></div>}
      {erro && <div className="mb-3"><Aviso tipo="erro">{erro}</Aviso></div>}
      {pronto && <div className="mb-3"><Aviso tipo="ok"><b>{pronto.nome}</b> foi para a sua pasta <b>Downloads</b>: {pronto.arquivos} arquivos, {pronto.pedir} para validar no PVA. Comece pelo LEIA-ME.</Aviso></div>}
      {r.aluguel && (
        <div className="mb-3 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm">
          <b>Quem recebe o aluguel da loja?</b> A contabilidade não diz em {r.aluguel.meses.map(competencia).join(', ')}. Se for uma empresa, há mais {brl(r.aluguel.valor)} de crédito, com o contrato como prova. {r.aluguel.resposta ? '' : 'Sem resposta, o crédito fica fora.'}
          <div className="mt-2 flex flex-wrap gap-2">
            <button className={r.aluguel.resposta === 'PESSOA' ? 'btn-primary' : 'btn-ghost'} disabled={!!job} onClick={() => responder('PESSOA')}>Pessoa física</button>
            <button className={r.aluguel.resposta === 'EMPRESA' ? 'btn-primary' : 'btn-ghost'} disabled={!!job} onClick={() => responder('EMPRESA')}>Empresa (CNPJ)</button>
          </div>
        </div>
      )}
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-navy-50"><tr>
            <th className="th">Mês</th><th className="th">Situação</th><th className="th text-right">Pago</th><th className="th text-right">Débito certo</th>
            <th className="th text-right">Crédito certo</th><th className="th text-right">Devido</th><th className="th text-right">Diferença</th>
          </tr></thead>
          <tbody>
            {r.meses.map((m) => (
              <Fragment key={m.periodo}>
                <tr className="cursor-pointer hover:bg-navy-50/60" onClick={() => setAberto(aberto === m.periodo ? null : m.periodo)}>
                  <td className="td num font-semibold">{aberto === m.periodo ? '▾' : '▸'} {competencia(m.periodo)}</td>
                  <td className={`td text-xs font-semibold ${SIT[m.situacao][1]}`}>{SIT[m.situacao][0]}</td>
                  <td className="td num text-right">{brl(soma(m.pago))}</td>
                  <td className="td num text-right">{brl(soma(m.debito))}</td>
                  <td className="td num text-right">{brl(soma(m.credito))}</td>
                  <td className="td num text-right">{brl(soma(m.devido))}</td>
                  <td className={`td num text-right font-semibold ${m.situacao === 'PEDIR' ? 'text-navy' : m.total < 0 ? 'text-bad' : 'text-muted'}`}>{brl(m.total)}</td>
                </tr>
                {aberto === m.periodo && (
                  <tr><td className="td bg-navy-50/40 text-xs" colSpan={7}>
                    {m.conferir.map((t) => <div key={t} className="mb-1 font-semibold text-warn">Conferir: {t}.</div>)}
                    <div className="mb-1 font-semibold text-navy">O que estava diferente do certo na declaração (efeito no imposto)</div>
                    {m.motivos.map((x) => <div key={x.motivo} className="flex max-w-xl justify-between gap-4 py-0.5"><span>{x.motivo}</span><span className={`num ${x.valor < 0 ? 'text-ok' : 'text-bad'}`}>{x.valor > 0 ? '+' : ''}{brl(x.valor)}</span></div>)}
                    {m.receita_ecd != null && <div className="mt-1 text-muted">Vendas usadas: {brl(m.vendas)}. Receita na contabilidade: {brl(m.receita_ecd)}.</div>}
                    {m.avisos.map((t) => <div key={t} className="mt-1 text-muted">{t}</div>)}
                  </td></tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
      <div className="mt-3 space-y-1 text-xs text-muted">
        {outros.length > 0 && <div>Só os meses "A pedir" entram no total.{r.conferir > 0 && <> Em "Conferir antes" há {brl(r.conferir)} que podem mudar.</>}{r.pago_a_menos > 0 && <> Nos meses "Sem valor a pedir", o devido passa do pago em {brl(r.pago_a_menos)}: ao retificar um deles, essa diferença aparece a pagar.</>}</div>}
        {r.energia > 0 && <div>Conta de luz sem crédito tomado: até {brl(r.energia)} a mais, fora do total. É estimativa pela contabilidade; precisa das faturas da distribuidora em nome da empresa.</div>}
        {r.nao_refeitos.length > 0 && <div>Meses que o programa não refaz: {r.nao_refeitos.map((x) => `${competencia(x.periodo)} (${x.motivo})`).join('; ')}. Neles vale a conta item a item.</div>}
        <div>Valores sem Selic. A EFD retificada precisa ser validada no PVA antes de transmitir.</div>
      </div>
    </div>
  )
}

// Meses com a EFD-Contribuições vazia e com a ECD: apuração refeita do jeito certo x o que foi pago
function Recomposicao({ r }) {
  const meses = {}
  for (const l of r.linhas) {
    const m = (meses[l.periodo] ||= { periodo: l.periodo, receita: l.receita_ecd, usadas: l.vendas_usadas, ecf: l.vendas_ecf, ecd_deb: 0, ecd_cred: 0, deb: 0, cred: 0, pago: 0, devido: 0, rec: 0, pagar: 0, fonte: l.fonte_compras })
    m.ecd_deb += l.ecd_debito || 0; m.ecd_cred += l.ecd_credito || 0; m.deb += l.debito_correto; m.cred += l.credito_correto
    m.pago += l.pago; m.devido += l.devido; m.rec += l.recuperar; m.pagar += l.a_pagar
  }
  const linhas = Object.values(meses).sort((a, b) => a.periodo.localeCompare(b.periodo))
  const bate = (m) => m.receita ? Math.abs(m.usadas - m.receita) / m.receita : null
  return (
    <div className="card mb-6 border-sky-300 p-5">
      <div className="mb-1 font-semibold text-sky-800">↻ Apuração recomposta dos meses com a EFD-Contribuições vazia</div>
      <div className="mb-3 text-xs text-muted">O PIS/COFINS de cada mês foi refeito do jeito certo: vendas das NFC-e/NF-e e dos cupons (ECF) sem monofásico, alíquota zero e ICMS na base; crédito das compras de revenda do SPED Fiscal sem esses produtos e sem o ICMS. Comparado com o DARF pago e com a ECD (contabilidade), que prova o que foi apurado. Fica fora do total comprovado acima até a EFD e a DCTF do mês serem retificadas.</div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-navy-50"><tr>
            <th className="th">Mês</th><th className="th">Receita ECD x vendas usadas</th>
            <th className="th text-right">Débito ECD → certo</th><th className="th text-right">Crédito ECD → certo</th>
            <th className="th text-right">Pago (DARF)</th><th className="th text-right">Devido certo</th><th className="th text-right">A recuperar</th>
          </tr></thead>
          <tbody>
            {linhas.map((m) => {
              const d = bate(m)
              return (
                <tr key={m.periodo}>
                  <td className="td num font-semibold">{competencia(m.periodo)}</td>
                  <td className="td text-xs">{m.receita != null ? <>{brl(m.receita)} x {brl(m.usadas)} <span className={d < 0.01 ? 'font-semibold text-ok' : 'font-semibold text-warn'}>{d < 0.01 ? '✓ bate' : `${(d * 100).toFixed(1)}% de diferença`}</span></> : '—'}{m.ecf > 0 && <div className="text-muted">inclui {brl(m.ecf)} de cupom ECF</div>}</td>
                  <td className="td num text-right text-xs">{brl(m.ecd_deb)} → <b>{brl(m.deb)}</b></td>
                  <td className="td num text-right text-xs">{brl(m.ecd_cred)} → <b>{brl(m.cred)}</b></td>
                  <td className="td num text-right">{brl(m.pago)}</td>
                  <td className="td num text-right">{brl(m.devido)}</td>
                  <td className={`td num text-right font-semibold ${m.pagar > 0 ? 'text-bad' : 'text-navy'}`}>{m.pagar > 0 ? `a pagar ${brl(m.pagar)}` : brl(m.rec)}</td>
                </tr>
              )
            })}
            <tr className="border-t-2 border-line font-bold">
              <td className="td" colSpan={6}>Total a recuperar (sem Selic: {brl(r.recuperar)})</td>
              <td className="td num text-right text-navy">{brl(r.corrigido)}</td>
            </tr>
          </tbody>
        </table>
      </div>
      {r.a_pagar > 0 && <div className="mt-2 text-xs text-bad">Em algum mês o devido passa do pago: {brl(r.a_pagar)} a pagar (sem multa).</div>}
      <div className="mt-2 text-xs text-muted">Para pedir: retificar a EFD-Contribuições do mês com esses valores (ou entregar, se faltar) e a DCTF/DCTFWeb; guardar a ECD e esta memória como prova.</div>
    </div>
  )
}

// Meses com a EFD-Contribuições sem as vendas: valor estimado pelas NFC-e/NF-e e pelo SPED Fiscal, fora dos totais
function Estimativa({ e }) {
  const meses = {}
  for (const c of e.por_competencia) {
    const m = (meses[c.periodo] ||= { periodo: c.periodo, bruto: 0, desconto: 0, liquido: 0, recolhido: 0 })
    m.bruto += c.bruto; m.desconto += c.desconto; m.liquido += c.liquido; m.recolhido += c.recolhido || 0
  }
  const linhas = Object.values(meses).sort((a, b) => a.periodo.localeCompare(b.periodo))
  return (
    <div className="card mb-6 border-amber-300 p-5">
      <div className="mb-1 font-semibold text-amber-800">! Estimativa dos meses em que a EFD-Contribuições não traz as vendas</div>
      <div className="mb-3 text-xs text-muted">Calculado pelas NFC-e/NF-e importadas da SEFAZ e, quando a EFD também não traz as compras, pelo crédito do SPED Fiscal. Fica <b>fora</b> dos totais acima. A fonte certa é o relatório da apuração de quem fez a escrita; para pedir na Receita, a EFD do mês precisa ser retificada.</div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-navy-50"><tr>
            <th className="th">Mês</th><th className="th">Fonte</th><th className="th text-right">DARF pago</th>
            <th className="th text-right">Encontrado</th><th className="th text-right">(−) Crédito errado</th><th className="th text-right">Líquido</th>
          </tr></thead>
          <tbody>
            {linhas.map((m) => (
              <tr key={m.periodo}>
                <td className="td num font-semibold">{competencia(m.periodo)}</td>
                <td className="td text-xs text-muted">{e.fontes?.[m.periodo] || ''}</td>
                <td className="td num text-right">{e.darf?.[m.periodo] ? brl(e.darf[m.periodo]) : <span className="text-xs text-warn">sem DARF</span>}</td>
                <td className="td num text-right">{brl(m.bruto)}</td>
                <td className="td num text-right text-bad">{m.desconto ? brl(0 - m.desconto) : '—'}</td>
                <td className={`td num text-right font-semibold ${m.liquido < 0 ? 'text-bad' : 'text-navy'}`}>{brl(m.liquido)}</td>
              </tr>
            ))}
            <tr className="border-t-2 border-line font-bold">
              <td className="td" colSpan={3}>Total estimado</td>
              <td className="td num text-right">{brl(e.bruto)}</td><td className="td num text-right text-bad">{brl(0 - e.desconto)}</td>
              <td className={`td num text-right ${e.liquido < 0 ? 'text-bad' : 'text-navy'}`}>{brl(e.liquido)}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div className="mt-2 space-y-1 text-xs text-muted">
        {e.descontos.map((d) => <div key={d.tese}>(−) {d.nome}: {brl(d.original)}</div>)}
        {e.a_pagar > 0 && <div className="text-bad">Em {e.meses_a_pagar.map(competencia).join(', ')}, o crédito errado passa do que há a recuperar: {brl(e.a_pagar)} a pagar (estimado, sem multa).</div>}
        {e.sem_darf?.length > 0 && <div className="text-warn">Sem DARF na lista do e-CAC: {e.sem_darf.map(competencia).join(', ')}. Sem ele, o limite do valor pago não foi aplicado.</div>}
      </div>
    </div>
  )
}

export default function Analise({ id, ir }) {
  const [d, setD] = useState(null)
  const [aba, setAba] = useState('teses')
  const [filtro, setFiltro] = useState({})
  const [job, setJob] = useState(null)
  const [gerando, setGerando] = useState(null)
  const [arquivo, setArquivo] = useState(null)

  const abrir = async (tipo) => {
    setGerando(tipo); setArquivo(null)
    try {
      const r = await api.post(`/api/analises/${id}/abrir`, { tipo })
      baixar(r)
      setArquivo(r)
    } catch (err) {
      setArquivo({ erro: err.message })
    } finally { setGerando(null) }
  }

  const carregar = () => api.get(`/api/analises/${id}`).then(setD)
  useEffect(() => { carregar() }, [id])
  if (!d) return null
  const a = d.analise
  const r = a.resumo
  const e = d.empresa
  const teses = a.teses_info
  // o quadro "Dados usados nesta análise" já diz o que falta; a frase fica para o Excel e o PDF
  const avisos = (a.avisos || []).filter((t) => !(r.conferencia && t.startsWith('DADOS INCOMPLETOS')))

  const reanalisar = async () => {
    const { job: j } = await api.post(`/api/empresas/${e.id}/analisar`, a.filtro_ini ? { ini: a.filtro_ini, fim: a.filtro_fim } : {})
    const nova = await aguardar(j, setJob)
    setJob(null)
    ir('analise', nova)
  }

  const verItens = (tese) => { setFiltro({ tese }); setAba('itens') }

  return (
    <>
      <button className="mb-3 flex items-center gap-1 text-sm text-muted hover:text-navy" onClick={() => ir('empresa', e.id)}><Icon name="voltar" />{e.nome}</button>
      <Titulo sub={`${cnpj(e.cnpj)} · ${competencia(a.periodo_ini)} a ${competencia(a.periodo_fim)} · análise de ${dataHora(a.criado_em)} · regras ${a.versao_regras}`}
        acoes={<>
          <button className="btn-ghost" disabled={!!job} onClick={reanalisar}><Icon name="atualizar" />Analisar de novo</button>
          <button className="btn-ghost" disabled={!!gerando} onClick={() => abrir('pdf')}><Icon name="pdf" />{gerando === 'pdf' ? 'Gerando...' : 'PDF para o cliente'}</button>
          <button className="btn-primary" disabled={!!gerando} onClick={() => abrir('excel')}><Icon name="excel" />{gerando === 'excel' ? 'Gerando...' : 'Excel completo'}</button>
        </>}>
        Análise #{a.id}
      </Titulo>

      {job && <div className="mb-4"><Progresso job={job} /></div>}
      {arquivo && <div className="mb-4"><ArquivoGerado arquivo={arquivo} /></div>}
      {r.conferencia && <div className="card mb-5 p-5"><div className="mb-3 font-semibold text-navy">Dados usados nesta análise</div><Conferencia c={r.conferencia} /></div>}
      {avisos.length > 0 && <div className="mb-5 space-y-2">{avisos.map((t, i) => <Aviso key={i}>{t}</Aviso>)}</div>}

      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-5">
        <Kpi rotulo="Líquido a recuperar" valor={r.liquido ? brl(r.liquido.liquido) : '—'} detalhe={r.liquido?.refeitos ? 'Pago menos o devido, mês a mês' : r.liquido ? 'Já sem o crédito tomado errado nas compras' : 'Clique em "Analisar de novo"'} destaque />
        <Kpi rotulo="Encontrado (bruto)" valor={brl((r.total_corrigido || 0) + (r.total_saldo_credor || 0))} detalhe="Com Selic, antes do desconto" />
        <Kpi rotulo="Não comprovado" valor={brl(r.a_verificar)} tom="verificar" detalhe="Fora dos totais; motivo em cada item" />
        <Kpi rotulo="Riscos" valor={brl(r.riscos)} tom="risco" detalhe={r.liquido?.desconto ? `${brl(r.liquido.outros_riscos)} fora do desconto` : 'Podem ser cobrados da empresa'} />
        <Kpi rotulo="Perdido pelo prazo" valor={brl(r.prescrito)} detalhe={`Corte: ${a.data_corte_prescricao}`} />
      </div>

      {r.liquido
        ? <Liquido l={r.liquido} verItens={verItens} />
        : <div className="mb-6"><Aviso>Esta análise foi feita numa versão anterior, sem o desconto do crédito tomado errado nas compras. <b>Não passe este total ao cliente:</b> clique em "Analisar de novo".</Aviso></div>}
      {r.apuracao && <Apuracao r={r.apuracao} id={id} empresaId={e.id} onResponder={reanalisar} />}
      {r.recomposicao && <Recomposicao r={r.recomposicao} />}
      {r.estimativa && <Estimativa e={r.estimativa} />}

      <div className="mb-6 grid gap-4 lg:grid-cols-3">
        <div className="card p-5 lg:col-span-2">
          <div className="mb-2 font-semibold text-navy">Valores por competência (bruto)</div>
          <div className="h-64">
            <ResponsiveContainer>
              <BarChart data={(r.serie || []).map((s) => ({ ...s, nome: competencia(s.periodo) }))} margin={{ left: 10 }}>
                <CartesianGrid vertical={false} stroke="#E1E5EB" />
                <XAxis dataKey="nome" tick={{ fontSize: 11, fill: '#5D6878' }} axisLine={false} tickLine={false} />
                <YAxis tick={{ fontSize: 11, fill: '#5D6878' }} axisLine={false} tickLine={false}
                  tickFormatter={(v) => v.toLocaleString('pt-BR', { notation: 'compact' })} />
                <Tooltip formatter={(v) => brl(v)} cursor={{ fill: '#F3F6FA' }} />
                <Legend iconType="square" wrapperStyle={{ fontSize: 12 }} />
                {['PIS', 'COFINS', 'ICMS'].map((t) => <Bar key={t} dataKey={t} stackId="a" fill={CORES[t]} maxBarSize={28} />)}
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
        <div className="card p-5">
          <div className="mb-3 font-semibold text-navy">Por tributo (líquido)</div>
          {['PIS', 'COFINS', 'ICMS'].map((t) => (
            <div key={t} className="flex items-center justify-between border-b border-line py-2.5 text-sm last:border-0">
              <span className="flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: CORES[t] }} />{t}</span>
              <span className="num font-semibold">{r.liquido ? brl(r.liquido.por_tributo[t].liquido) : '—'}</span>
            </div>
          ))}
          <div className="mt-3 text-xs text-muted">Selic até {a.selic_ate ? competencia(a.selic_ate) : 'não carregada'}. Só entram valores comprovados automaticamente pela lei e pelos arquivos do cliente. O crédito tomado errado nas compras já foi descontado; os outros riscos ficam fora.</div>
        </div>
      </div>

      <div className="mb-4 flex flex-wrap gap-1 border-b border-line">
        {[['teses', 'Por tese'], ['saidas', 'Saídas auditadas'], ['entradas', 'Entradas auditadas'], ['cadastro', 'Cadastro tributário'], ['itens', 'Todos os itens'], ['ncm', `Revisão de NCM (${d.ncms.length})`], ['roteiro', 'Como recuperar'], ['provas', 'Provas PER/DCOMP']].map(([k, n]) => (
          <button key={k} onClick={() => { setAba(k); if (k === 'itens') setFiltro({}) }}
            className={`-mb-px whitespace-nowrap border-b-2 px-3 py-2 text-sm font-semibold ${aba === k ? 'border-gold text-navy' : 'border-transparent text-muted hover:text-navy'}`}>{n}</button>
        ))}
      </div>

      {aba === 'teses' && (
        <div className="card overflow-hidden">
          <table className="w-full">
            <thead className="bg-navy-50"><tr>
              <th className="th">Tese</th><th className="th">Via</th><th className="th">Itens</th>
              <th className="th text-right">Restituível corrigido</th><th className="th text-right">Crédito a aproveitar</th>
              <th className="th text-right">Não comprovado</th><th className="th text-right">Risco</th><th className="th" />
            </tr></thead>
            <tbody>
              {r.teses.map((t) => (
                <tr key={t.tese} className="cursor-pointer hover:bg-navy-50/60" onClick={() => verItens(t.tese)}>
                  <td className="td font-medium">{t.nome}</td>
                  <td className="td text-muted">{VIA[t.via]}</td>
                  <td className="td num">{t.qtd}</td>
                  <td className="td num text-right font-semibold">{t.corrigido ? brl(t.corrigido) : '—'}</td>
                  <td className="td num text-right">{t.saldo_credor ? brl(t.saldo_credor) : '—'}</td>
                  <td className="td num text-right text-warn">{t.baixa ? brl(t.baixa) : '—'}</td>
                  <td className="td num text-right text-bad">{t.risco ? brl(t.risco) : '—'}</td>
                  <td className="td text-right text-muted">›</td>
                </tr>
              ))}
              {r.teses.length === 0 && <tr><td className="td py-8 text-center text-muted" colSpan={8}>Nenhuma oportunidade ou risco encontrado nos arquivos importados.</td></tr>}
            </tbody>
          </table>
        </div>
      )}
      {aba === 'saidas' && <Operacao id={id} op="SAIDA" dados={r.operacoes?.SAIDA} teses={teses} />}
      {aba === 'entradas' && <Operacao id={id} op="ENTRADA" dados={r.operacoes?.ENTRADA} teses={teses} />}
      {aba === 'cadastro' && <Cadastro empresaId={e.id} />}
      {aba === 'ncm' && <RevisaoNcm id={id} ncms={d.ncms} teses={teses} onMudou={carregar} />}
      {aba === 'itens' && <Itens id={id} filtroInicial={filtro} teses={teses} />}
      {aba === 'provas' && <ProvasPerdcomp id={id} baixar={baixar} />}
      {aba === 'roteiro' && (
        <div className="space-y-4">
          {r.teses.map((t) => {
            const info = teses[t.tese] || {}
            return (
              <div key={t.tese} className="card p-5">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <div className="font-semibold text-navy">{info.nome}</div>
                  <span className="chip bg-navy-50 text-navy">{VIA[info.via]}</span>
                </div>
                <p className="mt-2 text-sm text-muted">{info.fundamento}</p>
                <ol className="mt-3 list-decimal space-y-1.5 pl-5 text-sm">
                  {(info.roteiro || []).map((p, i) => <li key={i}>{p}</li>)}
                </ol>
              </div>
            )
          })}
        </div>
      )}
    </>
  )
}
