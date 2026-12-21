import React, { useRef, useState } from 'react'
import { aguardar, api } from '../api'
import { Aviso, Icon, Kpi, Progresso, TabelaRolavel, Titulo } from '../ui'
import { baixar } from './Analise'

// Quadro da validação no padrão do PVA: usado aqui e no resultado do "Corrigir SPED pelo SEFAZ"
export function QuadroValidacao({ v, titulo = 'Validação no padrão do PVA' }) {
  const [ver, setVer] = useState(false)
  if (!v) return null
  const limpo = v.depois.erros === 0
  return (
    <div className="rounded-xl border border-line bg-white p-4">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <div className="font-semibold text-navy">{titulo}</div>
        <span className={`chip ${limpo ? 'bg-green-50 text-ok' : 'bg-amber-50 text-warn'}`}>
          {limpo ? 'sem erro nas regras do Guia Prático' : `${v.depois.erros} erro(s) para corrigir no sistema`}
        </span>
        {v.erros_novos > 0 && <span className="chip bg-red-50 text-bad">{v.erros_novos} erro(s) novo(s): não transmita e avise o suporte</span>}
      </div>
      <div className="text-sm">
        Arquivo recebido: <b>{v.antes.erros}</b> erro(s) e {v.antes.advertencias} advertência(s) · corrigido pelo programa:
        <b> {v.alteracoes}</b> alteração(ões) · depois: <b>{v.depois.erros}</b> erro(s) e {v.depois.advertencias} advertência(s).
      </div>
      {v.mudancas_por_tipo.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5 text-xs">
          {v.mudancas_por_tipo.map(([c, q]) => <span key={c} className="chip bg-navy-50 text-navy">{c} ({q})</span>)}
        </div>
      )}
      {(v.total_pendentes > 0 || v.erros_depois.length > 0) && (
        <button className="mt-2 text-xs font-semibold text-navy underline" onClick={() => setVer(!ver)}>
          {ver ? 'Esconder' : 'Ver'} o que fica para corrigir no sistema ({v.total_pendentes})
        </button>
      )}
      {ver && (
        <TabelaRolavel>
          <table className="mt-2 w-full min-w-[760px] text-xs">
            <thead><tr className="bg-navy-50 text-left text-muted"><th className="px-3 py-1.5">Código</th><th>Nota</th><th>Campo</th><th>Valor</th><th>Por que o programa não corrigiu</th></tr></thead>
            <tbody>{v.pendentes.map((p, i) => (
              <tr key={i} className="border-t border-line align-top">
                <td className="px-3 py-1 font-semibold">{p.codigo}</td><td className="num">{p.nota || ''}</td><td>{p.campo}</td>
                <td className="num max-w-[220px] truncate" title={p.valor}>{p.valor}</td><td>{p.motivo}</td>
              </tr>
            ))}</tbody>
          </table>
        </TabelaRolavel>
      )}
      <div className="mt-2 text-xs text-muted">O PVA da Receita continua sendo o programa oficial: abra o arquivo nele, valide, assine e transmita.</div>
    </div>
  )
}

const ACOES = {
  chave: 'Informar a chave certa',
  cancelada: 'Foi cancelada na SEFAZ: informar a chave',
  inutilizada: 'Número inutilizado na SEFAZ',
}

// Notas que o programa não corrigiu sozinho (chave inválida): a correção é escolhida aqui, nota a nota
function CorrecoesManuais({ pendentes, escolhas, setEscolhas, aplicar, rodando }) {
  const notas = pendentes.filter((p) => p.ref && p.acoes)
  if (!notas.length && !Object.keys(escolhas).length) return null
  const muda = (ref, e) => setEscolhas((x) => {
    const y = { ...x }
    if (!e || !e.acao) delete y[ref]; else y[ref] = e
    return y
  })
  const qtd = Object.keys(escolhas).length
  return (
    <div className="rounded-xl border border-line bg-white p-4">
      <div className="mb-1 font-semibold text-navy">Notas com chave de acesso inválida: escolha a correção</div>
      <div className="mb-3 text-xs text-muted">
        Consulte cada nota na SEFAZ antes de escolher. Nota cancelada continua com a chave (a da nota cancelada).
        Número inutilizado não leva chave e, desde 01/2023, não vai para o SPED: o programa tira a nota do arquivo.
        Só marque "inutilizado" se a inutilização constar na SEFAZ: nota autorizada não pode ser inutilizada.
      </div>
      {notas.length > 0 && (
        <TabelaRolavel>
          <table className="w-full min-w-[760px] text-xs">
            <thead><tr className="bg-navy-50 text-left text-muted"><th className="px-3 py-1.5">Nota</th><th>Chave no arquivo</th><th>Correção</th><th>Chave certa (44 posições)</th></tr></thead>
            <tbody>{notas.map((p) => {
              const e = escolhas[p.ref] || {}
              const [oper, emit, , mod, ser] = p.ref.split('|')
              return (
                <tr key={p.ref} className="border-t border-line align-top">
                  <td className="px-3 py-1">
                    <div className="num font-semibold">{p.nota}</div>
                    <div className="text-muted">mod. {mod} · série {ser || '0'} · {emit === '0' ? 'emissão própria' : 'terceiros'} · {oper === '0' ? 'entrada' : 'saída'}</div>
                  </td>
                  <td className="num max-w-[200px] truncate py-1" title={p.valor}>{p.valor || '(vazia)'}</td>
                  <td className="py-1">
                    <select className="input text-xs" value={e.acao || ''} onChange={(ev) => muda(p.ref, ev.target.value ? { ...e, acao: ev.target.value } : null)}>
                      <option value="">Deixar para corrigir no sistema</option>
                      {p.acoes.map((a) => <option key={a} value={a}>{ACOES[a]}</option>)}
                    </select>
                  </td>
                  <td className="py-1 pr-3">
                    {(e.acao === 'chave' || e.acao === 'cancelada') && (
                      <input className="input num w-full text-xs" placeholder="chave da consulta da SEFAZ" value={e.chave || ''}
                        onChange={(ev) => muda(p.ref, { ...e, chave: ev.target.value })} />
                    )}
                  </td>
                </tr>
              )
            })}</tbody>
          </table>
        </TabelaRolavel>
      )}
      <div className="mt-3 flex items-center gap-3">
        <span className="text-xs text-muted">{qtd} correção(ões) escolhida(s){notas.length === 0 && qtd ? ', já aplicadas no arquivo' : ''}</span>
        <button className="btn-gold ml-auto" disabled={!qtd || rodando} onClick={aplicar}><Icon name="play" />Aplicar e validar de novo</button>
      </div>
    </div>
  )
}

// Validar SPED: pré-validação da EFD ICMS/IPI pelas regras do Guia Prático e correção automática
export default function ValidarSped() {
  const input = useRef(null)
  const [arquivo, setArquivo] = useState(null)
  const [job, setJob] = useState(null)
  const [res, setRes] = useState(null)
  const [erro, setErro] = useState(null)
  const [escolhas, setEscolhas] = useState({})

  const aplicar = async () => {
    setErro(null)
    try {
      const { job: j } = await api.post(`/api/validar-sped/${res.lote}/escolhas`, { escolhas, corrigir: true })
      const r = await aguardar(j, setJob)
      setRes(r)
      if (r.sped) baixar(r.sped)
      setTimeout(() => baixar(r.excel), 800)
    } catch (e) { setErro(e.message) } finally { setJob(null) }
  }

  const validar = async () => {
    setErro(null); setRes(null); setEscolhas({})
    const fd = new FormData()
    fd.append('arquivo', arquivo)
    try {
      const { job: j } = await api.upload('/api/validar-sped?corrigir=true', fd)
      const r = await aguardar(j, setJob)
      setRes(r)
      if (r.sped) baixar(r.sped)
      setTimeout(() => baixar(r.excel), 800)
    } catch (e) { setErro(e.message) } finally { setJob(null) }
  }

  return (
    <>
      <Titulo sub="Confere a EFD ICMS/IPI pelas regras do Guia Prático (as mesmas que fazem o PVA recusar o arquivo) e corrige sozinho o que tem correção certa pela regra ou pelos XMLs importados">
        Validar SPED
      </Titulo>
      <div className="card mb-6 p-5">
        <div className="mb-3 text-sm text-muted">Escolha a EFD ICMS/IPI (.txt). O arquivo escolhido não muda: sai uma cópia corrigida e o relatório em Excel.</div>
        <div className="flex flex-wrap items-center gap-3">
          <button className="btn-ghost" onClick={() => input.current.click()}><Icon name="arquivo" />Escolher arquivo</button>
          <input ref={input} type="file" accept=".txt" className="hidden" onChange={(e) => setArquivo(e.target.files[0] || null)} />
          {arquivo && <span className="text-sm">{arquivo.name}</span>}
          <button className="btn-gold ml-auto" disabled={!arquivo || !!job} onClick={validar}><Icon name="play" />Validar e corrigir</button>
        </div>
        {job && <div className="mt-4"><Progresso job={job} /></div>}
        {erro && <div className="mt-3"><Aviso tipo="erro">{erro}</Aviso></div>}
      </div>
      {res && (
        <div className="space-y-4">
          <div className="grid gap-3 md:grid-cols-4">
            <Kpi rotulo="Empresa" valor={res.periodo} detalhe={`${res.empresa} · ${res.cnpj}`} />
            <Kpi rotulo="Erros no arquivo recebido" valor={String(res.antes.erros)} detalhe={`${res.antes.advertencias} advertência(s)`} tom={res.antes.erros ? 'risco' : undefined} />
            <Kpi rotulo="Corrigido pelo programa" valor={String(res.alteracoes)} detalhe="alterações no arquivo" destaque />
            <Kpi rotulo="Erros depois da correção" valor={String(res.depois.erros)} detalhe={`${res.total_pendentes} para corrigir no sistema`} tom={res.depois.erros ? 'risco' : undefined} />
          </div>
          {res.assinado && <Aviso>O arquivo tem assinatura digital (já foi transmitido): a cópia corrigida sai sem a assinatura. Para entregar, transmita como retificadora pelo PVA.</Aviso>}
          <Aviso tipo="ok">A cópia corrigida <b>{res.sped?.nome}</b> e o relatório <b>{res.excel?.nome}</b> foram para a pasta <b>Downloads</b>.</Aviso>
          <QuadroValidacao v={res} />
          <CorrecoesManuais pendentes={res.pendentes} escolhas={escolhas} setEscolhas={setEscolhas} aplicar={aplicar} rodando={!!job} />
          <div className="card overflow-hidden">
            <div className="px-5 py-3 font-semibold text-navy">Erros do arquivo recebido, por tipo</div>
            <TabelaRolavel>
              <table className="w-full min-w-[700px] text-xs">
                <thead><tr className="bg-navy-50 text-left text-muted"><th className="px-5 py-1.5">Gravidade</th><th>Código</th><th>O que está errado</th><th className="pr-5 text-right">Ocorrências</th></tr></thead>
                <tbody>{res.antes.grupos.map((g) => (
                  <tr key={g.gravidade + g.codigo} className="border-t border-line">
                    <td className="px-5 py-1"><span className={`chip ${g.gravidade === 'ERRO' ? 'bg-red-50 text-bad' : 'bg-amber-50 text-warn'}`}>{g.gravidade === 'ERRO' ? 'Erro' : 'Advertência'}</span></td>
                    <td className="font-semibold">{g.codigo}</td><td>{g.mensagem}</td><td className="num pr-5 text-right">{g.qtd}</td>
                  </tr>
                ))}</tbody>
              </table>
            </TabelaRolavel>
          </div>
        </div>
      )}
    </>
  )
}
