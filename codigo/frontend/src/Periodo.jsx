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
export function Conferencia({ c, aberto = false }) {
  const [ver, setVer] = useState(aberto)
  const essenciais = c.importar.filter((x) => x.essencial)
  const outros = c.importar.filter((x) => !x.essencial)
  const conferir = c.meses.filter((m) => m.conferir.length)
  const fora = c.fora
  return (
    <div className="space-y-3">
      <Aviso tipo={c.completo ? 'ok' : 'alerta'}>
        {c.completo
          ? <><b>Nada falta para o PIS/COFINS de {mes(c.ini)} a {mes(c.fim)}.</b> Todos os {c.total_meses} meses têm a EFD-Contribuições e os produtos de todas as vendas que ela traz, e nenhuma venda importada da SEFAZ ficou fora dela.</>
          : <>
            <b>Há problema em {c.total_meses - c.meses_ok} de {c.total_meses} meses.</b> O valor de PIS/COFINS sai incompleto.
            {essenciais.length > 0 && <div className="mt-1">Importe:<ul className="list-disc pl-5">{essenciais.map((x) => <li key={x.tipo}><b>{x.nome}:</b> {lista(x.meses)}</li>)}</ul></div>}
            {c.nao_declaradas.notas > 0 && <div className="mt-1"><b>Vendas fora da EFD-Contribuições:</b> {n(c.nao_declaradas.notas)} notas ({brl(c.nao_declaradas.valor)}) autorizadas na SEFAZ não estão no arquivo de {lista(c.nao_declaradas.meses)}. Se existe retificadora, importe. Se não existe, a EFD foi entregue sem essas vendas: confira a DCTF/DCTFWeb e o DARF do mês, porque o imposto pode ter sido pago, e a EFD precisa ser retificada antes de pedir dinheiro de volta.</div>}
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
          <div className="font-semibold text-navy">Falta só para o ICMS e o cruzamento com o SPED Fiscal</div>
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
              <th className="th">Vendas com produtos</th><th className="th">EFD ICMS/IPI</th><th className="th">Notas de compra</th>
            </tr></thead>
            <tbody>
              {c.meses.map((m) => (
                <tr key={m.periodo}>
                  <td className="td num font-semibold">{competencia(m.periodo)}</td>
                  <td className="td"><span className={`chip ${SIT[m.situacao][1]}`}>{SIT[m.situacao][0]}</span></td>
                  <td className="td">{m.simples ? <span className="text-muted">Não precisa (Simples)</span> : <Tem sim={m.efd_contrib} />}</td>
                  <td className="td num">{vendas(m)}</td>
                  <td className="td"><Tem sim={m.efd_icms} nao="Não tem" tom="text-muted" /></td>
                  <td className="td"><Tem sim={m.xml_compra} nao="Não tem" tom="text-muted" /></td>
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

  useEffect(() => {
    if (per && !pronto) { setErro('Informe o mês inicial e o mês final.'); return undefined }
    let vale = true // resposta atrasada de um período anterior não pode trocar a tela
    setErro(null)
    api.get(`/api/empresas/${id}/periodo${per ? `?ini=${per[0]}&fim=${per[1]}` : ''}`)
      .then((r) => { if (vale) { setD(r); if (!per && r.importado) setPer(r.importado) } })
      .catch((e) => { if (vale) setErro(e.message) })
    return () => { vale = false }
  }, [id, per?.[0], per?.[1]])

  if (!d?.importado) return erro ? <div className="mb-6"><Aviso tipo="erro">{erro}</Aviso></div> : null
  const [a, b] = d.importado
  const anos = []
  for (let y = Number(a.slice(0, 4)); y <= Number(b.slice(0, 4)); y++) anos.push([String(y), [`${y}-01`, `${y}-12`]])
  const opcoes = [...anos, ['Tudo o que foi importado', d.importado]]
  const c = d.conferencia
  const atual = c && per && c.ini === per[0] && c.fim === per[1]

  return (
    <div className="card mb-6 p-5">
      <div className="mb-3 font-semibold text-navy">Período da análise</div>
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <label className="text-xs text-muted">De
          <input type="month" className="input mt-1 !w-44" value={per?.[0] || ''} onChange={(e) => setPer([e.target.value, per?.[1] || ''])} />
        </label>
        <label className="text-xs text-muted">Até
          <input type="month" className="input mt-1 !w-44" value={per?.[1] || ''} onChange={(e) => setPer([per?.[0] || '', e.target.value])} />
        </label>
        {opcoes.map(([nome, p]) => (
          <button key={nome} onClick={() => setPer(p)}
            className={`rounded-md border px-3 py-2 text-sm font-semibold ${per?.[0] === p[0] && per?.[1] === p[1] ? 'border-navy bg-navy text-white' : 'border-line text-navy hover:bg-navy-50'}`}>{nome}</button>
        ))}
        <div className="ml-auto flex gap-2">
          {atual && c.importar.some((x) => x.essencial) && <button className="btn-ghost" onClick={() => ir('importar')}><Icon name="importar" />Importar o que falta</button>}
          <button className="btn-gold" disabled={ocupado || !atual || !!erro} onClick={() => onAnalisar(per)}>
            <Icon name="play" />{atual && !c.completo ? 'Analisar mesmo assim' : 'Analisar este período'}
          </button>
        </div>
      </div>
      {erro ? <Aviso tipo="erro">{erro}</Aviso> : atual && <Conferencia c={c} aberto={!c.completo} />}
    </div>
  )
}
