import { useEffect, useRef, useState } from 'react'
import { aguardar, api, brl, competencia } from '../api'
import { Aviso, Icon, Kpi, Progresso } from '../ui'

const dataBr = (d) => (d ? `${d.slice(8, 10)}/${d.slice(5, 7)}/${d.slice(0, 4)}` : '—')
const SITUACAO = {
  PRONTO: ['Pronto para pedir', 'bg-emerald-50 text-emerald-700'],
  ENVIADO: ['Pedido enviado', 'bg-navy-100 text-navy'],
  FALTA: ['Falta', 'bg-amber-50 text-warn'],
}
const numero = (t) => {
  const s = String(t ?? '').trim()
  if (!s) return null
  const n = Number(s.includes(',') ? s.replace(/\./g, '').replace(',', '.') : s)
  return Number.isFinite(n) ? n : NaN
}
const texto = (v) => (v == null ? '' : Number(v).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 }))

function Ficha({ f, salvar }) {
  const [aberta, setAberta] = useState(false)
  const inicial = () => ({ ...f.darf, principal: texto(f.darf.principal), multa: texto(f.darf.multa), juros: texto(f.darf.juros) })
  const [d, setD] = useState(inicial)
  const [erro, setErro] = useState(null)
  const [ok, setOk] = useState(false)
  const set = (k) => (e) => { setOk(false); setD({ ...d, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value }) }
  const [nome, cor] = SITUACAO[f.situacao]

  const gravar = async () => {
    const v = { principal: numero(d.principal), multa: numero(d.multa), juros: numero(d.juros) }
    if (Object.values(v).some(Number.isNaN)) { setErro('Confira os valores: use só números, como 1.234,56.'); return }
    setErro(null)
    try {
      await salvar({
        periodo: f.periodo, tributo: f.tributo, ...v, data_pagto: d.data_pagto || null, num_darf: d.num_darf || null,
        efd_retificada: !!d.efd_retificada, dctf_retificada: !!d.dctf_retificada, num_perdcomp: d.num_perdcomp || null,
      })
      setOk(true)
    } catch (e) { setErro(e.message) }
  }
  const campo = (k, rotulo, extra = {}) => (
    <label className="text-xs text-muted">{rotulo}
      <input className="input mt-1 w-full" value={d[k] || ''} onChange={set(k)} {...extra} />
    </label>
  )
  return (
    <>
      <tr className="cursor-pointer hover:bg-navy-50/60" onClick={() => setAberta(!aberta)}>
        <td className="td num font-medium">{competencia(f.periodo)}</td>
        <td className="td">{f.tributo}<div className="text-xs text-muted">{f.codigo_receita ? `código ${f.codigo_receita}` : 'código: ver DARF'}</div></td>
        <td className="td num text-right">{brl(f.bruto)}</td>
        <td className="td num text-right text-bad">{f.desconto > 0 ? brl(0 - f.desconto) : '—'}</td>
        <td className="td num text-right font-semibold text-navy">{brl(f.valor_pedido)}</td>
        <td className={`td num ${f.dias_prazo < 0 ? 'text-bad' : f.prazo_perto ? 'text-warn' : ''}`}>{dataBr(f.prazo_final)}{f.pago_em_estimado && <div className="text-xs text-muted">estimado</div>}</td>
        <td className="td"><span className={`chip ${cor}`}>{f.situacao === 'FALTA' ? `Faltam ${f.falta.length}` : nome}</span></td>
        <td className="td text-right"><button type="button" className="font-semibold text-navy underline" aria-expanded={aberta}>{aberta ? 'Fechar' : 'Preencher'}</button></td>
      </tr>
      {aberta && (
        <tr><td className="border-b border-line bg-navy-50/40 p-4" colSpan={8}>
          {f.falta.length > 0 && <ul className="mb-3 list-disc pl-5 text-sm text-warn">{f.falta.map((x) => <li key={x}>{x}</li>)}</ul>}
          <div className="grid gap-3 md:grid-cols-5">
            {campo('data_pagto', 'Data do pagamento do DARF', { type: 'date' })}
            {campo('principal', 'Principal pago', { inputMode: 'decimal', placeholder: '0,00' })}
            {campo('multa', 'Multa paga', { inputMode: 'decimal', placeholder: '0,00' })}
            {campo('juros', 'Juros pagos', { inputMode: 'decimal', placeholder: '0,00' })}
            {campo('num_darf', 'Número do DARF')}
          </div>
          <div className="mt-3 flex flex-wrap items-end gap-x-6 gap-y-3 text-sm">
            <label className="flex items-center gap-2"><input type="checkbox" className="h-4 w-4 accent-navy" checked={!!d.efd_retificada} onChange={set('efd_retificada')} />EFD-Contribuições retificada</label>
            <label className="flex items-center gap-2"><input type="checkbox" className="h-4 w-4 accent-navy" checked={!!d.dctf_retificada} onChange={set('dctf_retificada')} />{f.declaracao} retificada</label>
            <div className="w-64">{campo('num_perdcomp', 'Nº do PER/DCOMP (depois de enviar)')}</div>
            <button className="btn-primary" onClick={gravar}>Salvar</button>
            {ok && <span className="text-ok">Salvo.</span>}
          </div>
          {f.valor_certo != null && <p className="mt-3 text-xs text-muted">Devido na EFD original: {brl(f.recolhido)}. Valor certo do mês, para a declaração retificadora: <b>{brl(f.valor_certo)}</b>.</p>}
          {f.acrescimos > 0 && <p className="mt-1 text-xs text-muted">O pedido inclui {brl(f.acrescimos)} de multa e juros, na proporção do que foi pago a mais.</p>}
          {erro && <div className="mt-3"><Aviso tipo="erro">{erro}</Aviso></div>}
        </td></tr>
      )}
    </>
  )
}

export default function ProvasPerdcomp({ id, baixar }) {
  const [d, setD] = useState(null)
  const [erro, setErro] = useState(null)
  const [job, setJob] = useState(null)
  const [pacote, setPacote] = useState(null)
  const [lista, setLista] = useState(null)
  const [lendo, setLendo] = useState(false)
  const input = useRef(null)
  useEffect(() => { api.get(`/api/analises/${id}/perdcomp`).then(setD).catch((e) => setErro(e.message)) }, [id])

  const salvar = async (corpo) => { setD(await api.post(`/api/analises/${id}/perdcomp/darf`, corpo)); setPacote(null) }
  const lerLista = async (files) => {
    if (!files.length) return
    setErro(null); setLista(null); setLendo(true)
    const fd = new FormData()
    for (const f of files) fd.append('files', f)
    try {
      const r = await api.upload(`/api/analises/${id}/perdcomp/pagamentos`, fd)
      setD(r.fichas); setLista(r); setPacote(null)
    } catch (e) { setErro(e.message) } finally { setLendo(false) }
  }
  const gerar = async () => {
    setErro(null); setPacote(null); setJob({ etapa: 'Começando', progresso: 0 })
    try {
      const { job: j } = await api.post(`/api/analises/${id}/perdcomp/pacote`)
      const r = await aguardar(j, setJob)
      baixar(r); setPacote(r)
    } catch (e) { setErro(e.message) } finally { setJob(null) }
  }

  if (erro && !d) return <Aviso tipo="erro">{erro}</Aviso>
  if (!d) return <div className="card p-6 text-sm text-muted">Montando os pedidos...</div>
  if (!d.fichas.length && !d.vendas_fora.length) return <Aviso tipo="info">Não há PIS/COFINS pago a mais para pedir de volta nesta análise.</Aviso>
  return (
    <div className="space-y-4">
      <div className="grid gap-3 md:grid-cols-4">
        <Kpi rotulo="Valor dos pedidos" valor={brl(d.total_pedido)} detalhe="Valor original. A Receita soma a Selic" destaque />
        <Kpi rotulo="Pedidos a fazer" valor={String(d.fichas.length)} detalhe="Um para cada DARF" />
        <Kpi rotulo="Prontos para pedir" valor={String(d.prontos)} detalhe="Nada faltando" />
        <Kpi rotulo="Já enviados" valor={String(d.enviados)} detalhe="Com nº do PER/DCOMP" />
      </div>
      <div className="card flex flex-wrap items-center gap-4 p-5">
        <div className="min-w-[260px] flex-1 text-sm">
          <div className="font-semibold text-navy">DARFs pagos</div>
          <p className="mt-1 text-muted">No e-CAC, em Consulta Comprovante de Pagamento, baixe o PDF da lista de pagamentos de PIS (6912) e de COFINS (5856) e envie aqui os dois juntos. O programa preenche a data, o valor e o número de todos os meses.</p>
        </div>
        <button className="btn-ghost" disabled={lendo} onClick={() => input.current.click()}>{lendo ? 'Lendo...' : 'Enviar lista do e-CAC (PDF)'}</button>
        <input ref={input} type="file" multiple accept=".pdf" className="hidden" onChange={(e) => { lerLista([...e.target.files]); e.target.value = '' }} />
      </div>
      {lista && <Aviso tipo="ok">{lista.preenchidos} pagamentos preenchidos. {lista.dctfweb > 0 && `${lista.dctfweb} DARF da DCTFWeb (código 1410) reconhecidos como PIS/COFINS pelo valor. `}{lista.divididos > 0 && `Em ${lista.divididos} mês o PIS e a COFINS saíram num DARF só: o valor foi dividido pela alíquota; confira no comprovante. `}{lista.outros_meses > 0 && `Outros ${lista.outros_meses} são de meses sem EFD-Contribuições importada e ficaram de fora.`}</Aviso>}
      <div className="card flex flex-wrap items-center gap-4 p-5">
        <div className="min-w-[260px] flex-1 text-sm">
          <div className="font-semibold text-navy">Pacote de provas</div>
          <p className="mt-1 text-muted">Um ZIP com o passo a passo, o memorial para a Receita, o cálculo item a item, as EFD transmitidas e as notas. Baixe <b>antes</b> de importar a EFD retificadora.</p>
        </div>
        <button className="btn-primary" disabled={!!job} onClick={gerar}><Icon name="excel" />{job ? 'Montando...' : 'Baixar pacote de provas'}</button>
      </div>
      {job && <Progresso job={job} />}
      {erro && <Aviso tipo="erro">{erro}</Aviso>}
      {pacote && (
        <Aviso tipo="ok"><b>{pacote.nome}</b> foi para a sua pasta <b>Downloads</b>. Comece pelo arquivo "0 - LEIA PRIMEIRO".
          {pacote.faltando.length > 0 && <ul className="mt-1 list-disc pl-5">{pacote.faltando.map((x) => <li key={x}>{x}</li>)}</ul>}
        </Aviso>
      )}
      {d.a_pagar.length > 0 && (
        <Aviso>Em {d.a_pagar.map((x) => `${competencia(x.periodo)} (${x.tributo}, ${brl(x.valor)})`).join('; ')}, o crédito errado nas compras passa do que há a recuperar. Ao retificar, aparece esse valor a pagar, mais multa e juros.</Aviso>
      )}
      {d.em_aberto.length > 0 && (
        <Aviso tipo="erro"><b>Pode haver imposto em aberto.</b> O DARF é menor que o devido na EFD-Contribuições, ou não há DARF:
          <ul className="mt-1 list-disc pl-5">{d.em_aberto.map((x) => (
            <li key={x.periodo + x.tributo}>{competencia(x.periodo)}, {x.tributo}: devido {brl(x.efd)}, pago {brl(x.pago)}</li>
          ))}</ul>
          <p className="mt-1">Confira a DCTF ou a DCTFWeb e a Situação Fiscal no e-CAC. Se houver dívida, a Receita pode usar a restituição para abater. Se você importou a EFD desses meses depois, envie a lista do e-CAC de novo.</p>
        </Aviso>
      )}
      {d.pago_diferente.length > 0 && (
        <Aviso><b>O DARF é maior que o devido na EFD-Contribuições.</b>
          <ul className="mt-1 list-disc pl-5">{d.pago_diferente.map((x) => (
            <li key={x.periodo + x.tributo}>{competencia(x.periodo)}, {x.tributo}: pago {brl(x.pago)}, na EFD {brl(x.efd)}</li>
          ))}</ul>
          <p className="mt-1">Confira a DCTF ou a DCTFWeb. Se a EFD está zerada ou sem parte das vendas, refaça a EFD antes: o que sobra do DARF não é todo pago a mais.</p>
        </Aviso>
      )}
      {d.vendas_fora.length > 0 && (
        <Aviso tipo="erro"><b>Resolva antes de pedir: há vendas que não estão na EFD-Contribuições.</b>
          <ul className="mt-1 list-disc pl-5">{d.vendas_fora.map((x) => (
            <li key={x.periodo}>{competencia(x.periodo)}: {x.notas} {x.notas === 1 ? 'nota' : 'notas'}, {brl(x.valor)} em vendas, {brl(x.imposto)} de PIS/COFINS destacado</li>
          ))}</ul>
          <p className="mt-1">Confira a DCTF ou a DCTFWeb do mês. Se o PIS/COFINS está lá, o imposto foi declarado: falta retificar a EFD e conferir se foi pago. Se não está, ele é devido (menos o crédito das compras do mês) e pode passar do que há a recuperar.</p>
        </Aviso>
      )}
      <div className="card overflow-x-auto">
        <table className="w-full">
          <thead className="bg-navy-50"><tr>
            <th className="th">Mês</th><th className="th">Tributo</th><th className="th text-right">Pago a mais</th>
            <th className="th text-right">Crédito errado</th><th className="th text-right">Valor do pedido</th>
            <th className="th">Pedir até</th><th className="th">Situação</th><th className="th" />
          </tr></thead>
          <tbody>{d.fichas.map((f) => <Ficha key={f.periodo + f.tributo} f={f} salvar={salvar} />)}</tbody>
        </table>
      </div>
    </div>
  )
}
