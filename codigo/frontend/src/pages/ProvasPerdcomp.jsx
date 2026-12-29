import { Fragment, useEffect, useRef, useState } from 'react'
import { aguardar, api, brl, competencia } from '../api'
import { Aviso, Icon, Progresso } from '../ui'

const dataBr = (d) => (d ? `${d.slice(8, 10)}/${d.slice(5, 7)}/${d.slice(0, 4)}` : '—')
const numero = (t) => {
  const s = String(t ?? '').trim()
  if (!s) return null
  const n = Number(s.includes(',') ? s.replace(/\./g, '').replace(',', '.') : s)
  return Number.isFinite(n) ? n : NaN
}
const texto = (v) => (v == null ? '' : Number(v).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 }))

// Sem a lista do e-CAC: digita só o que falta do DARF
function Digitar({ f, salvar }) {
  const [d, setD] = useState({ data_pagto: f.darf.data_pagto || '', principal: texto(f.darf.principal), num_darf: f.darf.num_darf || '' })
  const [erro, setErro] = useState(null)
  const set = (k) => (e) => setD({ ...d, [k]: e.target.value })
  const gravar = async () => {
    const principal = numero(d.principal)
    if (Number.isNaN(principal)) { setErro('Confira o valor: use só números, como 1.234,56.'); return }
    setErro(null)
    try {
      await salvar({ ...f.darf, periodo: f.periodo, tributo: f.tributo, principal, data_pagto: d.data_pagto || null, num_darf: d.num_darf || null,
        efd_retificada: !!f.darf.efd_retificada, dctf_retificada: !!f.darf.dctf_retificada })
    } catch (e) { setErro(e.message) }
  }
  return (
    <tr><td colSpan={8} className="border-b border-line bg-navy-50/40 p-4">
      <div className="flex flex-wrap items-end gap-3 text-xs text-muted">
        <label>Data do pagamento<input type="date" className="input mt-1 !w-40" value={d.data_pagto} onChange={set('data_pagto')} /></label>
        <label>Valor pago (sem multa e juros)<input className="input mt-1 !w-40" inputMode="decimal" placeholder="0,00" value={d.principal} onChange={set('principal')} /></label>
        <label>Número do DARF<input className="input mt-1 !w-48" value={d.num_darf} onChange={set('num_darf')} /></label>
        <button className="btn-primary" onClick={gravar}>Salvar</button>
      </div>
      {erro && <div className="mt-3"><Aviso tipo="erro">{erro}</Aviso></div>}
    </td></tr>
  )
}

export default function ProvasPerdcomp({ id, baixar }) {
  const [d, setD] = useState(null)
  const [erro, setErro] = useState(null)
  const [job, setJob] = useState(null)
  const [pacote, setPacote] = useState(null)
  const [lista, setLista] = useState(null)
  const [lendo, setLendo] = useState(false)
  const [digitando, setDigitando] = useState(null)
  const input = useRef(null)
  useEffect(() => { api.get(`/api/analises/${id}/perdcomp`).then(setD).catch((e) => setErro(e.message)) }, [id])

  const salvar = async (corpo) => { setD(await api.post(`/api/analises/${id}/perdcomp/darf`, corpo)); setPacote(null); setDigitando(null) }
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
  const baixarLista = async () => {
    setErro(null)
    try { baixar(await api.post(`/api/analises/${id}/perdcomp/lista`)) } catch (e) { setErro(e.message) }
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
  if (!d.fichas.length) return <div className="card p-6 text-sm text-muted">Não há PIS/COFINS a pedir de volta nesta análise.</div>
  const semDarf = (f) => f.pago_em_estimado || !f.darf.principal
  const faltam = d.fichas.filter(semDarf).length
  return (
    <div className="space-y-4">
      <div className="card flex flex-wrap items-center gap-3 p-5">
        <div className="mr-auto">
          <div className="font-semibold text-navy">{d.fichas.length} pedidos, um por DARF: {brl(d.total_pedido)}</div>
          <div className="mt-1 text-sm text-muted">Valor sem Selic: a Receita soma na hora de pagar.</div>
        </div>
        <button className="btn-ghost" disabled={lendo} onClick={() => input.current.click()}>{lendo ? 'Lendo...' : faltam ? 'Enviar lista do e-CAC (PDF)' : 'Trocar lista do e-CAC (PDF)'}</button>
        <input ref={input} type="file" multiple accept=".pdf" className="hidden" onChange={(e) => { lerLista([...e.target.files]); e.target.value = '' }} />
        <button className="btn-ghost" onClick={baixarLista}><Icon name="excel" />Baixar lista dos pedidos</button>
        <button className="btn-primary" disabled={!!job} onClick={gerar}><Icon name="excel" />{job ? 'Montando...' : 'Baixar pacote de provas'}</button>
      </div>
      {job && <Progresso job={job} />}
      {erro && <Aviso tipo="erro">{erro}</Aviso>}
      {lista && <Aviso tipo="ok">{lista.preenchidos} pagamentos preenchidos. Clique em "Analisar de novo" para o total usar o que foi pago.</Aviso>}
      {pacote && <Aviso tipo="ok"><b>{pacote.nome}</b> foi para a sua pasta <b>Downloads</b>.</Aviso>}
      {faltam > 0 && <Aviso>Falta o pagamento de {faltam} {faltam === 1 ? 'pedido' : 'pedidos'}. No e-CAC, em Consulta Comprovante de Pagamento, baixe o PDF de PIS (6912) e de COFINS (5856) e envie os dois juntos.</Aviso>}
      {d.em_aberto.length > 0 && (
        <Aviso tipo="erro"><b>Pode haver imposto em aberto</b> em {d.em_aberto.map((x) => `${competencia(x.periodo)} (${x.tributo}, ${brl(-x.diferenca)})`).join('; ')}. Veja a Situação Fiscal no e-CAC: a Receita abate a dívida da restituição.</Aviso>
      )}
      <div className="card overflow-x-auto">
        <table className="w-full">
          <thead className="bg-navy-50"><tr>
            <th className="th">Mês</th><th className="th">Tributo</th><th className="th">Código</th><th className="th">Pago em</th><th className="th">Nº do DARF</th>
            <th className="th text-right">Valor pago</th><th className="th text-right">Valor a pedir</th><th className="th">Pedir até</th>
          </tr></thead>
          <tbody>{d.fichas.map((f) => {
            const k = f.periodo + f.tributo
            return (
              <Fragment key={k}>
                <tr>
                  <td className="td num font-medium">{competencia(f.periodo)}</td>
                  <td className="td">{f.tributo}</td>
                  <td className="td num">{f.codigo_receita || '—'}</td>
                  <td className="td num">{f.pago_em_estimado ? '—' : dataBr(f.pago_em)}</td>
                  <td className="td num">{f.darf.num_darf || (semDarf(f) ? <button className="font-semibold text-navy underline" onClick={() => setDigitando(digitando === k ? null : k)}>digitar</button> : '—')}</td>
                  <td className="td num text-right">{f.darf.principal ? brl(f.darf.principal) : '—'}</td>
                  <td className="td num text-right font-semibold text-navy">{brl(f.valor_pedido)}</td>
                  <td className={`td num ${f.dias_prazo < 0 ? 'text-bad' : f.prazo_perto ? 'text-warn' : ''}`}>{dataBr(f.prazo_final)}</td>
                </tr>
                {digitando === k && <Digitar f={f} salvar={salvar} />}
              </Fragment>
            )
          })}</tbody>
        </table>
      </div>
    </div>
  )
}
