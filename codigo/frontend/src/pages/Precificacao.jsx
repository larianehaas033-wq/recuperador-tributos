import React, { useEffect, useRef, useState } from 'react'
import { api, brl } from '../api'
import { Aviso, Icon, Kpi, Titulo } from '../ui'

const fmtNcm = (n) => (n && n.length === 8 ? `${n.slice(0, 4)}.${n.slice(4, 6)}.${n.slice(6)}` : n || '')
const pct = (v) => `${Number(v || 0).toLocaleString('pt-BR', { maximumFractionDigits: 2 })}%`
const num = (v) => (v === '' || v == null ? '' : Number(String(v).replace(',', '.')))
const VAZIO = { nome: '', cnpj: '', uf: 'SC', regime: 'SIMPLES', aliq_das: 0, parte_icms_das: 33.5, icms_interno: 17, irpj_csll: 2.28, ir_real: 34, comissao: 0, cartao: 0, margem_padrao: 30, grupos: [] }

function Campo({ rotulo, valor, onChange, sufixo = '%', ajuda, largura = 'w-28' }) {
  return (
    <label className="block text-xs">
      <span className="font-semibold text-muted">{rotulo}</span>
      <div className="mt-1 flex items-center gap-1">
        <input className={`input num ${largura}`} value={valor ?? ''} onChange={(e) => onChange(e.target.value)} />
        {sufixo && <span className="text-muted">{sufixo}</span>}
      </div>
      {ajuda && <span className="mt-0.5 block text-[11px] text-muted">{ajuda}</span>}
    </label>
  )
}

function Configurar({ lista, regimes, recarregar, escolhido, setEscolhido }) {
  const [c, setC] = useState(VAZIO)
  const [msg, setMsg] = useState(null)
  useEffect(() => { setC(lista.find((x) => x.id === escolhido) || VAZIO); setMsg(null) }, [escolhido, lista])
  const m = (k) => (v) => setC({ ...c, [k]: v })
  const mg = (i, k) => (e) => setC({ ...c, grupos: c.grupos.map((g, j) => (j === i ? { ...g, [k]: e.target.value } : g)) })
  const salvar = async () => {
    try {
      const dados = { ...c }
      for (const k of ['aliq_das', 'parte_icms_das', 'icms_interno', 'irpj_csll', 'ir_real', 'comissao', 'cartao', 'margem_padrao']) dados[k] = num(dados[k]) || 0
      dados.grupos = c.grupos.map((g) => ({ ...g, margem: num(g.margem) || 0, icms: g.icms === '' || g.icms == null ? null : num(g.icms) }))
      const r = await api.post('/api/precificacao/clientes', dados)
      setMsg({ tipo: 'ok', texto: 'Cliente salvo.' }); await recarregar(); setEscolhido(r.id)
    } catch (e) { setMsg({ tipo: 'erro', texto: e.message }) }
  }
  const excluir = async () => {
    if (!c.id || !window.confirm(`Excluir ${c.nome} da precificação?`)) return
    await api.del(`/api/precificacao/clientes/${c.id}`); setEscolhido(null); recarregar()
  }
  const simples = c.regime.startsWith('SIMPLES')
  return (
    <div className="grid gap-4 lg:grid-cols-[240px_1fr]">
      <div className="card p-3">
        <button className="btn-primary mb-2 w-full justify-center" onClick={() => setEscolhido(null)}>Novo cliente</button>
        {lista.map((x) => (
          <button key={x.id} onClick={() => setEscolhido(x.id)} className={`block w-full rounded px-3 py-2 text-left text-sm ${escolhido === x.id ? 'bg-navy-50 font-semibold text-navy' : 'hover:bg-navy-50'}`}>
            {x.nome}<div className="text-[11px] text-muted">{regimes[x.regime]}</div>
          </button>
        ))}
      </div>
      <div className="card space-y-5 p-5">
        <div className="grid gap-3 md:grid-cols-[1fr_200px_80px]">
          <label className="text-xs"><span className="font-semibold text-muted">Cliente</span><input className="input mt-1" value={c.nome} onChange={(e) => m('nome')(e.target.value)} /></label>
          <label className="text-xs"><span className="font-semibold text-muted">CNPJ (liga às notas de entrada)</span><input className="input num mt-1" value={c.cnpj || ''} onChange={(e) => m('cnpj')(e.target.value)} /></label>
          <label className="text-xs"><span className="font-semibold text-muted">UF</span><input className="input mt-1" maxLength={2} value={c.uf || ''} onChange={(e) => m('uf')(e.target.value.toUpperCase())} /></label>
        </div>
        <div>
          <div className="text-xs font-semibold text-muted">Regime</div>
          <div className="mt-1 flex flex-wrap gap-2">
            {Object.entries(regimes).map(([k, t]) => (
              <button key={k} onClick={() => m('regime')(k)} className={`rounded-md border px-3 py-2 text-sm ${c.regime === k ? 'border-navy bg-navy text-white' : 'border-line bg-white hover:bg-navy-50'}`}>{t}</button>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap gap-5">
          {simples && <Campo rotulo={c.regime === 'SIMPLES' ? 'Alíquota efetiva do DAS' : 'DAS efetivo sem IBS/CBS'} valor={c.aliq_das} onChange={m('aliq_das')} ajuda="Do PGDAS do cliente" />}
          {simples && <Campo rotulo="Parte do ICMS no DAS" valor={c.parte_icms_das} onChange={m('parte_icms_das')} ajuda="Tirada nos produtos com ST" />}
          {!simples && <Campo rotulo="ICMS interno" valor={c.icms_interno} onChange={m('icms_interno')} ajuda="Grupo pode ter o seu" />}
          {c.regime === 'PRESUMIDO' && <Campo rotulo="IRPJ + CSLL sobre a venda" valor={c.irpj_csll} onChange={m('irpj_csll')} ajuda="Comércio: 1,2% + 1,08%" />}
          {c.regime === 'REAL' && <Campo rotulo="IRPJ + CSLL sobre o lucro" valor={c.ir_real} onChange={m('ir_real')} ajuda="Estimativa (15% + 10% + 9%)" />}
          <Campo rotulo="Comissão" valor={c.comissao} onChange={m('comissao')} />
          <Campo rotulo="Taxa de cartão" valor={c.cartao} onChange={m('cartao')} />
          <Campo rotulo="Margem padrão" valor={c.margem_padrao} onChange={m('margem_padrao')} ajuda="Sem grupo" />
        </div>
        {!simples && (c.uf || 'SC') === 'SC' && (
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" className="mt-1 accent-navy" checked={c.cesta_sc == null ? true : !!c.cesta_sc} onChange={(e) => m('cesta_sc')(e.target.checked ? 1 : 0)} />
            <span>Aplicar ICMS com carga de 7% nos produtos da cesta básica de SC (RICMS/SC-01, Anexo 2, art. 11-A)
              <span className="block text-xs text-muted">O artigo vale até 31/12/2026. A prorrogação até 2031 foi aprovada pela Alesc em 01/12/2026 (PL 726/2026), com condições para a empresa: confira a sanção e se o cliente cumpre as condições.</span></span>
          </label>
        )}
        <div>
          <div className="mb-2 flex items-center justify-between">
            <div><div className="font-semibold text-navy">Margens por grupo de produto</div><div className="text-xs text-muted">O produto cai no grupo pelo começo do NCM (o mais específico vence). Ex.: 22 = bebidas; 2203 = cervejas.</div></div>
            <button className="btn-ghost" onClick={() => setC({ ...c, grupos: [...c.grupos, { nome: '', ncm_prefixos: '', margem: c.margem_padrao, icms: '' }] })}>Adicionar grupo</button>
          </div>
          {c.grupos.length > 0 && (
            <table className="w-full">
              <thead className="bg-navy-50"><tr><th className="th">Grupo</th><th className="th">Começo do NCM (vírgula)</th><th className="th">Margem %</th>{!simples && <th className="th">ICMS % (opcional)</th>}<th className="th"></th></tr></thead>
              <tbody>
                {c.grupos.map((g, i) => (
                  <tr key={i}>
                    <td className="td"><input className="input" value={g.nome} onChange={mg(i, 'nome')} placeholder="Ex.: Bebidas" /></td>
                    <td className="td"><input className="input num" value={g.ncm_prefixos} onChange={mg(i, 'ncm_prefixos')} placeholder="22, 2106" /></td>
                    <td className="td"><input className="input num w-24" value={g.margem} onChange={mg(i, 'margem')} /></td>
                    {!simples && <td className="td"><input className="input num w-24" value={g.icms ?? ''} onChange={mg(i, 'icms')} /></td>}
                    <td className="td text-right"><button className="text-xs text-bad hover:underline" onClick={() => setC({ ...c, grupos: c.grupos.filter((_, j) => j !== i) })}>Remover</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        {msg && <Aviso tipo={msg.tipo}>{msg.texto}</Aviso>}
        <div className="flex gap-2">
          <button className="btn-primary" onClick={salvar}>Salvar</button>
          {c.id && <button className="btn-danger" onClick={excluir}>Excluir cliente</button>}
        </div>
      </div>
    </div>
  )
}

function Detalhe({ r }) {
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <div className="space-y-1 text-sm">
        <Linha t="Custo da compra" v={brl(r.custo)} />
        {r.acrescimos > 0 && <Linha t="+ Frete, seguro, IPI, ST e outros" v={brl(r.acrescimos)} />}
        {r.creditos > 0 && <Linha t="− Créditos (ICMS e IBS/CBS da compra)" v={brl(r.creditos)} />}
        <Linha t="Custo líquido" v={brl(r.custo_liquido)} forte />
        <div className="pt-2 text-xs text-muted">Percentuais sobre o preço: {Object.entries(r.percentuais).filter(([, v]) => v).map(([k, v]) => `${k} ${pct(v)}`).join(' · ')}</div>
        {r.aviso && <div className="pt-1 text-xs text-warn">{r.aviso}</div>}
        {r.cesta_nacional && <div className="pt-1 text-xs text-ok">Cesta Básica Nacional (LC 214/2025, Anexo I): IBS e CBS com alíquota zero.</div>}
        {r.cesta_conferir && <div className="pt-1 text-xs text-ok">Cesta Básica Nacional (LC 214/2025, Anexo I), a conferir: o anexo cita este NCM com condição de produto próprio para consumo. IBS e CBS calculados com alíquota zero.</div>}
        {r.cesta_sc && <div className="pt-1 text-xs text-navy">Cesta básica de SC: o ICMS (imposto estadual, que continua até 2032) fica com carga de 7% ({r.cesta_sc.fundamento}). {r.cesta_sc.vigencia}</div>}
      </div>
      <div className="space-y-1 text-sm">
        <Linha t="Preço sem IBS/CBS" v={brl(r.preco_sugerido)} />
        {r.cbs > 0 && <Linha t={`+ CBS (${pct(r.percentuais.CBS)})`} v={brl(r.cbs)} />}
        {r.ibs > 0 && <Linha t={`+ IBS (${pct(r.percentuais.IBS)})`} v={brl(r.ibs)} />}
        <Linha t="Preço de venda sugerido" v={brl(r.preco_final)} forte />
        <div className="pt-2" />
        {Object.entries(r.impostos).map(([k, v]) => <Linha key={k} t={`${k} a pagar`} v={brl(v)} />)}
        <Linha t={`Impostos a pagar (${pct(r.carga)} do preço)`} v={brl(r.total_impostos)} forte />
        {r.comissao_cartao > 0 && <Linha t="Comissão e cartão" v={brl(r.comissao_cartao)} />}
        <Linha t="Lucro" v={brl(r.lucro)} forte />
      </div>
    </div>
  )
}
function Cesta({ l }) {
  if (!l.cesta_nacional && !l.cesta_conferir && !l.cesta_sc) return null
  return (
    <span className="ml-1 inline-flex flex-wrap gap-1 align-middle">
      {l.cesta_nacional && <span className="chip bg-green-100 text-ok" title="LC 214/2025, Anexo I: IBS e CBS com alíquota zero">Cesta Básica Nacional</span>}
      {l.cesta_conferir && <span className="chip bg-green-50 text-ok border border-green-200" title="O Anexo I da LC 214 cita este NCM, com uma condição de produto (próprio para consumo). Confira e confirme a escolha.">Cesta Nacional · conferir</span>}
      {l.cesta_sc && <span className="chip bg-gold-100 text-navy" title={`${l.cesta_sc.fundamento}. ${l.cesta_sc.vigencia}`}>ICMS SC: 7%</span>}
    </span>
  )
}
const Linha = ({ t, v, forte }) => <div className={`flex justify-between border-b border-line/60 py-0.5 ${forte ? 'font-semibold text-navy' : ''}`}><span>{t}</span><span className="num">{v}</span></div>

function Digitar({ c }) {
  const [it, setIt] = useState({ descricao: '', ncm: '', custo_unit: '', frete: '', ipi: '', icms_st: '', st: false, credito_icms: '', cbs_compra: '', ibs_compra: '' })
  const [margem, setMargem] = useState('')
  const [r, setR] = useState(null)
  const [erro, setErro] = useState(null)
  const m = (k) => (v) => setIt({ ...it, [k]: v })
  const calcular = async () => {
    setErro(null)
    try {
      const item = Object.fromEntries(Object.entries(it).map(([k, v]) => [k, ['descricao', 'ncm', 'st'].includes(k) ? v : num(v) || 0]))
      setR(await api.post('/api/precificacao/calcular', { cliente_id: c.id, item, margem: margem === '' ? null : num(margem) }))
    } catch (e) { setErro(e.message) }
  }
  const regular = c.regime !== 'SIMPLES'
  return (
    <div className="card space-y-4 p-5">
      <div className="font-semibold text-navy">Digitar o preço de custo</div>
      <div className="grid gap-3 md:grid-cols-[1fr_160px]">
        <label className="text-xs"><span className="font-semibold text-muted">Produto</span><input className="input mt-1" value={it.descricao} onChange={(e) => m('descricao')(e.target.value)} /></label>
        <label className="text-xs"><span className="font-semibold text-muted">NCM</span><input className="input num mt-1" value={it.ncm} onChange={(e) => m('ncm')(e.target.value)} /></label>
      </div>
      <div className="flex flex-wrap gap-4">
        <Campo rotulo="Custo unitário" sufixo="R$" valor={it.custo_unit} onChange={m('custo_unit')} />
        <Campo rotulo="Frete / outros" sufixo="R$" valor={it.frete} onChange={m('frete')} />
        <Campo rotulo="IPI" sufixo="R$" valor={it.ipi} onChange={m('ipi')} />
        <Campo rotulo="ICMS-ST pago" sufixo="R$" valor={it.icms_st} onChange={m('icms_st')} />
        {!c.regime.startsWith('SIMPLES') && <Campo rotulo="Crédito de ICMS" sufixo="R$" valor={it.credito_icms} onChange={m('credito_icms')} />}
        <Campo rotulo={regular ? 'CBS da compra (crédito)' : 'CBS da compra'} sufixo="R$" valor={it.cbs_compra} onChange={m('cbs_compra')} />
        <Campo rotulo={regular ? 'IBS da compra (crédito)' : 'IBS da compra'} sufixo="R$" valor={it.ibs_compra} onChange={m('ibs_compra')} />
        <Campo rotulo="Margem (vazio = do grupo)" valor={margem} onChange={setMargem} />
        <label className="flex items-center gap-2 self-center text-sm"><input type="checkbox" className="accent-navy" checked={it.st} onChange={(e) => m('st')(e.target.checked)} />Produto com ST</label>
      </div>
      <button className="btn-primary" onClick={calcular} disabled={!it.custo_unit}>Calcular preço</button>
      {erro && <Aviso tipo="erro">{erro}</Aviso>}
      {r && <div className="rounded-md border border-line p-4"><div className="mb-3 text-sm text-muted"><Cesta l={r} /> Grupo <b>{r.grupo}</b> · margem {pct(r.margem)} · cClassTrib {r.cclasstrib}{r.reducao ? ` (redução de ${r.reducao}%)` : ''}{r.st ? ' · com ST' : ''}</div><Detalhe r={r} /></div>}
    </div>
  )
}

function Entradas({ c, lista, recarregar, setEscolhido, remoto }) {
  const [res, setRes] = useState(null)
  const [erro, setErro] = useState(null)
  const [novo, setNovo] = useState(null)
  const [aberto, setAberto] = useState(null)
  const [soCesta, setSoCesta] = useState(false)
  const [porProduto, setPorProduto] = useState(true)
  const [enviando, setEnviando] = useState(false)
  const input = useRef()
  const enviar = async (files) => {
    if (!files?.length) return
    setErro(null); setRes(null); setNovo(null); setEnviando(true)
    const fd = new FormData()
    for (const f of files) fd.append('files', f)
    try {
      const q = new URLSearchParams({ por_produto: porProduto, ...(c ? { cliente_id: c.id } : {}) })
      const r = await api.upload(`/api/precificacao/entradas?${q}`, fd)
      if (r.precisa_cliente) setNovo(r); else setRes(r)
    } catch (e) { setErro(e.message) } finally { setEnviando(false); if (input.current) input.current.value = '' }
  }
  const criarECalcular = async (regime) => {
    try {
      const cli = await api.post('/api/precificacao/clientes', { nome: novo.nome || 'Cliente', cnpj: novo.cnpj, regime })
      await recarregar(); setEscolhido(cli.id)
      setRes(await api.post('/api/precificacao/entradas/recalcular', { pasta: novo.pasta, cliente_id: cli.id, por_produto: porProduto })); setNovo(null)
    } catch (e) { setErro(e.message) }
  }
  const remargem = async (i, margem) => {
    const l = res.linhas[i]
    try {
      const r = await api.post('/api/precificacao/calcular', { cliente_id: res.cliente.id, item: l.entrada, margem: num(margem) })
      setRes({ ...res, linhas: res.linhas.map((x, j) => (j === i ? { ...x, ...r } : x)) })
    } catch (e) { setErro(e.message) }
  }
  const abrir = async () => {
    try { const x = await api.post('/api/relatorios/abrir', { nome: res.arquivo }); if (!x.aberto || remoto) baixar(res.arquivo) } catch { baixar(res.arquivo) }
  }
  return (
    <div className="card space-y-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div><div className="font-semibold text-navy">Notas de entrada: XML ou SPED Fiscal</div><div className="text-xs text-muted">Custo, frete, IPI, ST e créditos saem das notas de compra. O cliente é achado pelo CNPJ do destinatário (XML) ou do SPED (registro 0000).</div></div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-2 text-xs text-muted"><input type="checkbox" className="accent-navy" checked={porProduto} onChange={(e) => setPorProduto(e.target.checked)} />Um preço por produto (última compra)</label>
          <button className="btn-primary" disabled={enviando} onClick={() => input.current.click()}><Icon name="arquivo" />{enviando ? 'Lendo...' : 'Escolher XMLs ou SPED'}</button>
        </div>
        <input ref={input} type="file" multiple accept=".xml,.zip,.txt" className="hidden" onChange={(e) => enviar(e.target.files)} />
      </div>
      {erro && <Aviso tipo="erro">{erro}</Aviso>}
      {novo && (
        <div className="rounded-md border border-gold bg-gold-100/40 p-4 text-sm">
          <div className="font-semibold text-navy">{novo.nome} ({novo.cnpj}) ainda não está na precificação. Qual o regime?</div>
          <div className="mt-3 flex flex-wrap gap-2">
            {[['SIMPLES', 'Simples (IBS/CBS no DAS)'], ['SIMPLES_HIBRIDO', 'Simples híbrido'], ['PRESUMIDO', 'Lucro Presumido'], ['REAL', 'Lucro Real']].map(([k, t]) => <button key={k} className="btn-ghost" onClick={() => criarECalcular(k)}>{t}</button>)}
          </div>
          <div className="mt-2 text-xs text-muted">Depois confira a alíquota do DAS, as margens e os grupos na aba "Regime e margens".</div>
        </div>
      )}
      {res?.linhas && (
        <>
          <div className="grid gap-3 md:grid-cols-4">
            <Kpi rotulo="Venda (preço final × qtd.)" valor={brl(res.resumo.venda)} detalhe={`${res.resumo.produtos} produtos · ${res.cliente.nome}`} />
            <Kpi rotulo="Impostos a pagar" tom="verificar" valor={brl(res.resumo.impostos)} detalhe={Object.entries(res.resumo.por_imposto).map(([k, v]) => `${k} ${brl(v)}`).join(' · ')} />
            <Kpi rotulo="Custo líquido" valor={brl(res.resumo.custo)} />
            <Kpi rotulo="Lucro" valor={brl(res.resumo.lucro)} destaque />
          </div>
          {res.outros_destinos > 0 && <Aviso>{res.outros_destinos} itens de notas de outro destinatário ficaram de fora.</Aviso>}
          {res.do_sped && <Aviso>Lido do SPED Fiscal: {res.itens_lidos} itens de entrada{res.por_produto ? `, ${res.linhas.length} produtos (última compra de cada um)` : ''}. O SPED Fiscal não traz a CBS e o IBS da compra: o crédito deles não entra no imposto a pagar (e, no Simples, no custo). Para isso, use os XMLs.</Aviso>}
          <div className="flex items-center justify-between">
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" className="accent-navy" checked={soCesta} onChange={(e) => setSoCesta(e.target.checked)} />Só itens da cesta básica ({res.resumo.cesta || 0})</label>
            <button className="btn-gold" onClick={abrir}><Icon name="excel" />Abrir planilha</button>
          </div>
          <div className="max-h-[calc(100vh-160px)] min-h-[320px] overflow-auto rounded-md border border-line">
            <table className="w-full">
              <thead className="sticky top-0 z-10 bg-navy-50 shadow-[0_1px_0_#E2E8F0]"><tr>{['Produto', 'NCM', 'Grupo', 'Margem %', 'Custo líquido', 'Preço sem IBS/CBS', 'Preço final', 'Impostos', 'Lucro', ''].map((h) => <th key={h} className="th">{h}</th>)}</tr></thead>
              <tbody>
                {res.linhas.map((l, i) => (soCesta && !l.cesta_nacional && !l.cesta_conferir && !l.cesta_sc) ? null : (
                  <React.Fragment key={i}>
                    <tr className={l.cesta_nacional || l.cesta_conferir || l.cesta_sc ? 'bg-green-50/60' : ''}>
                      <td className="td min-w-[200px]">{l.descricao}<Cesta l={l} /><div className="text-[11px] text-muted">NF {l.nota} · {l.fornecedor}{l.monofasico ? ' · Monofásico' : l.st ? ' · ST' : ''}</div>{l.erro && <div className="text-xs text-bad">{l.erro}</div>}{l.aviso && <div className="text-[11px] text-warn">{l.aviso}</div>}</td>
                      <td className="td num">{fmtNcm(l.ncm)}</td>
                      <td className="td text-xs">{l.grupo}</td>
                      <td className="td"><input className="input num !w-20 !px-2 !py-1" defaultValue={l.margem} onBlur={(e) => num(e.target.value) !== l.margem && remargem(i, e.target.value)} /></td>
                      <td className="td num">{brl(l.custo_liquido)}</td>
                      <td className="td num">{brl(l.preco_sugerido)}</td>
                      <td className="td num font-semibold text-navy">{brl(l.preco_final)}</td>
                      <td className="td num">{brl(l.total_impostos)}</td>
                      <td className="td num">{brl(l.lucro)}</td>
                      <td className="td"><button className="text-xs text-navy hover:underline" onClick={() => setAberto(aberto === i ? null : i)}>{aberto === i ? 'fechar' : 'detalhar'}</button></td>
                    </tr>
                    {aberto === i && !l.erro && <tr><td colSpan={10} className="td bg-paper"><Detalhe r={l} /></td></tr>}
                  </React.Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  )
}

function baixar(nome) {
  const a = document.createElement('a')
  a.href = `/api/relatorios/${encodeURIComponent(nome)}`; a.download = nome
  document.body.appendChild(a); a.click(); a.remove()
}

export default function Precificacao({ remoto }) {
  const [aba, setAba] = useState('calcular')
  const [dados, setDados] = useState(null)
  const [escolhido, setEscolhido] = useState(null)
  const recarregar = () => api.get('/api/precificacao/clientes').then((d) => { setDados(d); return d })
  useEffect(() => { recarregar().then((d) => d.clientes[0] && setEscolhido((x) => x ?? d.clientes[0].id)) }, [])
  if (!dados) return null
  const c = dados.clientes.find((x) => x.id === escolhido)
  return (
    <>
      <Titulo sub="Preço de venda sugerido a partir do custo, com os impostos de 2027 (CBS 10,4% e IBS 0,1%, por fora) conforme o regime do cliente.">Precificação</Titulo>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        {[['calcular', 'Calcular preço'], ['config', 'Regime e margens']].map(([k, t]) => (
          <button key={k} onClick={() => setAba(k)} className={`rounded-md px-4 py-2 text-sm ${aba === k ? 'bg-navy text-white' : 'border border-line bg-white'}`}>{t}</button>
        ))}
        {aba === 'calcular' && dados.clientes.length > 0 && (
          <select className="input ml-auto !w-80" value={escolhido ?? ''} onChange={(e) => setEscolhido(Number(e.target.value))}>
            {dados.clientes.map((x) => <option key={x.id} value={x.id}>{x.nome} · {dados.regimes[x.regime]}</option>)}
          </select>
        )}
      </div>
      {aba === 'config'
        ? <Configurar lista={dados.clientes} regimes={dados.regimes} recarregar={recarregar} escolhido={escolhido} setEscolhido={setEscolhido} />
        : (
          <div className="space-y-6">
            {!c && <Aviso>Cadastre o cliente na aba "Regime e margens", ou envie uma nota de entrada: o programa pergunta o regime do destinatário.</Aviso>}
            {c && <div className="text-sm text-muted">{c.nome} · <b className="text-navy">{dados.regimes[c.regime]}</b>{c.regime.startsWith('SIMPLES') ? ` · DAS ${pct(c.aliq_das)}` : ` · ICMS ${pct(c.icms_interno)}`} · margem padrão {pct(c.margem_padrao)} · {c.grupos.length} grupos <button className="ml-2 text-navy underline" onClick={() => setAba('config')}>alterar</button></div>}
            <Entradas c={c} lista={dados.clientes} recarregar={recarregar} setEscolhido={setEscolhido} remoto={remoto} />
            {c && <Digitar c={c} />}
          </div>
        )}
    </>
  )
}
