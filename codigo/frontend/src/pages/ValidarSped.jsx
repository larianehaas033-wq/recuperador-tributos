import React, { Fragment, useRef, useState } from 'react'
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

const ROTULO = {
  cod_rec: () => 'Informar o código completo (receita + classe de vencimento)',
  chave: () => 'Informar a chave certa',
  cancelada: () => 'Foi cancelada na SEFAZ: informar a chave',
  inutilizada: () => 'Número inutilizado na SEFAZ (tirar do arquivo)',
  cst_sem_reducao: (p) => {
    const c = (p.valor || '').padStart(3, '0')
    return `Trocar o CST ${c} para ${c[0]}${c.slice(1) === '70' ? '10' : '00'} (sem redução da base)`
  },
  base_reduzida: () => 'Informar a base reduzida (crédito)',
  manter_cfop: () => 'Manter o CFOP da nota (desfazer a troca no SPED)',
  resolvido: (p) => p.fora_do_sped === 'CC-e' ? 'CC-e já emitida: tirar da lista'
    : p.fora_do_sped === 'nota complementar' ? 'Complementar emitida ou alíquota ok: tirar da lista'
      : 'Nota conferida: tirar da lista',
}

const GRUPO = (p) => p.codigo === 'E116_COD_REC' ? 'Código de receita do ICMS (E116)'
  : p.codigo === 'C100_CHAVE_DV' ? 'Chave de acesso inválida'
  : p.codigo === 'C190_RED_BC' ? 'CST 20/70 sem redução da base'
    : p.codigo === 'CST_CCE' ? 'CST trocado em nota própria'
      : p.codigo === 'ALIQ_ICMS_ZERO' ? 'CST tributado com alíquota zero'
      : p.codigo === 'RECLASS_ICMS' ? 'Reclassificação com ICMS destacado'
      : p.codigo === 'RECLASS_SEM_PAR' ? 'Reclassificação sem a outra nota'
      : p.codigo === 'RECLASS_PAR_ICMS' ? 'Reclassificação com ICMS diferente nas duas notas'
      : p.codigo === 'CFOP_UF_ALIQUOTA' ? 'Alíquota fora da operação'
        : String(p.codigo || '').startsWith('CFOP_UF') ? 'CFOP trocado de UF'
          : `Outro ajuste (${p.codigo})`

const n2 = (v) => {
  const t = String(v ?? '').trim()
  const x = Number(t.includes(',') ? t.replace(/\./g, '').replace(',', '.') : t)
  return Number.isFinite(x) ? x : 0
}
const br = (v) => n2(v).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

// Itens da nota para corrigir um a um (CST, CFOP, base, alíquota e ICMS de cada produto)
function ItensDaNota({ lote, refNota, salvo, usar }) {
  const [dados, setDados] = useState(null)
  const [lista, setLista] = useState(null)
  const [erro, setErro] = useState(null)
  React.useEffect(() => {
    api.get(`/api/validar-sped/${lote}/nota?ref=${encodeURIComponent(refNota)}`)
      .then((d) => {
        setDados(d)
        const base = (d.itens || []).map((x) => ({ ...x, bc: br(x.bc), aliq: br(x.aliq), icms: br(x.icms) }))
        const ja = salvo?.itens ? Object.fromEntries(salvo.itens.map((x) => [String(x.num), x])) : {}
        setLista(base.map((x) => ({ ...x, ...(ja[String(x.num)] || {}) })))
      })
      .catch((e) => setErro(e.message))
  }, [lote, refNota])
  if (erro) return <Aviso tipo="erro">{erro}</Aviso>
  if (!dados) return <div className="text-xs text-muted">Abrindo a nota...</div>
  if (!dados.itens.length) return <div className="text-xs text-muted">{dados.motivo}</div>
  const muda = (i, k, v) => setLista((l) => l.map((x, j) => {
    if (j !== i) return x
    const y = { ...x, [k]: v }
    if (k === 'bc' || k === 'aliq') y.icms = br(n2(y.bc) * n2(y.aliq) / 100)
    if (k === 'cst' && /(40|41|50|60)$/.test(v)) { y.bc = '0,00'; y.aliq = '0,00'; y.icms = '0,00' }
    return y
  }))
  const tot = (k) => br(lista.reduce((a, x) => a + n2(x[k]), 0))
  const temSug = (x) => x.sugestao && x.sugestao.cst
  const aceita = (x) => temSug(x) && x.cst === x.sugestao.cst && n2(x.aliq) === x.sugestao.aliq && x.cfop === (x.sugestao.cfop || x.cfop)
    && (x.sugestao.ok || Math.abs(n2(x.bc) - x.sugestao.bc) < 0.05)
  const comSug = (x) => (temSug(x) && !x.sugestao.ok ? { ...x, cst: x.sugestao.cst, cfop: x.sugestao.cfop || x.cfop, aliq: br(x.sugestao.aliq), bc: br(x.sugestao.bc), icms: br(x.sugestao.icms) } : x)
  const usarSug = (i) => setLista((l) => l.map((x, j) => (j === i ? comSug(x) : x)))
  const veio = (x, k, f = (v) => v) => x.antes && x.antes[k] !== dados.itens.find((y) => y.num === x.num)?.[k]
    && <div className="num pl-1.5 text-muted line-through" title="Como veio no arquivo">{f(x.antes[k]) || '-'}</div>
  const pendSug = lista.filter((x) => temSug(x) && !aceita(x)).length
  return (
    <div>
      <div className="mb-2 text-xs font-semibold text-navy">{dados.corrigido
        ? 'Assim ficou no SPED corrigido. Não precisa mexer: altere só se o programa tiver errado. O valor que veio no arquivo aparece embaixo, riscado.'
        : 'Os valores abaixo são os do arquivo recebido, antes do que o programa corrigiu.'}</div>
      <div className="mb-2 text-xs text-muted">
        {dados.fonte === 'SPED_ORIGINAL'
          ? 'Itens do C170 do SPED original, guardados pelo programa quando tirou o C170 da NF-e própria (o PVA não aceita C170 nela). Servem para refazer o C190, o C100 e o E110. '
          : dados.fonte === 'XML'
          ? 'Itens do XML da nota. NF-e própria não leva C170 no SPED: os itens corrigidos servem para refazer o C190 (por CST, CFOP e alíquota), o C100 e o E110.'
          : dados.sefaz ? 'Itens da nota como estão na SEFAZ; onde o SPED veio com outro produto, aparece qual era. Ao aplicar, o programa refaz o C190, o C100 e o E110 pelos itens.'
          : 'Itens do C170. Ao aplicar, o programa refaz o C190, o C100 e o E110 pelos itens.'}
        {' '}A coluna "Sugerido pela regra" mostra o CST, o CFOP, a alíquota e a base pela regra de SC (ST, isentos, cesta básica, alíquota interna ou interestadual) com o motivo; nada muda sem você clicar em "usar".
        {' '}Base, alíquota e ICMS de cada produto: o ICMS é recalculado ao mudar a base ou a alíquota (pode ajustar à mão).
      </div>
      <TabelaRolavel>
        <table className="w-full min-w-[900px] text-xs">
          <thead><tr className="text-left text-muted"><th className="py-1">Item</th><th>Produto</th><th>NCM</th><th>Valor</th><th>CST</th><th>CFOP</th><th>Base</th><th>Alíq. %</th><th>ICMS</th><th>Sugerido pela regra</th></tr></thead>
          <tbody>{lista.map((x, i) => (
            <tr key={x.num} className="border-t border-line">
              <td className="num py-1">{x.num}</td>
              <td className="max-w-[260px]"><div className="truncate" title={x.descricao}>{x.cod} · {x.descricao}</div>
                {x.na_nota && <div className="truncate text-warn" title={x.na_nota}>na nota da SEFAZ: {x.na_nota}</div>}</td>
              <td className="num pr-2">{x.ncm || '-'}</td>
              <td className="num">{br(n2(x.vl_item) - n2(x.vl_desc))}</td>
              <td><input className="input num !w-16 !px-1.5 !py-1 text-xs" value={x.cst} onChange={(ev) => muda(i, 'cst', ev.target.value)} />{veio(x, 'cst')}</td>
              <td><input className="input num !w-16 !px-1.5 !py-1 text-xs" value={x.cfop} onChange={(ev) => muda(i, 'cfop', ev.target.value)} />{veio(x, 'cfop')}</td>
              <td><input className="input num !w-24 !px-1.5 !py-1 text-xs" value={x.bc} onChange={(ev) => muda(i, 'bc', ev.target.value)} />{veio(x, 'bc', br)}</td>
              <td><input className="input num !w-16 !px-1.5 !py-1 text-xs" value={x.aliq} onChange={(ev) => muda(i, 'aliq', ev.target.value)} />{veio(x, 'aliq', br)}</td>
              <td><input className="input num !w-24 !px-1.5 !py-1 text-xs" value={x.icms} onChange={(ev) => muda(i, 'icms', ev.target.value)} />{veio(x, 'icms', br)}</td>
              <td className="max-w-[300px] pl-2">
                {temSug(x) ? (
                  <div title={`${x.sugestao.motivo} ${x.sugestao.conferir || ''}`}>
                    {aceita(x) ? <span className="font-semibold text-ok">✓ pela regra</span> : <>
                      <span className="num font-semibold">CST {x.sugestao.cst}{x.sugestao.cfop && x.sugestao.cfop !== x.cfop ? ` · CFOP ${x.sugestao.cfop}` : ''} · {br(x.sugestao.aliq)}%{x.sugestao.cst.endsWith('20') ? ` · base ${br(x.sugestao.bc)}` : ''}</span>
                      <button className="ml-1 text-xs font-semibold text-navy underline" onClick={() => usarSug(i)}>usar</button>
                    </>}
                    <div className="truncate text-muted">{x.sugestao.motivo}</div>
                    {x.sugestao.conferir && <div className="truncate text-warn">{x.sugestao.conferir}</div>}
                  </div>
                ) : <span className="text-muted">{x.sugestao?.sem_regra || 'sem regra para esta operação'}</span>}
              </td>
            </tr>
          ))}
            <tr className="border-t border-line font-semibold"><td colSpan={6} className="py-1">Total</td><td className="num">{tot('bc')}</td><td /><td className="num">{tot('icms')}</td><td /></tr>
          </tbody>
        </table>
      </TabelaRolavel>
      <div className="mt-2 flex gap-2">
        {pendSug > 0 && <button className="btn-ghost" onClick={() => setLista((l) => l.map(comSug))}>Usar todas as sugestões ({pendSug})</button>}
        <button className="btn-gold" onClick={() => usar(lista.map((x) => ({ num: x.num, cst: x.cst, cfop: x.cfop, bc: x.bc, aliq: x.aliq, icms: x.icms, vl_item: x.vl_item, vl_desc: x.vl_desc, bcst: x.bcst, st: x.st, ipi: x.ipi, outros: x.outros })))}>Usar estes itens</button>
        {salvo && <button className="btn-ghost" onClick={() => usar(null)}>Desfazer a correção dos itens</button>}
      </div>
    </div>
  )
}

// Apuração do ICMS antes e depois das correções, e as guias
function QuadroApuracao({ a }) {
  if (!a || !a.depois?.icms) return null
  const linhas = [['Total de débitos (saídas + ajustes)', 'debitos'], ['Total de créditos (entradas + ajustes)', 'creditos'],
    ['Saldo credor do mês anterior', 'saldo_credor_anterior'], ['Deduções', 'deducoes'], ['ICMS a recolher', 'a_recolher'],
    ['Saldo credor para o mês seguinte', 'saldo_credor_transportar']]
  return (
    <div className="rounded-xl border border-line bg-white p-4">
      <div className="mb-2 font-semibold text-navy">Apuração do ICMS e guias</div>
      <table className="w-full max-w-[760px] text-sm">
        <thead><tr className="text-left text-xs text-muted"><th className="py-1">E110</th><th className="text-right">Arquivo recebido</th><th className="text-right">Arquivo corrigido</th><th className="text-right">Diferença</th></tr></thead>
        <tbody>{linhas.map(([rot, k]) => {
          const x = a.antes?.icms?.[k] || 0, y = a.depois.icms[k] || 0, dif = y - x
          return (
            <tr key={k} className={`border-t border-line ${k === 'a_recolher' ? 'font-semibold' : ''}`}>
              <td className="py-1">{rot}</td><td className="num text-right">{br(x)}</td><td className="num text-right">{br(y)}</td>
              <td className={`num text-right ${Math.abs(dif) > 0.004 ? 'text-warn font-semibold' : 'text-muted'}`}>{Math.abs(dif) > 0.004 ? br(dif) : '-'}</td>
            </tr>
          )
        })}</tbody>
      </table>
      {a.depois.guias.length > 0 && (
        <table className="mt-3 w-full max-w-[760px] text-sm">
          <thead><tr className="text-left text-xs text-muted"><th className="py-1">Guia</th><th>Código da receita</th><th>Vencimento</th><th className="text-right">Valor</th></tr></thead>
          <tbody>
            {a.depois.guias.map((gx, i) => (
              <tr key={i} className="border-t border-line"><td className="py-1">{gx.tipo} {gx.uf}</td><td className="num">{gx.cod_rec}</td>
                <td className="num">{gx.vencimento ? `${gx.vencimento.slice(0, 2)}/${gx.vencimento.slice(2, 4)}/${gx.vencimento.slice(4)}` : ''}</td>
                <td className="num text-right">{br(gx.valor)}</td></tr>
            ))}
            <tr className="border-t border-line font-semibold"><td className="py-1" colSpan={3}>Valor das guias</td><td className="num text-right">{br(a.depois.total_guias)}</td></tr>
          </tbody>
        </table>
      )}
    </div>
  )
}

// ICMS do mês na ordem em que a contadora trabalha: esperado (saídas), débitos do SPED, créditos das entradas e guia
const TIPOS_DECISAO = ['faltando', 'mes_anterior', 'invertidas', 'canceladas', 'proprias', 'fora', 'mes_seguinte', 'outro_mes', 'lancadas', 'acertadas', 'credito', 'menor', 'sem_sefaz']
const ORDENS = { data: 'data e número', nome: 'fornecedor', valor: 'valor do ICMS' }
const ordenar = (notas, por) => [...notas].sort((a, b) => (
  por === 'valor' ? Math.abs(b.icms) - Math.abs(a.icms) : por === 'nome' ? (a.nome || a.doc || '').localeCompare(b.nome || b.doc || '', 'pt-BR') : 0)
  || (a.data || '').localeCompare(b.data || '') || Number(a.numero) - Number(b.numero))

// Itens da nota que está na SEFAZ e não no SPED
function ItensSefaz({ lote, chave }) {
  const [dados, setDados] = useState(null)
  React.useEffect(() => {
    api.get(`/api/validar-sped/${lote}/nota-sefaz?chave=${chave}`).then(setDados).catch((e) => setDados({ itens: [], motivo: e.message }))
  }, [lote, chave])
  if (!dados) return <div className="text-xs text-muted">Abrindo a nota...</div>
  if (!dados.itens.length) return <div className="text-xs text-muted">{dados.motivo}</div>
  return (
    <TabelaRolavel>
      <table className="w-full min-w-[760px] text-xs">
        <thead><tr className="text-left text-muted"><th className="py-1">Item</th><th>Produto</th><th>NCM</th><th>CFOP</th><th>CST</th><th className="text-right">Valor</th><th className="text-right">Base</th><th className="text-right">Alíq. %</th><th className="text-right">ICMS</th></tr></thead>
        <tbody>{dados.itens.map((x, i) => (
          <tr key={i} className="border-t border-line">
            <td className="num py-1">{x.num}</td><td className="pr-2">{x.descricao || x.cod}</td><td className="num">{x.ncm}</td><td className="num">{x.cfop}</td><td className="num">{x.cst}</td>
            <td className="num text-right">{br(x.vl_item - x.vl_desc)}</td><td className="num text-right">{br(x.bc)}</td><td className="num text-right">{br(x.aliq)}</td><td className="num text-right">{br(x.icms)}</td>
          </tr>
        ))}</tbody>
      </table>
    </TabelaRolavel>
  )
}

// Nota aberta dentro do quadro: a decisão e os itens
function NotaAberta({ n, lote, q, dec, escolhas, setEscolhas, marcar }) {
  const tipo = TIPOS_DECISAO.find((t) => (q[t] || []).some((x) => x.ref === n.ref))
  const x = tipo && q[tipo].find((z) => z.ref === n.ref)
  const chave = n.ref.replace('SEFAZ#', '')
  const kItens = `${n.ref_nota}#ITENS`
  const d = { ...dec, escolher: (...a) => { marcar(); dec.escolher(...a) }, muda: (m) => { marcar(); dec.muda(m) } }
  const temDecisao = x && dec.opcoes(tipo, x)
  const editavel = n.ref_nota && tipo !== 'lancadas' && tipo !== 'invertidas'
  return (
    <div className="space-y-2 rounded-lg bg-navy-50 px-3 py-2 text-xs text-ink">
      {x?.motivo && <div className="text-muted">{x.motivo}</div>}
      {temDecisao && <div className="flex flex-wrap items-center gap-2"><b>O que fazer com a nota:</b><div><DecisaoNota q={q} dec={d} tipo={tipo} x={x} escolhas={escolhas} /></div></div>}
      {x?.erro && <div className="font-semibold text-bad">Não foi lançada: {x.erro.motivo}</div>}
      {x?.erro?.falta_part && d.cadastro(x)}
      {editavel ? <>
        <ItensDaNota lote={lote} refNota={n.ref_nota} salvo={escolhas[kItens]}
          usar={(lista) => { marcar(); setEscolhas((y) => { const z = { ...y }; if (lista) z[kItens] = { acao: 'itens', itens: lista }; else delete z[kItens]; return z }) }} />
        {escolhas[kItens] && <div className="font-semibold text-ok">Itens ajustados.</div>}
      </> : <ItensSefaz lote={lote} chave={chave} />}
    </div>
  )
}

function IcmsDoMes({ q, efeitos = [], lote, escolhas, setEscolhas, aplicar, rodando }) {
  const e = q?.icms_mes, periodo = q?.periodo
  const [aberto, setAberto] = useState({})
  const [nota, setNota] = useState('')
  const [por, setPor] = useState('data')
  const [mudou, setMudou] = useState(false)
  React.useEffect(() => setMudou(false), [q])
  if (!e) return null
  if (e.incompleto) return <Aviso>Para mostrar o ICMS esperado pela SEFAZ, importe também as planilhas de saída de {periodo}: {e.incompleto.join(', ')}.</Aviso>
  const mais = (v) => `${v > 0 ? '+' : ''}${br(v)}`
  const dia = (d) => (d ? `${d.slice(8, 10)}/${d.slice(5, 7)}` : '')
  const linha = (k, rot, v, { forte, sub, extra } = {}) => (
    <tr key={k} className={`border-t border-line ${forte ? 'font-semibold' : sub ? 'text-xs text-muted' : ''}`}>
      <td className={`py-1 ${sub ? 'pl-5' : ''}`}>{rot}</td><td className="num whitespace-nowrap py-1 text-right">{v}</td><td className="whitespace-nowrap py-1 pl-3 text-right">{extra}</td>
    </tr>
  )
  const abrir = (k) => <button className="text-xs font-semibold text-navy underline" onClick={() => setAberto((x) => ({ ...x, [k]: !x[k] }))}>{aberto[k] ? 'esconder' : 'ver as notas'}</button>
  const dec = decisoesSefaz(q, escolhas, setEscolhas)
  const lista = (k, notas) => aberto[k] && ordenar(notas, por).map((n) => {
    const id = `${k}|${n.ref}|${n.ref_nota}`, sel = nota === id
    return (
      <Fragment key={id}>
        {linha(id, <button className="text-left hover:text-navy" onClick={() => setNota(sel ? '' : id)}>{sel ? '▾' : '▸'} {n.numero} · {dia(n.data)} · {n.nome || (n.doc ? `CNPJ/CPF ${cnpjBr(n.doc)}` : 'participante não informado')}</button>, mais(n.icms),
          { sub: true, extra: <button className="font-semibold text-navy underline" onClick={() => setNota(sel ? '' : id)}>{sel ? 'fechar' : 'ver itens e ajustar'}</button> })}
        {sel && <tr><td colSpan={3} className="pb-2 pl-5"><NotaAberta n={n} lote={lote} q={q} dec={dec} escolhas={escolhas} setEscolhas={setEscolhas} marcar={() => setMudou(true)} /></td></tr>}
      </Fragment>
    )
  })
  const etapa = (n, t) => <tr key={`e${n}`}><td colSpan={3} className="pb-1 pt-4 text-sm font-semibold text-navy">{n}. {t}</td></tr>
  const c = e.creditos, g = e.guia
  const cf = c?.conferencia, num = (v) => v.toLocaleString('pt-BR')
  const ent = (q.totais || []).find((t) => t.oper === '0' && t.modelo === 'NF-e')
  const muda = (ent?.conta || []).filter((x) => ['fora', 'mes_seguinte', 'outro_mes', 'faltando', 'de_outro_mes', 'sem_sefaz'].includes(x.motivo))
  const igualado = efeitos.filter((x) => x.motivo.includes('igualado à nota'))
  return (
    <div className="rounded-xl border border-line bg-white p-4">
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <div className="mr-auto font-semibold text-navy">ICMS do mês ({periodo})</div>
        <label className="text-xs text-muted">Notas em ordem de <select className="input ml-1 !w-40 !py-1 text-xs" value={por} onChange={(ev) => setPor(ev.target.value)}>
          {Object.entries(ORDENS).map(([k, rot]) => <option key={k} value={k}>{rot}</option>)}</select></label>
      </div>
      {e.situacao !== 'bate' && <div className="mt-2"><Aviso tipo="erro">As saídas não batem: os débitos do SPED estão {br(Math.abs(e.dif))} {e.situacao} do esperado pela SEFAZ. Resolva na Conferência com a SEFAZ antes de transmitir.</Aviso></div>}
      <table className="w-full max-w-[980px] table-fixed text-sm"><colgroup><col /><col className="w-28" /><col className="w-52" /></colgroup><tbody>
        {etapa(1, 'Esperado pela SEFAZ: ICMS das saídas')}
        {e.tipos.map((t) => <Fragment key={t.modelo}>
          {linha(t.modelo, `${t.modelo} de saída, emitidas pelo cliente (${t.n.toLocaleString('pt-BR')} notas)`, br(t.icms))}
          {t.planilhas.length > 1 && t.planilhas.map((p, i) => linha(`${t.modelo}${i}`, <span title={p.nome}>Planilha {i + 1}: {dia(p.de)} a {dia(p.ate)}, {p.n.toLocaleString('pt-BR')} notas</span>, br(p.icms), { sub: true }))}
        </Fragment>)}
        {linha('esp', 'Esperado pela SEFAZ', br(e.esperado), { forte: true })}
        {etapa(2, 'Débitos no SPED')}
        {linha('deb', 'Débitos das notas de saída', br(e.debitos), { forte: true, extra: e.situacao === 'bate' ? <span className="chip bg-green-50 text-ok">Bate</span> : <span className={`chip ${e.situacao === 'abaixo' ? 'bg-red-50 text-bad' : 'bg-amber-50 text-warn'}`}>{mais(e.dif)}</span> })}
        {e.devolucoes.n > 0 && linha('dev', `Mais: devolução ou troca com o fornecedor (${e.devolucoes.n} nota(s)); devolve o crédito da compra`, mais(e.devolucoes.icms), { extra: abrir('dev') })}
        {lista('dev', e.devolucoes.notas)}
        {Math.abs(e.outros_debitos) > 0.01 && linha('odeb', 'Outros débitos e ajustes da apuração', mais(e.outros_debitos))}
        {etapa(3, 'Créditos das entradas (NF-e de compra), para você avaliar')}
        <tr key="nor"><td colSpan={3} className="pb-1 text-xs text-muted">É normal variar: a SEFAZ conta pela emissão, e o SPED, pela entrada da mercadoria.</td></tr>
        {c ? <>
          {cf && <tr key="conf"><td colSpan={3} className="pb-3">
            <TabelaRolavel><table className="w-full min-w-[640px] text-xs">
              <thead><tr className="bg-navy-50 text-muted"><th className="px-3 py-1.5 text-left">NF-e de entrada</th><th className="pr-3 text-right">Notas na SEFAZ</th><th className="pr-3 text-right">ICMS na SEFAZ</th><th className="pr-3 text-right">Notas no SPED</th><th className="pr-3 text-right">ICMS no SPED</th><th className="pr-3 text-right">Diferença</th></tr></thead>
              <tbody>
                {cf.planilhas.map((p, i) => <tr key={i} className="border-t border-line"><td className="px-3 py-1" title={p.nome}>Planilha {i + 1}: {dia(p.de)} a {dia(p.ate)}</td><td className="num pr-3 text-right">{num(p.n)}</td><td className="num pr-3 text-right">{br(p.icms)}</td><td className="num pr-3 text-right">{num(p.sped_n)}</td><td className="num pr-3 text-right">{br(p.sped_icms)}</td><td className="num pr-3 text-right">{mais(p.sped_icms - p.icms)}</td></tr>)}
                {cf.planilhas.length > 0 && cf.outras.n > 0 && <tr className="border-t border-line"><td className="px-3 py-1">No SPED, de outro mês ou fora das planilhas</td><td className="num pr-3 text-right">0</td><td className="num pr-3 text-right">{br(0)}</td><td className="num pr-3 text-right">{num(cf.outras.n)}</td><td className="num pr-3 text-right">{br(cf.outras.icms)}</td><td className="num pr-3 text-right">{mais(cf.outras.icms)}</td></tr>}
                <tr className="border-t border-line font-semibold"><td className="px-3 py-1">Total</td><td className="num pr-3 text-right">{num(cf.n)}</td><td className="num pr-3 text-right">{br(c.destacado)}</td><td className="num pr-3 text-right">{num(cf.sped_n)}</td><td className="num pr-3 text-right">{br(c.aceito)}</td><td className="num pr-3 text-right">{mais(c.aceito - c.destacado)}</td></tr>
              </tbody>
            </table></TabelaRolavel>
            {cf.proprias > 0 && <div className="mt-1 text-xs text-muted">Inclui {num(cf.proprias)} nota(s) de entrada emitida(s) pelo próprio cliente.</div>}
            {ent && muda.length > 0 && <div className="mt-1 text-xs text-muted">Quantidade: {num(ent.sefaz.n)} na SEFAZ{muda.map((x) => `; ${x.vl < 0 ? 'menos' : 'mais'} ${x.notas} ${x.texto}`).join('')}. No SPED: {num(ent.sped.n)}.</div>}
            <div className="mt-1 text-xs text-muted">A diferença do ICMS, por motivo:</div>
          </td></tr>}
          {linha('dest', `Destacado nas NF-e de entrada da SEFAZ${ent ? ` (${ent.sefaz.n.toLocaleString('pt-BR')} notas)` : ''}`, br(c.destacado))}
          {c.grupos.map((q) => <Fragment key={q.motivo}>
            {linha(q.motivo, `${q.icms < 0 ? 'Menos' : 'Mais'}: ${q.n} ${q.texto}`, mais(q.icms), { extra: <>{['faltando', 'diferenca', 'outras'].includes(q.motivo) ? <span className="chip mr-2 bg-amber-50 text-warn">{q.motivo === 'faltando' ? 'para decidir' : 'conferir'}</span> : <span className="chip mr-2 bg-green-50 text-ok">explicado</span>}{abrir(q.motivo)}</> })}
            {lista(q.motivo, q.notas)}
          </Fragment>)}
          {igualado.length > 0 && <tr key="igu"><td colSpan={3} className="pb-1 pl-5 text-xs text-muted">Nesta conta o crédito do SPED já está igual ao destacado: {igualado.map((x) => `${x.n} nota(s) com crédito ${x.motivo.includes('maior') ? 'maior' : 'menor'} foram acertadas (${mais(x.credito)})`).join('; ')}.</td></tr>}
          {c.simples?.n > 0 && <>
            {linha('acn', 'Crédito das notas, no item', br(c.aceito - c.simples.icms))}
            {linha('asn', `Crédito do Simples (DCIP): ${c.simples.n} nota(s), em ajuste separado`, br(c.simples.icms), { extra: <button className="text-xs font-semibold text-navy underline" onClick={() => document.getElementById('dcip')?.scrollIntoView({ behavior: 'smooth' })}>ver a lista</button> })}
          </>}
          {linha('ace', `Crédito aceito no SPED${ent ? ` (${ent.sped.n.toLocaleString('pt-BR')} NF-e de entrada)` : ''}`, br(c.aceito), { forte: true })}
        </> : linha('sem', 'As planilhas de entrada deste mês não foram importadas.', '')}
        {Math.abs(e.outros_creditos) > 0.01 && linha('ocre', c ? 'Outros créditos (energia, frete, ajustes)' : 'Créditos no SPED', mais(e.outros_creditos))}
        {etapa(4, 'Guia')}
        {linha('gd', 'Total de débitos', br(g.debitos))}
        {linha('gc', 'Menos: total de créditos', br(-g.creditos))}
        {g.saldo_credor_anterior > 0 && linha('gs', 'Menos: saldo credor do mês anterior', br(-g.saldo_credor_anterior))}
        {g.deducoes > 0 && linha('gx', 'Menos: deduções', br(-g.deducoes))}
        {g.saldo_credor_transportar > 0 ? linha('gt', 'Saldo credor para o mês seguinte', br(g.saldo_credor_transportar), { forte: true }) : linha('gr', 'ICMS a recolher', br(g.a_recolher), { forte: true })}
      </tbody></table>
      {mudou && (
        <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-line pt-3">
          <div className="text-xs text-muted">O quadro só muda depois de aplicar. Dá para ajustar várias notas antes.</div>
          <button className="btn-gold ml-auto" disabled={rodando} onClick={aplicar}><Icon name="play" />Aplicar e validar de novo</button>
        </div>
      )}
    </div>
  )
}

// Crédito dos fornecedores do Simples: vai em C197, separado da nota, e tem de ser igual ao da DCIP
function CreditoSimples({ s, escolhas, setEscolhas, aplicar, rodando }) {
  const [mudou, setMudou] = useState(false)
  React.useEffect(() => setMudou(false), [s])
  if (!s || !(s.notas.length + s.possiveis.length)) return null
  const conferir = s.notas.filter((x) => x.conferir).length
  const escolher = (x, acao) => {
    setMudou(true)
    setEscolhas((e) => { const y = { ...e }; if (acao) y[x.ref] = { acao }; else delete y[x.ref]; return y })
  }
  const linha = (x, sem) => (
    <tr key={x.ref_nota} className="border-t border-line align-top">
      <td className="px-3 py-1.5"><div className="num font-semibold">{x.numero} · {dataBr(x.data)}</div><div className="text-muted">entrada {dataBr(x.entrada)}</div></td>
      <td className="py-1.5 pr-3"><div>{x.nome}</div><div className="num text-muted">{cnpjBr(x.doc)}</div></td>
      <td className="num whitespace-nowrap py-1.5 pr-3 text-right">{sem ? '' : br(x.base)}</td>
      <td className="num whitespace-nowrap py-1.5 pr-3 text-right">{sem ? '' : `${br(x.aliq)}%`}</td>
      <td className="num whitespace-nowrap py-1.5 pr-3 text-right font-semibold">{sem ? '0,00' : br(x.icms)}</td>
      <td className="max-w-[420px] py-1.5 pr-3 text-muted">{x.conferir && <span className="chip mr-1 bg-amber-50 text-warn">conferir</span>}{x.motivo}
        {(x.tirado || x.acao || escolhas[x.ref]?.acao === 'manter') && <div className="mt-1"><button className="font-semibold text-navy underline" onClick={() => escolher(x, escolhas[x.ref]?.acao === 'manter' ? '' : 'manter')}>
          {escolhas[x.ref]?.acao === 'manter' ? 'Voltar à regra do programa' : 'Manter o crédito do Simples'}</button></div>}</td>
    </tr>
  )
  return (
    <div id="dcip" className="rounded-xl border border-line bg-white p-4">
      <div className="mb-1 font-semibold text-navy">Crédito do Simples para a DCIP</div>
      <div className="mb-2 text-sm">Total: <b className="num">{br(s.icms)}</b> em {s.n} nota(s){conferir ? `, ${conferir} para conferir` : ''}. No SPED ele vai separado (C197, {s.codigo}), com o ICMS da nota zerado, para não entrar duas vezes. A DCIP (tipo 2, subtipo 92) e a DIME levam este mesmo valor.</div>
      <TabelaRolavel>
        <table className="w-full min-w-[900px] text-xs">
          <thead><tr className="bg-navy-50 text-left text-muted"><th className="px-3 py-1.5">Nota</th><th>Fornecedor</th><th className="pr-3 text-right">Base</th><th className="pr-3 text-right">Alíquota</th><th className="pr-3 text-right">Crédito</th><th>De onde vem</th></tr></thead>
          <tbody>{s.notas.map((x) => linha(x))}
            {[['Sem crédito por enquanto: falta confirmar', s.possiveis.filter((x) => !x.definitivo)], ['Sem direito a crédito, pelo texto da nota', s.possiveis.filter((x) => x.definitivo)]].map(([t, l]) => l.length > 0 && (
              <Fragment key={t}><tr><td colSpan={6} className="px-3 pb-1 pt-3 font-semibold text-navy">{t}</td></tr>{l.map((x) => linha(x, true))}</Fragment>
            ))}</tbody>
        </table>
      </TabelaRolavel>
      <div className="mt-2 text-xs text-muted">A lista também está no Excel, na aba "Crédito do Simples para a DCIP".</div>
      {mudou && <div className="mt-2 flex"><button className="btn-gold ml-auto" disabled={rodando} onClick={aplicar}><Icon name="play" />Aplicar e validar de novo</button></div>}
    </div>
  )
}

// CFOP e CST de cada item das planilhas contra a regra: o que foi corrigido e o que orientar ao cliente
function AvaliacaoItens({ a }) {
  const [ver, setVer] = useState('')
  if (!a) return null
  const n = a.avaliados, num = (v) => v.toLocaleString('pt-BR')
  const corrigidos = a.corrigidos.reduce((t, x) => t + x.n, 0)
  const grupos = [
    ['maior', true, 'ICMS pago a mais', a.maior],
    ['maior', false, 'ICMS talvez pago a mais: confirme a regra do produto antes de orientar', a.maior_conferir],
    ['menor', false, 'Saiu sem imposto ou com menos do que a regra parece pedir: confira', a.menor],
  ].map(([tipo, certo, titulo, total]) => ({ k: `${tipo}${certo}`, titulo, total, lista: a.orientar.filter((x) => x.tipo === tipo && x.certo === certo) })).filter((g) => g.lista.length)
  return (
    <div className="rounded-xl border border-line bg-white p-4">
      <div className="mb-1 font-semibold text-navy">CFOP e CST item por item</div>
      <div className="text-sm">
        {num(n.nfe + n.nfce)} itens de venda e {num(n.entradas)} de compra avaliados. {corrigidos ? `${corrigidos} correção(ões) no SPED, na lista "Corrigido pelo programa pela regra", com desfazer.` : 'Nenhum CFOP ou CST precisou mudar no SPED.'} O ICMS das saídas não muda.
      </div>
      {grupos.length > 0 && <>
        <div className="mt-3 text-sm font-semibold text-navy">Para orientar o cliente nas próximas notas</div>
        <div className="mb-1 text-xs text-muted">O imposto destacado continua no débito, porque é o que a SEFAZ espera. NFC-e não tem carta de correção: o acerto é no cadastro do produto.</div>
        {grupos.map((g) => (
          <div key={g.k} className="mt-2">
            <button className="text-left text-sm" onClick={() => setVer(ver === g.k ? '' : g.k)}>
              {g.titulo}: <b className="num">{br(Math.abs(g.total))}</b> em {g.lista.length} produto(s) <span className="text-xs font-semibold text-navy underline">{ver === g.k ? 'esconder' : 'ver'}</span>
            </button>
            {ver === g.k && (
              <TabelaRolavel>
                <table className="mt-1 w-full min-w-[900px] text-xs">
                  <thead><tr className="bg-navy-50 text-left text-muted"><th className="px-3 py-1.5">Produto</th><th>Notas</th><th>Como saiu</th><th>Como emitir</th><th className="pr-3 text-right">Valor</th><th className="pr-3 text-right">{g.k.startsWith('maior') ? 'Pago a mais' : 'A menos'}</th></tr></thead>
                  <tbody>{g.lista.map((x, i) => (
                    <tr key={i} className="border-t border-line align-top">
                      <td className="px-3 py-1"><b>{x.produto}</b><div className="num text-muted">{x.cod} · NCM {x.ncm}</div></td>
                      <td className="num max-w-[180px] py-1 pr-2" title={x.notas.join(', ')}>{x.modelo} {x.notas.slice(0, 3).join(', ')}{x.n_notas > 3 ? ` e mais ${x.n_notas - 3}` : ''}</td>
                      <td className="py-1 pr-2">{x.saiu}</td><td className="max-w-[300px] py-1 pr-2">{x.como}</td>
                      <td className="num py-1 pr-3 text-right">{br(x.valor)}</td><td className="num py-1 pr-3 text-right font-semibold">{br(Math.abs(x.dif))}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </TabelaRolavel>
            )}
          </div>
        ))}
        <div className="mt-2 text-xs text-muted">A lista completa, com as notas, está na aba "Orientar o cliente" do Excel.</div>
      </>}
    </div>
  )
}

// O que o programa não corrigiu sozinho e tem correção possível: a correção é escolhida aqui, item a item
const soInfo = (p) => String(p.motivo || '').startsWith('Só informação')

// Avisos que não mudam o SPED (vale a nota autorizada): ficam para o escritório conferir e orientar o cliente
function Informacoes({ conferidos = [] }) {
  const info = conferidos.filter(soInfo)
  if (!info.length) return null
  return (
    <div className="card p-5">
      <div className="mb-1 text-sm font-semibold text-navy">Para conferir e orientar o cliente ({info.length})</div>
      <div className="mb-2 text-xs text-muted">Não mudam o SPED nem geram erro: o arquivo segue a nota autorizada. Também saem na aba "Conferido na tela" do Excel.</div>
      <TabelaRolavel>
        <table className="w-full min-w-[700px] text-xs">
          <tbody>{info.map((p) => (
            <tr key={p.ref || `${p.codigo}${p.nota}`} className="border-t border-line align-top">
              <td className="py-1.5 pr-2 font-semibold">{GRUPO(p)}</td>
              <td className="num pr-2">{p.nota}</td>
              <td className="num pr-2">{p.valor}</td>
              <td className="text-muted">{String(p.motivo).replace(/^Só informação: /, '')}</td>
            </tr>
          ))}</tbody>
        </table>
      </TabelaRolavel>
    </div>
  )
}

function CorrecoesManuais({ lote, pendentes, conferidos = [], automaticos = [], escolhas, setEscolhas, aplicar, rodando }) {
  const [aberta, setAberta] = useState(null)
  const minhas = Object.keys(escolhas).filter((k) => !k.includes('#UC|') && !k.startsWith('UCF#') && !k.startsWith('SEFAZ#') && !k.startsWith('STC#') && !k.startsWith('ISC#'))
  const itens = pendentes.filter((p) => (p.ref && p.acoes) || p.ref_nota)
  if (!itens.length && !automaticos.length && !minhas.length) return null
  const muda = (ref, e) => setEscolhas((x) => {
    const y = { ...x }
    if (!e || !e.acao) delete y[ref]; else y[ref] = e
    return y
  })
  const qtd = minhas.length
  const temChave = itens.some((p) => p.codigo === 'C100_CHAVE_DV')
  return (
    <div className="rounded-xl border border-line bg-white p-4">
      <div className="mb-1 font-semibold text-navy">Ajustar pela tela: escolha a correção e valide de novo</div>
      <div className="mb-3 space-y-1 text-xs text-muted">
        <div>O que for escolhido aqui muda só o SPED. Onde a nota autorizada também precisa mudar, a linha mostra
          <span className="chip mx-1 bg-amber-50 text-warn">fora do SPED</span>: a CC-e corrige CFOP e CST, mas não corrige
          imposto, base nem alíquota (isso pede nota complementar).</div>
        {temChave && <div>Chave inválida: consulte a nota na SEFAZ antes de escolher. Nota cancelada continua com a chave; número
          inutilizado não leva chave e, desde 01/2023, não vai para o SPED. Só marque "inutilizado" se a inutilização constar na SEFAZ.</div>}
      </div>
      {itens.length > 0 && (
        <TabelaRolavel>
          <table className="w-full min-w-[900px] text-xs">
            <thead><tr className="bg-navy-50 text-left text-muted"><th className="px-3 py-1.5">Nota</th><th>Problema</th><th>Correção</th><th>Valor</th></tr></thead>
            <tbody>{itens.map((p) => {
              const chaveLinha = p.ref || `${p.ref_nota}#${p.codigo}#${p.valor}`
              const e = (p.ref && escolhas[p.ref]) || {}
              const [oper, emit, , mod, ser] = (p.ref || p.ref_nota).split('#')[0].split('|')
              const refNota = p.ref_nota || (p.ref && p.ref.split('#')[0].split('|').length === 6 ? p.ref.split('#')[0] : null)
              const editada = refNota && escolhas[`${refNota}#ITENS`]
              return (
                <Fragment key={chaveLinha}>
                <tr className="border-t border-line align-top">
                  <td className="px-3 py-1.5">
                    {p.codigo === 'E116_COD_REC' ? <div className="font-semibold">Apuração</div> : <>
                      <div className="num font-semibold">{p.nota}</div>
                      <div className="text-muted">mod. {mod} · série {ser || '0'} · {emit === '0' ? 'emissão própria' : 'terceiros'} · {oper === '0' ? 'entrada' : 'saída'}</div>
                    </>}
                  </td>
                  <td className="max-w-[340px] py-1.5 pr-2">
                    <div className="font-semibold">{GRUPO(p)}
                      {p.fora_do_sped && <span className="chip ml-1 bg-amber-50 text-warn">fora do SPED: {p.fora_do_sped}</span>}
                    </div>
                    <div className="num text-muted" title={p.valor}>
                      {p.codigo === 'C190_RED_BC' ? `CST ${p.valor} · CFOP ${p.cfop} · ${p.aliq}% · operação ${p.vl_opr} · base ${p.vl_bc}` : (p.valor || '(vazio)')}
                    </div>
                    <div className="text-muted">{p.motivo}</div>
                    {p.regra && <div className="mt-0.5 text-navy">Regra: {p.regra}</div>}
                  </td>
                  <td className="py-1.5">
                    {p.acoes && (
                      <select className="input text-xs" value={e.acao || ''} onChange={(ev) => muda(p.ref, ev.target.value ? { ...e, acao: ev.target.value } : null)}>
                        <option value="">Deixar para corrigir no sistema</option>
                        {p.acoes.map((a) => <option key={a} value={a}>{ROTULO[a](p)}</option>)}
                      </select>
                    )}
                    {refNota && (
                      <button className="mt-1 text-xs font-semibold text-navy underline" onClick={() => setAberta(aberta === chaveLinha ? null : chaveLinha)}>
                        {aberta === chaveLinha ? 'Fechar a nota' : 'Abrir a nota e corrigir os itens'}{editada ? ' (itens corrigidos)' : ''}
                      </button>
                    )}
                  </td>
                  <td className="py-1.5 pr-3">
                    {(e.acao === 'chave' || e.acao === 'cancelada') && (
                      <input className="input num w-full text-xs" placeholder="chave da consulta da SEFAZ (44 posições)" value={e.chave || ''}
                        onChange={(ev) => muda(p.ref, { ...e, chave: ev.target.value })} />
                    )}
                    {e.acao === 'cod_rec' && (
                      <input className="input num w-full text-xs" placeholder={`9 dígitos, ex.: ${p.sugerido || (p.receita || '1449') + '10014'}`} value={e.codigo || ''}
                        onChange={(ev) => muda(p.ref, { ...e, codigo: ev.target.value })} />
                    )}
                    {p.codigo === 'E116_COD_REC' && p.sugerido && e.codigo !== p.sugerido && (
                      <div className="mt-1 text-xs">
                        <button className="font-semibold text-navy underline" onClick={() => muda(p.ref, { ...e, acao: 'cod_rec', codigo: p.sugerido })}>
                          usar {p.sugerido}</button>
                        <div className="text-muted">{p.sugerido_motivo}</div>
                      </div>
                    )}
                    {e.acao === 'base_reduzida' && (
                      <input className="input num w-full text-xs" placeholder="base reduzida, ex.: 200,00" value={e.base || ''}
                        onChange={(ev) => muda(p.ref, { ...e, base: ev.target.value })} />
                    )}
                    {e.acao === 'base_reduzida' && p.base_sugerida && e.base !== p.base_sugerida && (
                      <button className="mt-1 text-xs font-semibold text-navy underline" onClick={() => muda(p.ref, { ...e, base: p.base_sugerida })}>
                        usar a base pela regra ({p.base_sugerida})
                      </button>
                    )}
                  </td>
                </tr>
                {aberta === chaveLinha && refNota && (
                  <tr><td colSpan={4} className="bg-navy-50/40 px-3 py-2">
                    <ItensDaNota lote={lote} refNota={refNota} salvo={escolhas[`${refNota}#ITENS`]}
                      usar={(lista) => { muda(`${refNota}#ITENS`, lista ? { acao: 'itens', itens: lista } : null); setAberta(null) }} />
                  </td></tr>
                )}
                </Fragment>
              )
            })}</tbody>
          </table>
        </TabelaRolavel>
      )}
      {automaticos.length > 0 && (
        <div className="mt-3">
          <div className="mb-1 text-sm font-semibold text-navy">Corrigido pelo programa pela regra ({automaticos.length})</div>
          <TabelaRolavel>
            <table className="w-full min-w-[700px] text-xs">
              <tbody>{automaticos.map((a) => {
                const desfeito = escolhas[a.ref]?.acao === 'desfazer'
                return (
                  <tr key={a.ref} className="border-t border-line align-top">
                    <td className="num py-1.5 pr-2">{a.nota}</td>
                    <td className="num pr-2">{a.valor.includes('/') ? `CST/CFOP ${a.valor}` : `CST ${a.valor} · CFOP ${a.cfop}`}</td>
                    <td className="text-muted">{a.motivo}</td>
                    <td className="pl-2">
                      <button className="text-xs font-semibold text-navy underline" onClick={() => muda(a.ref, desfeito ? null : { acao: 'desfazer' })}>
                        {desfeito ? 'Manter a correção' : 'Desfazer'}
                      </button>
                    </td>
                  </tr>
                )
              })}</tbody>
            </table>
          </TabelaRolavel>
        </div>
      )}
      {conferidos.filter((p) => !soInfo(p)).length > 0 && (
        <div className="mt-2 text-xs text-muted">Marcado como resolvido fora do SPED: {conferidos.filter((p) => !soInfo(p)).map((p) => `${p.nota} (${p.codigo})`).join(', ')}. Fica registrado na aba "Conferido na tela" do Excel.</div>
      )}
      <div className="mt-3 flex items-center gap-3">
        <span className="text-xs text-muted">{qtd} correção(ões) escolhida(s){itens.length === 0 && qtd ? ', já aplicadas no arquivo' : ''}</span>
        <button className="btn-gold ml-auto" disabled={rodando} onClick={aplicar}><Icon name="play" />Aplicar e validar de novo</button>
      </div>
    </div>
  )
}

// Compras que podem ser de uso e consumo: lista curta, pelo fornecedor; nada muda sem a pessoa confirmar item a item
function UsoConsumo({ q, escolhas, setEscolhas, aplicar, rodando }) {
  const [verDecididos, setVerDecididos] = useState(false)
  const [verCredito, setVerCredito] = useState(false)
  const [forn, setForn] = useState('')
  if (!q) return null
  const decidir = (linhas, acao) => setEscolhas((x) => {
    const y = { ...x }
    linhas.forEach((l) => l.refs.forEach((ref) => { if (acao) y[ref] = { ...y[ref], acao, doc: l.doc, auto: false }; else delete y[ref] }))
    return y
  })
  const marcar = (doc, acao) => setEscolhas((x) => {
    const y = { ...x }
    if (acao) y[`UCF#${doc}`] = { acao }; else delete y[`UCF#${doc}`]
    return y
  })
  const nomeF = Object.fromEntries(q.fornecedores.map((f) => [f.doc, f.nome]))
  const marcados = q.fornecedores.filter((f) => f.acao)
  const naTela = Object.keys(escolhas).filter((k) => k.startsWith('UCF#')).map((k) => [k.slice(4), escolhas[k].acao])
  const qtd = Object.keys(escolhas).filter((k) => k.includes('#UC|')).length + naTela.length
  const seguros = q.credito.filter((l) => !l.vendido)
  const t = q.totais
  const linha = (l) => {
    const acao = escolhas[l.refs[0]]?.acao || ''
    return (
      <tr key={l.tipo + l.refs[0]} className="border-t border-line align-top">
        <td className="px-3 py-1.5"><div className="font-semibold">{l.cod} · {l.descricao}</div>
          <div className="text-muted">{l.ncm ? `NCM ${l.ncm} · ` : ''}{l.fornecedor} · nota {l.notas.join(', ')} · CFOP {l.cfop.join(', ')}</div></td>
        <td className="num whitespace-nowrap py-1.5 pr-3 text-right">{br(l.valor)}</td>
        <td className="num whitespace-nowrap py-1.5 pr-3 text-right">{br(l.icms)}</td>
        <td className="max-w-[360px] py-1.5 pr-3 text-muted">{l.motivo}
          {l.diferenca > 0 && <div className="text-warn">{l.diferenca_tipo === 'DIFAL' ? 'Compra de outro estado: DIFAL estimado' : 'Comprado a 12%, que não vale para uso e consumo: diferença estimada'} em {br(l.diferenca)}.</div>}</td>
        <td className="py-1.5 pr-3">
          <select className="input text-xs" value={acao} onChange={(ev) => decidir([l], ev.target.value)}>
            {!l.auto && <option value="">{l.tipo === 'decidido' ? 'Desfazer a decisão' : 'Ainda não sei'}</option>}
            <option value="uso_consumo">{l.tipo === 'credito' ? 'É uso e consumo: tirar o crédito' : 'É uso e consumo'}</option>
            <option value="revenda">É revenda</option>
            {(l.auto || acao === 'manter') && <option value="manter">Desfazer: deixar como estava, com o crédito</option>}
          </select>
          {l.tipo === 'suspeito' && !escolhas[`UCF#${l.doc}`] && (
            <button className="mt-1 text-left text-xs font-semibold text-navy underline" onClick={() => marcar(l.doc, 'fornecedor_nao')}>Não sugerir mais deste fornecedor</button>
          )}
        </td>
      </tr>
    )
  }
  const tabela = (linhas) => (
    <TabelaRolavel>
      <table className="w-full min-w-[900px] text-xs">
        <thead><tr className="bg-navy-50 text-left text-muted"><th className="px-3 py-1.5">Produto</th><th className="pr-3 text-right">Valor</th><th className="pr-3 text-right">ICMS da nota</th><th>Por que está aqui</th><th>Decisão</th></tr></thead>
        <tbody>{linhas.map(linha)}</tbody>
      </table>
    </TabelaRolavel>
  )
  return (
    <div className="rounded-xl border border-line bg-white p-4">
      <div className="mb-1 font-semibold text-navy">Compras que podem ser de uso e consumo ({q.suspeitos.length})</div>
      <div className="mb-3 text-xs text-muted">
        A lista parte dos fornecedores que costumam ser de uso e consumo e deixa de fora o que aparece em vendas. Nada muda sem a sua decisão.
        "É uso e consumo" troca o CFOP para 1.556 (1.407 com ST; 2.556 ou 2.407 de outro estado), o CST para 90 (60 com ST) e tira o crédito de ICMS.
        "É revenda" tira o produto da lista também nos próximos meses.
        {!q.tem_vendas && <span className="text-warn"> O arquivo não traz os itens das vendas, então o programa não sabe o que foi vendido e só sugere embalagem, limpeza, escritório e EPI.</span>}
      </div>
      {(q.automaticos.uso > 0 || q.automaticos.revenda > 0) && (
        <div className="mb-3 rounded-lg bg-navy-50 px-3 py-2 text-xs">
          <div className="font-semibold text-navy">O programa acertou sozinho o que já veio em uso e consumo</div>
          {q.automaticos.uso > 0 && <div className="text-muted">{q.automaticos.uso} item(ns) sem venda: crédito tirado, <span className="num">{br(q.automaticos.credito)}</span> (RICMS/SC, art. 82, I).</div>}
          {q.automaticos.revenda > 0 && <div className="text-muted">{q.automaticos.revenda} item(ns) que aparecem em vendas ou sempre entraram como revenda nos meses anteriores: passaram para revenda, com crédito de <span className="num">{br(q.automaticos.credito_revenda)}</span>.</div>}
          <button className="font-semibold text-navy underline" onClick={() => setVerDecididos(!verDecididos)}>{verDecididos ? 'Esconder' : 'Ver ou desfazer'}</button>
        </div>
      )}
      {q.suspeitos.length > 0 ? tabela(q.suspeitos) : <div className="text-xs text-muted">Nenhum suspeito neste mês. Se conhece um fornecedor de uso e consumo, marque abaixo.</div>}
      {q.escondidos > 0 && <div className="mt-1 text-xs text-muted">Mais {q.escondidos} com sinal mais fraco aparecem depois que você decidir estes.</div>}
      {q.credito.length > 0 && (
        <div className="mt-4">
          <div className="mb-1 flex flex-wrap items-center gap-3">
            <div className="text-sm font-semibold text-navy">Já em uso e consumo, mas com crédito de ICMS ({q.credito.length}): {br(q.credito.reduce((a, l) => a + l.icms, 0))}</div>
            {seguros.length > 0 && <button className="btn-ghost" onClick={() => decidir(seguros, 'uso_consumo')}>Marcar os {seguros.length} sem venda para tirar o crédito</button>}
          </div>
          <button className="text-xs font-semibold text-navy underline" onClick={() => setVerCredito(!verCredito)}>{verCredito ? 'Esconder' : 'Ver'} os itens{q.credito.length > seguros.length ? ` (${q.credito.length - seguros.length} aparecem em vendas: confira se não são revenda)` : ''}</button>
          {verCredito && <div className="mt-2">{tabela(q.credito)}</div>}
        </div>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
        <span className="text-muted">Fornecedor de uso e consumo:</span>
        <select className="input !w-72 text-xs" value={forn} onChange={(ev) => setForn(ev.target.value)}>
          <option value="">escolha o fornecedor</option>
          {q.fornecedores.filter((f) => f.acao !== 'uso').map((f) => <option key={f.doc} value={f.doc}>{f.nome}</option>)}
        </select>
        <button className="btn-ghost" disabled={!forn} onClick={() => { marcar(forn, 'fornecedor_uso'); setForn('') }}>Marcar</button>
        {marcados.filter((f) => !escolhas[`UCF#${f.doc}`]).map((f) => (
          <span key={f.doc} className="chip bg-navy-50 text-navy">{f.nome}: {f.acao === 'uso' ? 'uso e consumo' : 'não sugerir'}
            <button className="ml-1 underline" onClick={() => marcar(f.doc, 'fornecedor_limpar')}>tirar</button></span>
        ))}
        {naTela.map(([doc, acao]) => (
          <span key={doc} className="chip bg-amber-50 text-warn">{nomeF[doc] || doc}: {{ fornecedor_uso: 'uso e consumo', fornecedor_nao: 'não sugerir', fornecedor_limpar: 'sem marca' }[acao]} (falta aplicar)
            <button className="ml-1 underline" onClick={() => marcar(doc, null)}>cancelar</button></span>
        ))}
      </div>
      {q.fora_vendidos > 0 && <div className="mt-1 text-xs text-muted">{q.fora_vendidos} produto(s) dos fornecedores marcados ficaram fora porque aparecem em vendas.</div>}
      {q.decididos.length > 0 && (
        <div className="mt-3">
          <button className="text-xs font-semibold text-navy underline" onClick={() => setVerDecididos(!verDecididos)}>{verDecididos ? 'Esconder' : 'Ver'} os já decididos neste mês ({q.decididos.length})</button>
          {t.credito_tirado > 0 && <span className="ml-2 text-xs text-muted">Crédito de ICMS tirado: {br(t.credito_tirado)}.</span>}
          {(t.difal > 0 || t.interna > 0) && (
            <div className="mt-1 text-xs text-warn">Falta conferir fora desta tela (estimativa, o programa não lança):
              {t.difal > 0 && ` DIFAL de ${br(t.difal)} das compras de outro estado (RICMS/SC, art. 9º, § 7º).`}
              {t.interna > 0 && ` Diferença de ${br(t.interna)} das compras a 12% dentro de SC, porque os 12% não valem para uso e consumo (RICMS/SC, art. 26, §§ 5º e 6º).`}</div>
          )}
          {verDecididos && <div className="mt-2">{tabela(q.decididos)}</div>}
        </div>
      )}
      <div className="mt-3 flex items-center gap-3">
        <span className="text-xs text-muted">Só muda o SPED ICMS/IPI. Se o item gerou crédito de PIS/COFINS, ajuste também a EFD-Contribuições.</span>
        <button className="btn-gold ml-auto" disabled={rodando || (!qtd && !q.decididos.length)} onClick={aplicar}><Icon name="play" />Aplicar e validar de novo</button>
      </div>
    </div>
  )
}

const dataBr = (iso) => (iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}` : '')

// Cruzamento com a SEFAZ: compara o SPED corrigido com as notas importadas do mesmo mês e resolve as diferenças aqui
const cnpjBr = (d) => (d?.length === 14 ? d.replace(/(..)(...)(...)(....)(..)/, '$1.$2.$3/$4-$5') : d)

// Produtos da nota: os 3 primeiros, com o resto a um clique
function Produtos({ itens }) {
  const [tudo, setTudo] = useState(false)
  return (
    <div className="mt-0.5 text-muted">
      {(tudo ? itens : itens.slice(0, 3)).map((p, i) => (
        <div key={i}>{p.desc} <span className="num">{p.ncm ? `· NCM ${p.ncm} ` : ''}· CFOP {p.cfop} · {br(p.vl)}{p.icms ? ` · ICMS ${br(p.icms)}` : ''}</span></div>
      ))}
      {itens.length > 3 && <button className="underline" onClick={() => setTudo(!tudo)}>{tudo ? 'mostrar menos' : `ver os ${itens.length} produtos`}</button>}
    </div>
  )
}

// Mensagem para o cliente: as compras e, à parte, o equipamento (freezer, geladeira), que costuma vir emprestado (comodato)
const emComodato = (x) => x.itens?.length > 0 && x.itens.every((p) => /^[56]908$/.test(p.cfop))
const equipamento = (x) => emComodato(x) || (x.itens?.length > 0 && x.itens.every((p) => /^8418[1-6]/.test(p.ncm)))
function mensagemCliente(periodo, notas) {
  const linha = (x) => {
    const produtos = [...new Set((x.itens || []).map((p) => p.desc.trim()).filter(Boolean))]
    const lista = produtos.length ? `: ${produtos.slice(0, 3).join(', ')}${produtos.length > 3 ? ' e outros' : ''}` : ''
    return `- Nota ${x.numero}, de ${dataBr(x.data)}, ${x.nome || `CNPJ ${cnpjBr(x.doc)}`}, R$ ${br(x.vl)}${lista}`
  }
  const compras = notas.filter((x) => !equipamento(x))
  const bens = notas.filter(equipamento)
  const emprestados = bens.every(emComodato)
  const partes = [`Olá! Estamos fechando o ICMS de ${periodo}.`]
  if (compras.length) {
    const uma = compras.length === 1
    partes.push(`${uma ? 'Esta nota de compra não está lançada' : 'Estas notas de compra não estão lançadas'}. A mercadoria chegou? Em que dia?`,
      compras.map(linha).join('\n'))
  }
  if (bens.length) {
    partes.push(`${bens.length === 1 ? 'Esta nota é de equipamento' : 'Estas notas são de equipamento'}${emprestados ? ' emprestado (comodato)' : ''}. Chegou? Em que dia?${emprestados ? '' : ' Foi comprado ou é emprestado pelo fornecedor (comodato)?'}`,
      bens.map(linha).join('\n'))
  }
  partes.push('Se não reconhecer ou se tiver devolvido alguma, avise também.')
  return partes.join('\n\n')
}

// Decisões das notas da SEFAZ: as mesmas no quadro "ICMS do mês" e na "Conferência com a SEFAZ"
function decisoesSefaz(q, escolhas, setEscolhas) {
  const muda = (mudancas) => setEscolhas((x) => {
    const y = { ...x }
    Object.entries(mudancas).forEach(([ref, e]) => { if (e && e.acao) y[ref] = e; else delete y[ref] })
    return y
  })
  const opcoes = (tipo, x) => {
    if (tipo === 'fora') return x.sozinha
      ? [['', 'Deixar fora, como o programa decidiu'], ['lancar', x.espelho ? 'Lançar como saída (débito)' : 'Lançar neste mês']]
      : [[x.acao, 'Deixar fora do SPED'], ['', 'Rever: voltar para a lista']]
    if (tipo === 'invertidas') {
      const recusada = x.compra?.vl != null ? [['recusada', `Foi recusada: tirar esta e a nota ${x.compra.numero}`]] : []
      if (x.sozinha) return [['', 'Passou para saída (decidido pelo programa)'], ['manter', 'Desfazer: deixar como entrada'], ...recusada]
      return [['', 'Ainda não sei'], ['virar_saida', 'Sim, a compra teve crédito: passar para saída (débito)'], ...(recusada.length ? recusada : [['tirar', 'Não foi lançada: tirar esta do SPED']]), ['manter', 'Deixar como entrada']]
    }
    if (x.espelho && tipo !== 'lancadas') {
      return [['', 'Ainda não sei'], ['lancar', 'Sim, a compra teve crédito: lançar como saída (débito)'], ['nao_lancar', 'Não foi lançada: deixar fora'],
        ...(x.compra?.vl != null ? [['recusada', `Foi recusada: tirar também a nota ${x.compra.numero}`]] : [])]
    }
    if (tipo === 'lancadas') return [[escolhas[x.ref]?.acao === 'lancar' ? 'lancar' : '', 'Manter'], ['nao_lancar', 'Desfazer: tirar do SPED'], ['mes_seguinte', `É de ${q.proximo}: tirar deste SPED`]]
    if (tipo === 'acertadas') return [['', 'Manter como na SEFAZ'], ['manter', 'Desfazer: voltar ao que estava no SPED']]
    if ((tipo === 'credito' || tipo === 'menor' || tipo === 'proprias') && escolhas[x.ref]?.acao === 'manter') return [['manter', 'Manter o que estava no SPED'], ['', 'Igualar à nota da SEFAZ']]
    if (tipo === 'credito' && x.simples) return [['', 'Manter o crédito do Simples'], ['credito_nota', `Usar só o que a planilha mostra: crédito de ${br(x.icms_sefaz)}`]]
    if (tipo === 'credito') return [['', 'Ainda não sei'], ['credito_nota', `Baixar para o crédito da nota: ${br(x.icms_sefaz)}`], ['manter', 'Manter o que estava no SPED']]
    if (tipo === 'canceladas') return x.tirar ? [['', 'Ainda não sei'], ['tirar', 'Tirar do SPED']] : null
    if (tipo === 'proprias' || tipo === 'menor' || tipo === 'sem_sefaz' || tipo === 'outro_mes') return null
    return [['', x.auto ? 'Lançar neste mês' : 'Ainda não sei'], ...(x.auto ? [] : [['lancar', 'Lançar neste mês']]), ['mes_seguinte', `É de ${q.proximo}`], ['nao_lancar', 'Deixar fora do SPED']]
  }
  const valor = (tipo, x) => {
    const e = escolhas[x.ref]?.acao || ''
    if (x.compra?.chave && e && escolhas[`SEFAZ#${x.compra.chave}`]?.acao === 'tirar') return 'recusada'
    return e
  }
  const escolher = (tipo, x, acao) => {
    const m = {}
    const compra = x.compra?.vl != null && x.compra.chave ? `SEFAZ#${x.compra.chave}` : null
    if (compra) m[compra] = acao === 'recusada' ? { acao: 'tirar' } : null
    m[x.ref] = acao === 'recusada' ? { acao: tipo === 'invertidas' ? 'tirar' : 'nao_lancar' }
      : acao ? { acao, ...(acao === 'lancar' && x.oper === '0' ? { data: x.data > q.mes_ini ? x.data : q.mes_ini } : {}) } : null
    muda(m)
  }
  const cadastro = (x) => {
    const e = escolhas[x.ref] || { acao: 'lancar' }
    const campo = (k, rot, larg) => (
      <input className={`input !py-1 text-xs ${larg}`} placeholder={rot} value={e.part?.[k] || ''}
        onChange={(ev) => muda({ [x.ref]: { ...e, part: { ...(e.part || {}), [k]: ev.target.value } } })} />
    )
    return (
      <div className="mt-1 flex flex-wrap gap-1">
        {campo('nome', 'nome', '!w-56')}{campo('ie', 'inscrição estadual (se tiver)', '!w-44')}{campo('cod_mun', 'município (código IBGE, 7 dígitos)', '!w-56')}
        {campo('endereco', 'endereço', '!w-56')}{campo('numero', 'número', '!w-20')}{campo('bairro', 'bairro', '!w-36')}
      </div>
    )
  }
  return { muda, opcoes, valor, escolher, cadastro }
}

function DecisaoNota({ q, dec, tipo, x, escolhas }) {
  const ops = dec.opcoes(tipo, x), e = escolhas[x.ref] || {}
  return <>
    {ops && <select className="input text-xs" value={dec.valor(tipo, x)} onChange={(ev) => dec.escolher(tipo, x, ev.target.value)}>
      {ops.map(([v, rot]) => <option key={v} value={v}>{rot}</option>)}
    </select>}
    {tipo === 'lancadas' && x.oper === '0' && !x.espelho && !['nao_lancar', 'mes_seguinte'].includes(e.acao) && (
      <label className="mt-1 block text-muted">Entrada em
        <input type="date" className="input num ml-1 !w-36 !py-1 text-xs" min={x.data > q.mes_ini ? x.data : q.mes_ini} max={q.mes_fim} value={e.data || x.entrada || ''}
          onChange={(ev) => ev.target.value && dec.muda({ [x.ref]: { ...e, acao: 'lancar', data: ev.target.value } })} />
      </label>
    )}
    {tipo !== 'lancadas' && e.acao === 'lancar' && x.oper === '0' && (
      <label className="mt-1 block text-muted">Chegou em
        <input type="date" className="input num ml-1 !w-36 !py-1 text-xs" min={x.data > q.mes_ini ? x.data : q.mes_ini} max={q.mes_fim} value={e.data || ''}
          onChange={(ev) => dec.muda({ [x.ref]: { ...e, data: ev.target.value } })} />
      </label>
    )}
    {e.acao === 'lancar' && x.oper === '0' && (x.itens || []).some((i) => /^[56]908$/.test(i.cfop)) && (
      <label className="mt-1 block text-muted">CFOP do comodato (sem crédito)
        <select className="input ml-1 !w-52 !py-1 text-xs" value={e.cfop || ''} onChange={(ev) => dec.muda({ [x.ref]: { ...e, cfop: ev.target.value } })}>
          <option value="">x908, entrada em comodato</option><option value="949">x949, outras entradas</option>
        </select>
      </label>
    )}
  </>
}

function CruzamentoSefaz({ q, escolhas, setEscolhas, aplicar, rodando }) {
  const [abertos, setAbertos] = useState({ faltando: true, invertidas: true, mes_anterior: true, canceladas: true, proprias: true })
  const [resolvidas, setResolvidas] = useState(false)
  const [copiado, setCopiado] = useState(false)
  if (!q) return null
  if (q.sem_notas) {
    return <Aviso>Para o programa conferir este SPED com a SEFAZ, importe as planilhas do DF-e ou os XMLs de {q.periodo} em Importar arquivos e valide de novo.</Aviso>
  }
  const dec = decisoesSefaz(q, escolhas, setEscolhas)
  const tabela = (tipo, lista) => (
    <TabelaRolavel>
      <table className="w-full min-w-[900px] text-xs">
        <thead><tr className="bg-navy-50 text-left text-muted"><th className="px-3 py-1.5">Nota</th><th className="pr-3 text-right">Valor</th><th className="pr-3 text-right">ICMS</th><th>Situação</th><th>Decisão</th></tr></thead>
        <tbody>{lista.map((x) => {
          return (
            <tr key={x.ref} className="border-t border-line align-top">
              <td className="px-3 py-1.5"><div className="num font-semibold">{x.numero}{x.data ? ` · ${dataBr(x.data)}` : ''}</div>
                <div className="text-muted">{x.modelo === '65' ? 'NFC-e' : 'NF-e'} · {x.espelho || tipo === 'invertidas' ? 'emitida pelo fornecedor' : x.oper === '1' ? 'saída' : 'entrada'}{x.nome || x.doc ? ` · ${x.nome || cnpjBr(x.doc)}` : ''}</div>
                {!x.nome && x.doc?.length === 14 && <a className="text-navy underline" target="_blank" rel="noreferrer" href={`https://solucoes.receita.fazenda.gov.br/Servicos/cnpjreva/Cnpjreva_Solicitacao.asp?cnpj=${x.doc}`}>ver o nome na Receita</a>}
                {x.itens?.length > 0 && <Produtos itens={x.itens} />}</td>
              <td className="num whitespace-nowrap py-1.5 pr-3 text-right">{x.vl != null ? br(x.vl) : ''}</td>
              <td className="num whitespace-nowrap py-1.5 pr-3 text-right">{x.icms != null ? br(x.icms) : ''}</td>
              <td className="max-w-[420px] py-1.5 pr-3 text-muted">
                {x.motivo}
                {tipo === 'acertadas' && (x.tipo === 'cancelada' ? 'Cancelada na SEFAZ: ficou como cancelada no SPED, sem valores.' : x.tipo === 'dobro' ? `Lançada em dobro: a mesma chave já está no SPED assinado de ${x.depois}. Saiu deste mês (estava com ${x.antes}).` : x.tipo === 'tirada' ? 'O fornecedor cancelou a nota na SEFAZ: saiu do SPED, sem crédito.' : `Estava com ${x.antes}. Ficou com ${x.depois}, como na nota autorizada.`)}
                {(tipo === 'credito' || tipo === 'proprias' || tipo === 'menor') && ` ICMS na SEFAZ: ${br(x.icms_sefaz)}. Diferença no SPED: ${br(x.dif_icms)}${tipo === 'proprias' ? `; no valor: ${br(x.dif_vl)}` : ''}.`}
                {x.erro && <div className="mt-0.5 font-semibold text-bad">Não foi lançada: {x.erro.motivo}</div>}
                {x.erro?.falta_part && dec.cadastro(x)}
              </td>
              <td className="py-1.5 pr-3">
                <DecisaoNota q={q} dec={dec} tipo={tipo} x={x} escolhas={escolhas} />
              </td>
            </tr>
          )
        })}</tbody>
      </table>
    </TabelaRolavel>
  )
  const depende = (x) => !x.acao && !x.sozinha
  const nDecidir = [
    ['faltando', 'Na SEFAZ e fora do SPED', 'Entrada só vai neste mês se a mercadoria chegou nele.', q.faltando],
    ['mes_anterior', 'Emitidas no mês anterior, prováveis entradas deste mês', '', q.mes_anterior],
    ['invertidas', 'Nota do fornecedor que desfaz uma venda, lançada como entrada', '', q.invertidas.filter(depende)],
    ['canceladas', 'Situação de cancelamento diferente da SEFAZ', '', q.canceladas.filter(depende)],
    ['proprias', 'Notas próprias ainda diferentes da SEFAZ', 'O programa não mexeu: os itens foram corrigidos na tela ou a nota não permite.', q.proprias.filter(depende)],
  ].filter((k) => k[3].length)
  const nResolvidas = [
    ['acertadas', 'Igualadas à nota autorizada ou tiradas por estarem em dobro', '', q.acertadas],
    ['invertidas_ok', 'Notas do fornecedor que desfazem uma compra', 'As que vão como saída levam a situação 08. O PVA mostra a advertência "Documento fiscal emitido por terceiros", que é esperada e não impede a transmissão.', q.invertidas.filter((x) => !depende(x))],
    ['lancadas_ok', 'Lançadas neste SPED', '', q.lancadas.filter((x) => !x.anterior)],
    ['fora', 'Ficam fora do SPED', '', q.fora],
    ['mes_seguinte', `Prováveis notas de ${q.proximo}`, 'Não precisa procurar agora: o programa confere sozinho quando o SPED desse mês for importado ou validado.', q.mes_seguinte],
    ['outro_mes', 'Já lançadas em outro mês', '', q.outro_mes],
    ['menor', 'Crédito de ICMS menor que o destacado', 'O programa iguala o crédito ao destacado. Estas ficaram de fora, com o motivo.', q.menor],
    ['canceladas_ok', 'Cancelamento, já decididas', '', q.canceladas.filter((x) => !depende(x))],
    ['proprias_ok', 'Notas próprias mantidas como no SPED', '', q.proprias.filter((x) => !depende(x))],
    ['sem_sefaz', 'No SPED e fora das planilhas da SEFAZ', '', q.sem_sefaz],
  ].filter((k) => k[3].length)
  const grupo = ([k, titulo, ajuda, lista]) => {
    const tipo = k.replace('_ok', ''), total = k === tipo && !['invertidas', 'canceladas', 'proprias', 'lancadas'].includes(k) ? q.contagem[k] : lista.length
    return (
      <div key={k}>
        <button className="text-left text-sm font-semibold text-navy" onClick={() => setAbertos({ ...abertos, [k]: !abertos[k] })}>
          {abertos[k] ? '▾' : '▸'} {titulo} ({total})</button>
        {abertos[k] && <div className="mt-1">
          {ajuda && <div className="mb-1 text-xs text-muted">{ajuda}</div>}
          {tabela(tipo, lista)}
          {total > lista.length && <div className="mt-1 text-xs text-muted">Mostrando {lista.length}; a lista continua depois que estas forem resolvidas.</div>}
        </div>}
      </div>
    )
  }
  const doCliente = [...q.faltando, ...q.mes_anterior].filter((x) => x.oper === '0' && x.emit === '1' && !x.espelho && !x.acao)
  const mensagem = mensagemCliente(q.periodo, doCliente)
  const copiar = async () => {
    try { await navigator.clipboard.writeText(mensagem) } catch {
      const t = document.createElement('textarea')
      t.value = mensagem; document.body.appendChild(t); t.select(); document.execCommand('copy'); t.remove()
    }
    setCopiado(true); setTimeout(() => setCopiado(false), 2500)
  }
  const sinal = (v) => `${v > 0 ? '+' : ''}${br(v)}`
  const celula = (v, chave) => <td className="num py-1 text-right">{chave === 'n' ? v.n : br(v[chave])}</td>
  return (
    <div className="rounded-xl border border-line bg-white p-4">
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <div className="font-semibold text-navy">Conferência com a SEFAZ ({q.periodo})</div>
        <span className="chip bg-green-50 text-ok">{q.resolvidas} resolvida(s) sozinha(s)</span>
        <span className={`chip ${q.pendentes ? 'bg-amber-50 text-warn' : 'bg-green-50 text-ok'}`}>{q.pendentes ? `${q.pendentes} depende(m) de você` : 'nada depende de você'}</span>
      </div>
      <div className="mb-3 text-xs text-muted">Compara o SPED corrigido com as notas importadas da SEFAZ. As notas emitidas pela empresa são lançadas ou igualadas sozinhas, porque vale a nota autorizada; as compras que faltam dependem de a mercadoria ter chegado. O crédito das compras segue o ICMS destacado, menos em uso e consumo, ativo e ST.</div>
      <TabelaRolavel>
        <table className="w-full min-w-[760px] text-xs">
          <thead><tr className="bg-navy-50 text-left text-muted"><th className="px-3 py-1.5">Notas</th><th className="text-right">SEFAZ</th><th className="text-right">SPED</th><th className="text-right">Valor SEFAZ</th><th className="text-right">Valor SPED</th><th className="text-right">ICMS SEFAZ</th><th className="text-right">ICMS SPED</th><th className="text-right">Diferença do ICMS</th><th className="pl-3">Situação</th></tr></thead>
          <tbody>{q.totais.map((t) => (<Fragment key={t.oper + t.modelo}>
            <tr className="border-t border-line">
              <td className="px-3 py-1 font-semibold">{t.modelo} · {t.oper === '1' ? 'saídas' : 'entradas'}</td>
              {celula(t.sefaz, 'n')}{celula(t.sped, 'n')}{celula(t.sefaz, 'vl')}{celula(t.sped, 'vl')}{celula(t.sefaz, 'icms')}{celula(t.sped, 'icms')}{celula(t.dif, 'icms')}
              <td className="pl-3">{!t.tem_sefaz ? <span className="text-muted">sem notas da SEFAZ</span>
                : t.bate ? <span className="chip bg-green-50 text-ok">Bate</span>
                  : t.explicada ? <span className="chip bg-green-50 text-ok">Diferença explicada</span>
                    : <span className="chip bg-amber-50 text-warn">Veja a conta</span>}</td>
            </tr>
            {!t.bate && t.tem_sefaz && t.conta.map((c) => (
              <tr key={c.motivo} className="text-muted">
                <td className="px-3 pb-1 pl-6" colSpan={3}>{c.notas} {c.texto}</td><td />
                <td className="num pb-1 text-right">{sinal(c.vl)}</td><td /><td />
                <td className="num pb-1 text-right">{sinal(c.icms)}</td><td className="pb-1 pl-3">{c.ok ? 'explicado' : ''}</td>
              </tr>
            ))}
          </Fragment>))}</tbody>
        </table>
      </TabelaRolavel>
      {q.efeitos.length > 0 && (
        <div className="mt-3 rounded-lg bg-navy-50 px-3 py-2 text-xs">
          <div className="font-semibold text-navy">O que este quadro mudou no ICMS a recolher: {sinal(q.efeitos.reduce((s, e) => s + e.debito - e.credito, 0))}</div>
          {q.efeitos.map((e) => <div key={e.motivo} className="text-muted">{e.motivo} ({e.n} nota(s)): <span className="num">{sinal(e.debito - e.credito)}</span></div>)}
        </div>
      )}
      {q.anterior && <div className="mt-3 rounded-lg bg-navy-50 px-3 py-2 text-xs">
        {!q.anterior.assinado ? <div><b>Compras de {q.anterior.mes}:</b> importe o SPED de {q.anterior.mes} assinado (o que foi entregue) em Importar arquivos. Sem ele o programa não sabe quais compras de {q.anterior.mes} ficaram para trás e não lança nenhuma sozinho.</div>
          : !q.anterior.compras ? <div><b>Compras de {q.anterior.mes}:</b> importe também a planilha de itens das NF-e de {q.anterior.mes}. O programa lança sozinho neste mês a compra que não está no SPED entregue de {q.anterior.mes}.</div>
            : <div><b>Compras de {q.anterior.mes}:</b> {q.anterior.n === 0 ? `das ${q.anterior.compras} nota(s) de ${q.anterior.mes} importadas da SEFAZ, nenhuma precisou entrar neste mês.`
              : <>{q.anterior.n} nota(s) não estavam no SPED entregue de {q.anterior.mes} e entraram neste mês, no valor de <span className="num">{br(q.anterior.vl)}</span>, com <b className="num">{br(q.anterior.icms)}</b> de crédito.</>} <span className="text-muted">Conferidas {q.anterior.compras} compra(s) de {q.anterior.mes}; se faltar alguma, importe a planilha de itens das NF-e desse mês.</span></div>}
        {q.anterior.n > 0 && grupo(['lancadas', 'Ver as notas, mudar a data de entrada ou desfazer', '', q.lancadas.filter((x) => x.anterior)])}
      </div>}
      {nDecidir.length > 0 && <div className="mt-4 border-t border-line pt-3">
        <div className="mb-2 flex flex-wrap items-center gap-3">
          <div className="font-semibold text-navy">Depende de você</div>
          {doCliente.length > 0 && <button className="btn-ghost ml-auto" onClick={copiar}>{copiado ? 'Mensagem copiada' : 'Copiar mensagem para o cliente'}</button>}
        </div>
        <div className="space-y-2">{nDecidir.map(grupo)}</div>
      </div>}
      {q.credito.length > 0 && (
        <div className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs">
          <div>Aviso: em {q.contagem.credito} nota(s) o crédito do SPED passa do ICMS da nota em <span className="num font-semibold">{br(q.credito_dif)}</span>, e a planilha não basta para o programa baixar sozinho. Nada mudou nelas.</div>
          {grupo(['credito', 'Ver as notas', '', q.credito])}
        </div>
      )}
      {nResolvidas.length > 0 && <div className="mt-3 border-t border-line pt-3">
        <button className="text-left font-semibold text-navy" onClick={() => setResolvidas(!resolvidas)}>{resolvidas ? '▾' : '▸'} Já resolvidas e para consulta</button>
        <div className="text-xs text-muted">Não precisa conferir uma a uma. Cada decisão do programa pode ser desfeita aqui.</div>
        {resolvidas && <div className="mt-2 space-y-2">{nResolvidas.map(grupo)}</div>}
      </div>}
      <div className="mt-3 flex items-center gap-3">
        <span className="text-xs text-muted">As decisões ficam guardadas para este CNPJ e mês e não desfazem os outros ajustes.</span>
        <button className="btn-gold ml-auto" disabled={rodando} onClick={aplicar}><Icon name="play" />Aplicar e validar de novo</button>
      </div>
    </div>
  )
}

// Itens das compras comparados com a nota da SEFAZ. O produto do cliente fica; trocar pelo da nota é escolha, de uma nota ou de várias
function ItensDaSefaz({ q, escolhas, setEscolhas, aplicar, rodando }) {
  const [aberto, setAberto] = useState('')
  const [todas, setTodas] = useState(false)
  const [marcadas, setMarcadas] = useState([])
  if (!q || (!q.conferidas && !q.sem_itens.length)) return null
  const usar = (n) => escolhas[n.ref]?.acao === 'usar_sefaz'
  const mudadas = q.notas.filter((n) => usar(n) !== !!n.trocada)
  const lista = todas ? q.notas : q.notas.slice(0, 20)
  const refs = q.notas.map((n) => n.ref)
  const sel = marcadas.filter((k) => refs.includes(k))
  const marca = (k) => setMarcadas(sel.includes(k) ? sel.filter((x) => x !== k) : [...sel, k])
  const troca = (quais, daNota) => {
    setEscolhas((x) => {
      const y = { ...x }
      quais.forEach((k) => { if (daNota) y[k] = { acao: 'usar_sefaz' }; else delete y[k] })
      return y
    })
    setMarcadas([])
  }
  const lado = (cod, desc, ncm) => <>{desc || 'sem cadastro'}<div className="num text-muted">{[cod, ncm && `NCM ${ncm}`].filter(Boolean).join(' · ')}</div></>
  const outros = (x) => [x.qtd && `quantidade ${x.qtd[0]} → ${x.qtd[1]}`, x.valor && `valor ${x.valor[0]} → ${x.valor[1]} (corrigido)`, x.un && `unidade ${x.un[0]} → ${x.un[1]}`].filter(Boolean).join('; ')
  const semNota = (rot, l) => l.length > 0 && (
    <div className="mt-3 border-t border-line pt-2">
      <button className="text-left font-semibold text-navy" onClick={() => setAberto(aberto === rot ? '' : rot)}>{aberto === rot ? '▾' : '▸'} {rot} ({l.length})</button>
      {aberto === rot && <div className="mt-1 columns-1 gap-6 md:columns-2">{l.map((x) => <div key={x.chave || x.numero}><span className="num font-semibold">{x.numero}</span> · {dataBr(x.data)} · {x.nome} · <span className="num">{br(x.vl)}</span></div>)}</div>}
    </div>
  )
  return (
    <div className="rounded-xl border border-line bg-white p-4 text-xs">
      <div className="mb-1 text-base font-semibold text-navy">Itens das compras: SPED x SEFAZ</div>
      <div className="mb-2 text-muted">{q.conferidas} nota(s) conferidas item a item. O produto do cliente fica como está no SPED. Diferenças encontradas: {q.produto.itens} item(ns) que parecem ser outro produto ({q.produto.notas} notas),
        {' '}{q.ncm.itens} com outro NCM ({q.ncm.notas} notas) e {q.qtd.itens} com outra quantidade. {q.valor.itens > 0 && `O valor de ${q.valor.itens} item(ns) foi corrigido para o da nota. `}
        A lista para o cliente corrigir no sistema dele está no Excel, na aba "Produtos para o cliente".</div>
      {q.sem_gtin && q.conferidas > 0 && <div className="mb-2 rounded-lg bg-amber-50 px-3 py-2"><b>Falta o código de barras.</b> A planilha de itens das NF-e foi importada numa versão antiga, que não guardava o código de barras. Importe a mesma planilha de novo e clique em "Validar de novo": o programa acerta melhor quando o produto é o mesmo com outro nome.</div>}
      {q.notas.length > 0 && <div className="mb-2 flex flex-wrap items-center gap-3 rounded-lg bg-navy-50 px-3 py-2">
        <label className="flex items-center gap-2 font-semibold"><input type="checkbox" className="accent-navy" checked={sel.length === refs.length} onChange={() => setMarcadas(sel.length === refs.length ? [] : refs)} />Selecionar todas ({refs.length})</label>
        <span className="text-muted">{sel.length} selecionada(s)</span>
        <button className="btn-ghost ml-auto" disabled={!sel.length} onClick={() => troca(sel, false)}>Manter o produto do cliente</button>
        <button className="btn-ghost" disabled={!sel.length} onClick={() => troca(sel, true)}>Usar o item da nota</button>
      </div>}
      {lista.length > 0 && <TabelaRolavel>
        <table className="w-full min-w-[900px]">
          <thead><tr className="bg-navy-50 text-left text-muted"><th className="w-8 px-3 py-1.5" /><th>Nota</th><th>Itens diferentes</th><th>No SPED</th></tr></thead>
          <tbody>{lista.map((n) => (<Fragment key={n.ref}>
            <tr className="border-t border-line">
              <td className="px-3 py-1.5"><input type="checkbox" className="accent-navy" aria-label={`Selecionar a nota ${n.numero}`} checked={sel.includes(n.ref)} onChange={() => marca(n.ref)} /></td>
              <td><span className="num font-semibold">{n.numero}</span> · {dataBr(n.data)} · {n.nome}</td>
              <td>{n.itens.length > 0 ? <button className="font-semibold text-navy underline" onClick={() => setAberto(aberto === n.ref ? '' : n.ref)}>{aberto === n.ref ? 'Fechar' : `Ver ${n.itens.length} item(ns)`}</button> : 'só a descrição'}</td>
              <td className="pr-3"><select className="input !w-64 text-xs" value={usar(n) ? 'usar_sefaz' : ''} onChange={(ev) => troca([n.ref], ev.target.value === 'usar_sefaz')}>
                <option value="">Produto do cliente</option><option value="usar_sefaz">Item como na nota da SEFAZ</option></select></td>
            </tr>
            {aberto === n.ref && <tr><td colSpan={4} className="px-3 pb-2">
              <table className="w-full"><thead><tr className="text-left text-muted"><th className="py-1">Item</th><th>No SPED do cliente</th><th>Na nota da SEFAZ</th><th>Também é diferente</th><th className="text-right">Valor</th></tr></thead>
                <tbody>{n.itens.map((x) => (
                  <tr key={x.item} className="border-t border-line align-top"><td className="num py-1">{x.item}</td><td className="pr-3">{lado(x.cod_sped, x.descr, x.ncm)}</td>
                    <td className="pr-3">{lado(x.xcod, x.xdescr, x.xncm)}</td><td className="pr-3 text-muted">{outros(x)}</td><td className="num text-right">{br(x.vl)}</td></tr>
                ))}</tbody></table>
            </td></tr>}
          </Fragment>))}</tbody>
        </table>
      </TabelaRolavel>}
      {q.notas.length > 20 && <button className="mt-2 font-semibold text-navy underline" onClick={() => setTodas(!todas)}>{todas ? 'Mostrar só as primeiras' : `Mostrar todas as ${q.notas.length} notas`}</button>}
      {semNota('Compras sem os itens da SEFAZ, não conferidas', q.sem_itens)}
      {semNota('Notas com quantidade de itens diferente da SEFAZ, não conferidas', q.sem_par)}
      {mudadas.length > 0 && <div className="mt-3 flex items-center"><span className="font-semibold">{mudadas.length} nota(s) para mudar</span><button className="btn-gold ml-auto" disabled={rodando} onClick={aplicar}><Icon name="play" />Aplicar e validar de novo</button></div>}
    </div>
  )
}

// Compras com ST que vieram com crédito: o programa tira sozinho e a tela permite desfazer
function CreditoSt({ q, escolhas, setEscolhas, aplicar, rodando }) {
  if (!q || (!q.itens && !q.troca_itens && q.acao !== 'manter')) return null
  const atual = q.acao === 'manter' ? 'manter' : 'tirar'
  const acao = escolhas[q.ref]?.acao || atual
  const mudou = acao !== atual
  const desfeito = q.acao === 'manter'
  return (
    <div className="rounded-xl border border-line bg-white p-4">
      <div className="mb-1 font-semibold text-navy">Crédito de ICMS em compras com ST</div>
      <div className="mb-2 space-y-1 text-xs text-muted">
        <div>O RICMS/SC, art. 34, II, não dá crédito nessas compras. Só cabe desfazer nas exceções do Anexo 3, art. 23-A: matéria-prima de indústria ou produção agropecuária, exportação, ativo permanente, transporte interestadual ou intermunicipal, refeição de bar ou restaurante com saída tributada, e estoque de mercadoria excluída da ST. Em furto, roubo, extravio ou deterioração, o crédito é só do ICMS retido por ST (§ 2º; ver o art. 180 do Anexo 5).</div>
        {q.itens > 0 && <div>{q.itens} item(ns) de {q.notas} nota(s), <b>{br(q.icms)}</b> de crédito {desfeito ? 'mantido por decisão sua' : 'que o programa tirou sozinho'}: CFOP 1.403 e outros com CST de ST (bonificação, compra de outro estado).</div>}
        {q.troca_itens > 0 && <div>{q.troca_itens} item(ns) estavam em 1.403, mas vieram sem ST e são vendidos com débito: {desfeito ? 'ficaram em 1.403 por decisão sua' : 'passaram para 1.102'}, com o crédito de {br(q.troca_icms)}.</div>}
        <div>A resposta vale para todas as notas e para os próximos meses desta empresa.</div>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <select className="input !w-96 text-xs" value={acao} onChange={(ev) => setEscolhas((x) => ({ ...x, [q.ref]: { acao: ev.target.value } }))}>
          <option value="tirar">Sem crédito (como o programa fez)</option>
          <option value="manter">Desfazer: deixar o crédito como veio</option>
        </select>
        <button className="btn-gold ml-auto" disabled={rodando || !mudou} onClick={aplicar}><Icon name="play" />Aplicar e validar de novo</button>
      </div>
    </div>
  )
}

// Crédito de compra que o programa tira ou reduz sozinho, com desfazer: farinha, feijão e arroz isentos na venda a
// consumidor final, e compra sem redução de produto da cesta básica vendido a 7%
const CREDITO_ISENTO = {
  titulo: 'Crédito de ICMS em farinha, feijão e arroz isentos', feito: 'Sem crédito (como o programa fez)',
  lei: 'A venda desses produtos a consumidor final é isenta (RICMS/SC, Anexo 2, art. 1º, XXXVI e XXXVII), e a compra para essa revenda não dá crédito (art. 35, II). Desfaça se a mercadoria foi usada em produto com saída tributada, como pão.',
}
const CREDITO_PROPORCIONAL = {
  titulo: 'Crédito proporcional nas compras vendidas a 7%', feito: 'Crédito proporcional (como o programa fez)',
  lei: 'A empresa vende estes produtos com a base reduzida da cesta básica (RICMS/SC, Anexo 2, art. 11-A). O crédito é proporcional à redução (Lei 10.297/96, art. 23, e RICMS/SC, art. 30): fica 58,333% do destacado, também na compra que já veio a 7%. Se a SEF responder que essa compra não reduz de novo, desfaça aqui.',
}
function CreditoAutomatico({ q, texto, escolhas, setEscolhas, aplicar, rodando }) {
  if (!q || (!q.itens && q.acao !== 'manter')) return null
  const atual = q.acao === 'manter' ? 'manter' : 'tirar'
  const acao = escolhas[q.ref]?.acao || atual
  return (
    <div className="rounded-xl border border-line bg-white p-4">
      <div className="mb-1 font-semibold text-navy">{texto.titulo}</div>
      <div className="mb-2 space-y-1 text-xs text-muted">
        <div>{texto.lei}</div>
        {atual === 'manter'
          ? <div>O crédito dessas compras foi mantido por decisão sua.</div>
          : <div>{q.itens} item(ns) de {q.notas.length} nota(s), <b>{br(q.icms)}</b> de crédito que o programa tirou sozinho. Notas: {q.notas.join(', ')}.</div>}
        <div>A resposta vale para todas as notas e para os próximos meses desta empresa.</div>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <select className="input !w-96 text-xs" value={acao} onChange={(ev) => setEscolhas((x) => ({ ...x, [q.ref]: { acao: ev.target.value } }))}>
          <option value="tirar">{texto.feito}</option>
          <option value="manter">Desfazer: deixar o crédito como veio</option>
        </select>
        <button className="btn-gold ml-auto" disabled={rodando || acao === atual} onClick={aplicar}><Icon name="play" />Aplicar e validar de novo</button>
      </div>
    </div>
  )
}

// Validar SPED: pré-validação da EFD ICMS/IPI pelas regras do Guia Prático e correção automática
// O trabalho em andamento também volta depois de recarregar a página (F5 ou atualização do programa), nesta aba do navegador
const TRABALHO = 'validar-sped'
function trabalhoSalvo() {
  try { return JSON.parse(sessionStorage.getItem(TRABALHO)) } catch { return null }
}

export default function ValidarSped() {
  const input = useRef(null)
  const [arquivo, setArquivo] = useState(null)     // { nome, file }; sem file = é o já validado
  const [lote, setLote] = useState(null)           // { id, nome } do arquivo validado, que fica no servidor
  const [job, setJob] = useState(null)
  const [res, setRes] = useState(null)
  const [erro, setErro] = useState(null)
  const [escolhas, setEscolhas] = useState({})
  const [rodando, setRodando] = useState(false)

  const rodar = async (pedir, nome, { depois, enviado } = {}) => {
    setErro(null); setRodando(true)
    try {
      const { job: j } = await pedir()
      const r = await aguardar(j, setJob)
      setRes(r); setLote({ id: r.lote, nome }); setEscolhas(depois || r.escolhas || {}); setArquivo((a) => (a?.file && a.file !== enviado ? a : { nome }))
    } catch (e) { setErro(e.message) } finally { setJob(null); setRodando(false) }
  }
  const revalidar = (l, esc, depois) => rodar(() => api.post(`/api/validar-sped/${l.id}/escolhas`, { escolhas: esc, corrigir: true }), l.nome, { depois })
  const aplicar = () => revalidar(lote, escolhas)

  const validar = () => {
    if (!arquivo.file) return aplicar()
    setRes(null); setLote(null); setEscolhas({})
    const fd = new FormData()
    fd.append('arquivo', arquivo.file)
    return rodar(() => api.upload('/api/validar-sped?corrigir=true', fd), arquivo.nome, { enviado: arquivo.file })
  }

  const excluir = () => {
    const pendentes = res && JSON.stringify(escolhas) !== JSON.stringify(res.escolhas || {})
    if (pendentes && !window.confirm('Há decisões que você ainda não aplicou. Excluir o arquivo da tela mesmo assim?')) return
    setArquivo(null); setLote(null); setRes(null); setErro(null); setEscolhas({})
  }

  const voltando = useRef(null)
  React.useEffect(() => {
    if (voltando.current) return
    voltando.current = trabalhoSalvo() || {}
    const { lote: l, aplicadas, escolhas: esc } = voltando.current
    if (!l) return
    setArquivo({ nome: l.nome }); setLote(l); setEscolhas(esc)
    revalidar(l, aplicadas, esc)                   // as decisões ainda não aplicadas voltam só marcadas
  }, [])
  React.useEffect(() => {
    if (lote && res) sessionStorage.setItem(TRABALHO, JSON.stringify({ lote, aplicadas: res.escolhas || {}, escolhas }))
    else if (!lote) sessionStorage.removeItem(TRABALHO)
  }, [lote, res, escolhas])
  const validado = lote && arquivo && !arquivo.file

  return (
    <>
      <Titulo sub="Confere a EFD ICMS/IPI pelas regras do Guia Prático (as mesmas que fazem o PVA recusar o arquivo) e corrige sozinho o que tem correção certa pela regra ou pelos XMLs importados">
        Validar SPED
      </Titulo>
      <div className="card mb-6 p-5">
        <div className="mb-3 text-sm text-muted">Escolha a EFD ICMS/IPI (.txt). O arquivo escolhido não muda: sai uma cópia corrigida e o relatório em Excel.</div>
        <div className="flex flex-wrap items-center gap-3">
          <button className="btn-ghost" disabled={rodando} onClick={() => input.current.click()}><Icon name="arquivo" />Escolher arquivo</button>
          <input ref={input} type="file" accept=".txt" className="hidden" onChange={(e) => { const f = e.target.files[0]; if (f) setArquivo({ nome: f.name, file: f }); e.target.value = '' }} />
          {arquivo && <span className="text-sm">{arquivo.nome}</span>}
          {arquivo && <button className="text-xs font-semibold text-bad underline disabled:opacity-50" disabled={rodando} onClick={excluir}>Excluir arquivo</button>}
          <button className="btn-gold ml-auto" disabled={!arquivo || rodando} onClick={validar}><Icon name="play" />{validado ? 'Validar de novo' : 'Validar e corrigir'}</button>
        </div>
        {validado && res && <div className="mt-2 text-xs text-muted">O arquivo fica aqui até você excluir, mesmo trocando de aba. Se importar planilha ou XML depois, clique em "Validar de novo": suas decisões continuam.</div>}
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
          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-white p-4">
            <div className="mr-auto text-sm text-muted">Faça os ajustes na tela e aplique quantas vezes precisar: nada é baixado até você pedir.
              Os ajustes ficam guardados para este CNPJ e mês, então dá para subir o original de novo sem refazer. No PVA, importe o <b>.txt</b>.</div>
            {res.sped && <button className="btn-gold" onClick={() => baixar(res.sped)}><Icon name="arquivo" />Baixar o SPED corrigido (.txt)</button>}
            {res.excel && <button className="btn-ghost" onClick={() => baixar(res.excel)}>Baixar o relatório (Excel)</button>}
          </div>
          <QuadroValidacao v={res} />
          {res.escolhas_lembradas > 0 && (
            <Aviso tipo="ok">{res.escolhas_lembradas} ajuste(s) feito(s) na tela numa validação anterior deste CNPJ e mês foram reaplicados
              (só nas notas que não mudaram). Eles aparecem marcados no quadro "Ajustar pela tela"; para desfazer, troque a escolha e aplique de novo.</Aviso>
          )}
          <QuadroApuracao a={res.apuracao} />
          <IcmsDoMes q={res.sefaz} efeitos={res.sefaz?.efeitos} lote={res.lote} escolhas={escolhas} setEscolhas={setEscolhas} aplicar={aplicar} rodando={rodando} />
          <CreditoSimples s={res.sefaz?.simples} escolhas={escolhas} setEscolhas={setEscolhas} aplicar={aplicar} rodando={rodando} />
          <AvaliacaoItens a={res.sefaz?.avaliacao} />
          <CruzamentoSefaz q={res.sefaz} escolhas={escolhas} setEscolhas={setEscolhas} aplicar={aplicar} rodando={rodando} />
          <ItensDaSefaz q={res.sefaz?.produtos} escolhas={escolhas} setEscolhas={setEscolhas} aplicar={aplicar} rodando={rodando} />
          <CreditoSt q={res.st_credito} escolhas={escolhas} setEscolhas={setEscolhas} aplicar={aplicar} rodando={rodando} />
          <CreditoAutomatico q={res.isento_credito} texto={CREDITO_ISENTO} escolhas={escolhas} setEscolhas={setEscolhas} aplicar={aplicar} rodando={rodando} />
          <CreditoAutomatico q={res.proporcional_credito} texto={CREDITO_PROPORCIONAL} escolhas={escolhas} setEscolhas={setEscolhas} aplicar={aplicar} rodando={rodando} />
          <CorrecoesManuais lote={res.lote} automaticos={res.automaticos} pendentes={res.pendentes} conferidos={res.conferidos} escolhas={escolhas} setEscolhas={setEscolhas} aplicar={aplicar} rodando={rodando} />
          <UsoConsumo q={res.uso_consumo} escolhas={escolhas} setEscolhas={setEscolhas} aplicar={aplicar} rodando={rodando} />
          <Informacoes conferidos={res.conferidos} />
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
