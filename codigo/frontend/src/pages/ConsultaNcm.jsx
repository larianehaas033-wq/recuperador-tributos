import React, { useEffect, useRef, useState } from 'react'
import { aguardar, api, brl } from '../api'
import { Aviso, Icon, Kpi, Progresso, TabelaRolavel, Titulo } from '../ui'

const SIT = {
  CERTO: ['Certo', 'bg-green-50 text-ok'],
  CONFERIR: ['Conferir descrição', 'bg-amber-50 text-warn'],
  AMBIGUO: ['Escolher entre opções', 'bg-red-50 text-bad'],
  NCM_INVALIDO: ['NCM inválido', 'bg-red-50 text-bad'],
}
const SIT_TXT = Object.fromEntries(Object.values(SIT).map(([t, c]) => [t, c]))

const fmtNcm = (n) => (n && n.length === 8 ? `${n.slice(0, 4)}.${n.slice(4, 6)}.${n.slice(6)}` : n || '')
const pct = (v) => (v == null ? '—' : `${Number(v).toLocaleString('pt-BR', { maximumFractionDigits: 4 })}%`)
const red = (a) => `IBS/CBS: ${!a.reducao_cbs ? 'integral' : a.reducao_cbs >= 100 ? 'alíquota zero' : `redução de ${a.reducao_cbs}%`}`

function Codigo({ a, destaque }) {
  return (
    <div className={`rounded-md border p-4 ${destaque ? 'border-gold bg-gold-100/40' : 'border-line'}`}>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="num text-xl font-bold text-navy">{a.cclasstrib}</span>
        <span className="text-sm text-muted">CST {a.cst} · {a.cst_descricao}</span>
        <span className="chip bg-navy-50 text-navy">{red(a)}</span>
      </div>
      <div className="mt-1 text-sm">{a.descricao}</div>
      {a.condicao && <div className="mt-1 text-xs font-medium text-warn">{a.condicao}</div>}
      {a.itens?.length > 0 && <div className="mt-1 text-xs text-muted">Produto: {a.itens.slice(0, 4).join('; ')}</div>}
      <div className="mt-2 flex flex-wrap gap-x-5 text-xs text-muted">
        <span>CBS efetiva <b className="num text-ink">{pct(a.aliquota_cbs)}</b></span>
        <span>IBS UF <b className="num text-ink">{pct(a.aliquota_ibs_uf)}</b></span>
        <span>IBS Mun. <b className="num text-ink">{pct(a.aliquota_ibs_mun)}</b></span>
        {a.fundamento && <span>{/^LC/.test(a.fundamento) ? a.fundamento : `LC 214/2025, ${a.fundamento}`}</span>}
      </div>
      {destaque && a.fundamento_texto && (
        <details className="mt-2 text-xs text-muted"><summary className="cursor-pointer">Texto da lei</summary>
          <p className="mt-1 whitespace-pre-line">{a.fundamento_texto}</p></details>
      )}
    </div>
  )
}

function UmProduto({ tabela }) {
  const [ncm, setNcm] = useState('')
  const [desc, setDesc] = useState('')
  const [valor, setValor] = useState('')
  const [ano, setAno] = useState(null)
  const anos = tabela?.anos_com_aliquota || []
  const anoUsado = ano || (anos.includes('2027') ? '2027' : anos[anos.length - 1])
  const [res, setRes] = useState(null)
  const [lista, setLista] = useState(null)
  const [erro, setErro] = useState(null)
  const [carregando, setCarregando] = useState(false)

  const consultar = async (codigo = ncm) => {
    if (!codigo.trim() && desc.trim()) codigo = desc   // sem NCM: procura pela descrição
    const so = codigo.replace(/\D/g, '')
    setErro(null); setLista(null)
    if (!so || /[a-zA-Z]/.test(codigo) || so.length < 8) {   // texto ou NCM incompleto: busca na tabela
      if (codigo.trim().length < 2) return
      setCarregando(true)
      try { setLista(await api.get(`/api/ncm/buscar?q=${encodeURIComponent(codigo)}`)); setRes(null) }
      catch (e) { setErro(e.message) } finally { setCarregando(false) }
      return
    }
    setCarregando(true)
    try {
      const q = new URLSearchParams({ ncm: so, descricao: desc, valor, ...(anoUsado ? { data: `${anoUsado}-01-01` } : {}) })
      setRes(await api.get(`/api/ncm/consulta?${q}`))
    } catch (e) { setErro(e.message) } finally { setCarregando(false) }
  }

  return (
    <div className="card p-5">
      <div className="mb-3 font-semibold text-navy">Um produto</div>
      <div className="grid gap-3 md:grid-cols-[220px_1fr_150px_110px_auto]">
        <input className="input num" placeholder="NCM ou palavra (ex.: arroz)" value={ncm}
          onChange={(e) => setNcm(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && consultar()} />
        <input className="input" placeholder="Descrição do produto (opcional, ajuda a decidir)" value={desc}
          onChange={(e) => setDesc(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && consultar()} />
        <input className="input num" placeholder="Valor do item (R$)" value={valor}
          onChange={(e) => setValor(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && consultar()} />
        <select className="input" value={anoUsado || ''} onChange={(e) => setAno(e.target.value)} title="Ano das alíquotas">
          {anos.map((a) => <option key={a} value={a}>{a}{a === '2026' ? ' (teste)' : ''}</option>)}
        </select>
        <button className="btn-primary" onClick={() => consultar()} disabled={carregando}>
          {carregando ? 'Consultando...' : 'Consultar'}</button>
      </div>
      {erro && <div className="mt-3"><Aviso tipo="erro">{erro}</Aviso></div>}

      {lista && (
        <div className="mt-4 max-h-80 overflow-y-auto rounded-md border border-line">
          {lista.length === 0 && <div className="p-4 text-sm text-muted">Nenhum NCM encontrado com essas palavras. Tente o nome técnico (ex.: "galos e galinhas", "bovina") ou parte do código (ex.: 0207).</div>}
          {lista.length > 0 && <div className="border-b border-line bg-navy-50 px-4 py-2 text-xs text-muted">Clique no NCM certo para ver a tributação.</div>}
          {lista.map((x) => (
            <button key={x.ncm} onClick={() => { setNcm(x.ncm); consultar(x.ncm) }} title={x.caminho}
              className="block w-full border-b border-line px-4 py-2 text-left hover:bg-navy-50">
              <span className="num font-semibold text-navy">{fmtNcm(x.ncm)}</span>
              <span className="ml-3 text-sm">{x.catalogo ? x.produto : x.descricao}</span>
              {x.catalogo && <span className="chip ml-2 bg-gold-100 text-navy">Catálogo</span>}
              <div className="text-xs text-muted">{x.catalogo ? `${x.descricao} · ` : ''}{x.caminho}</div>
            </button>
          ))}
        </div>
      )}

      {res && (
        <div className="mt-5 space-y-4">
          <div>
            <div className="flex flex-wrap items-center gap-3">
              <span className="num text-lg font-bold text-navy">{fmtNcm(res.ncm)}</span>
              <span className={`chip ${SIT[res.situacao]?.[1]}`}>{SIT[res.situacao]?.[0]}</span>
              {res.imposto_seletivo && <span className="chip bg-red-50 text-bad">Imposto Seletivo a partir de 03/2027</span>}
              {res.cesta_nacional && <span className="chip bg-green-100 text-ok">Cesta Básica Nacional</span>}
              {res.cesta_conferir && <span className="chip bg-green-50 text-ok border border-green-200" title="O Anexo I da LC 214 cita este NCM, com uma condição de produto (próprio para consumo). Confira e confirme a escolha.">Cesta Nacional · conferir</span>}
              {res.cesta_sc && <span className="chip bg-gold-100 text-navy" title={`${res.cesta_sc.fundamento}. ${res.cesta_sc.vigencia}`}>ICMS (estadual) SC: carga de 7%</span>}
            </div>
            <div className="mt-1 text-xs text-muted">{res.caminho.map((c) => c.descricao).join(' > ')}</div>
          </div>
          <Aviso tipo={res.situacao === 'CERTO' ? 'ok' : res.situacao === 'CONFERIR' ? 'alerta' : 'erro'}>{res.conferir}</Aviso>
          {res.sugestao && <Codigo a={res.sugestao} destaque />}
          {res.calculo && (
            <div className="grid gap-3 md:grid-cols-4">
              <Kpi rotulo={`Base de cálculo (${res.data.slice(0, 4)})`} valor={brl(res.calculo.base)} />
              <Kpi rotulo="CBS" valor={res.calculo.valores.CBS == null ? '—' : brl(res.calculo.valores.CBS)} />
              <Kpi rotulo="IBS estadual" valor={res.calculo.valores.IBSUF == null ? '—' : brl(res.calculo.valores.IBSUF)} />
              <Kpi rotulo="IBS municipal" valor={res.calculo.valores.IBSMun == null ? '—' : brl(res.calculo.valores.IBSMun)} />
            </div>
          )}
          {res.sem_aliquota && <Aviso>A base oficial ainda não traz as alíquotas de referência desta data. A redução do código já vale.</Aviso>}
          {res.imposto_seletivo && <Aviso>{res.imposto_seletivo.observacao}</Aviso>}
          {res.alternativas.length > 0 && (
            <div>
              <div className="mb-2 text-sm font-semibold text-navy">{res.sugestao ? 'Outras possibilidades' : 'Opções para este NCM'}</div>
              <div className="grid gap-3 md:grid-cols-2">{res.alternativas.map((a) => <Codigo key={a.cclasstrib} a={a} />)}</div>
            </div>
          )}
          {res.operacao.length > 0 && (
            <div>
              <div className="mb-2 text-sm font-semibold text-navy">Só em operações específicas (não usar na venda comum)</div>
              <div className="grid gap-3 md:grid-cols-2">{res.operacao.map((a) => <Codigo key={a.cclasstrib} a={a} />)}</div>
            </div>
          )}
        </div>
      )}
      {tabela && (
        <div className="mt-4 space-y-0.5 text-xs text-muted">
          <div>Tabela oficial da Calculadora de Tributos da Receita Federal, base {tabela.versao} de {tabela.data_versao.split('-').reverse().join('/')}. Cálculo pela mesma regra da Calculadora (apuração assistida).</div>
          {anoUsado && tabela.aliquotas?.[anoUsado] && <div>Alíquotas de {anoUsado}: {tabela.aliquotas[anoUsado].map((a) => `${a.tributo === 'CBS' ? 'CBS' : a.tributo === 'IBSUF' ? 'IBS estadual' : 'IBS municipal'} ${String(a.valor).replace('.', ',')}% (${a.fonte})`).join('; ')}.</div>}
        </div>
      )}
    </div>
  )
}

function baixarArquivo(nome) {
  const a = document.createElement('a')
  a.href = `/api/relatorios/${encodeURIComponent(nome)}`
  a.download = nome
  document.body.appendChild(a); a.click(); a.remove()
}

function ParaCliente({ r, remoto }) {
  const [copiado, setCopiado] = useState(false)
  const copiar = async () => { try { await navigator.clipboard.writeText(r.mensagem); setCopiado(true) } catch { /* sem permissão */ } }
  const abrir = async () => {
    try { const x = await api.post('/api/relatorios/abrir', { nome: r.arquivo }); if (!x.aberto) baixarArquivo(r.arquivo) }
    catch { baixarArquivo(r.arquivo) }
  }
  return (
    <div className="rounded-md border border-gold bg-gold-100/40 p-4 text-sm">
      <div className="font-semibold text-navy">Planilha para o cliente: {r.produtos} produtos a corrigir{r.empresas?.length ? ` · ${r.empresas.join(', ')}` : ''}</div>
      {r.ja_enviados > 0 && <div className="mt-1 text-xs text-muted">{r.ja_enviados} produtos já enviados antes ficaram de fora (as notas depois do envio não saíram erradas).</div>}
      {r.reenviados > 0 && <div className="mt-1 text-xs font-semibold text-bad">{r.reenviados} produtos voltaram: já tinham sido enviados, mas notas emitidas depois do envio ainda saíram erradas.</div>}
      {r.pendentes > 0 && <div className="mt-1 text-xs text-warn">{r.pendentes} produtos ainda sem definição foram para a aba "A definir" (o cliente não mexe neles por enquanto).</div>}
      <div className="mt-3 flex flex-wrap gap-2">
        <button className="btn-primary" onClick={abrir}><Icon name="excel" />{remoto ? 'Baixar planilha' : 'Abrir planilha'}</button>
        <button className="btn-ghost" onClick={copiar}>{copiado ? 'Mensagem copiada' : 'Copiar mensagem para o cliente'}</button>
      </div>
      <textarea readOnly className="input mt-3 h-40 text-xs" value={r.mensagem} />
      <p className="mt-1 text-xs text-muted">Mande a planilha e a mensagem pelo WhatsApp ou e-mail do cliente. A mesma planilha serve para ajustar o cadastro no Domínio, se for o caso.</p>
    </div>
  )
}

function CartaoCatalogo({ cat, aoSalvar, admin }) {
  const [escolher, setEscolher] = useState(false)
  const [marcados, setMarcados] = useState(() => new Set(cat.amostra.map((_, i) => i)))
  const [feito, setFeito] = useState(null)
  const [sempre, setSempre] = useState(false)
  if (cat.salvos_auto) return <Aviso tipo="ok">{cat.salvos_auto} produtos novos foram salvos no catálogo automaticamente.</Aviso>
  if (!cat.novos || !cat.lote) return null
  if (feito != null) return <Aviso tipo="ok">{feito ? `${feito} produtos salvos no catálogo.` : 'Nenhum produto salvo.'}</Aviso>
  const salvar = async (indices) => {
    if (sempre) await api.post('/api/configuracoes', { catalogo_automatico: true })
    const r = await api.post('/api/ncm/catalogo/salvar', { lote: cat.lote, indices })
    setFeito(r.salvos); aoSalvar?.()
  }
  const descartar = async () => { await api.post('/api/ncm/catalogo/descartar', { lote: cat.lote }); setFeito(0) }
  return (
    <div className="rounded-md border border-gold bg-gold-100/40 p-4 text-sm">
      <div className="font-semibold text-navy">{cat.novos} produtos novos que o catálogo ainda não tem</div>
      <p className="mt-1 text-muted">Salvos, eles passam a ser achados pelo nome na busca e preenchem o NCM de planilhas que só têm a descrição. Ficam só neste computador.</p>
      {escolher && (
        <div className="mt-3 max-h-72 overflow-y-auto rounded border border-line bg-white">
          {cat.amostra.map((x, i) => (
            <label key={i} className="flex cursor-pointer items-center gap-3 border-b border-line px-3 py-1.5 hover:bg-navy-50">
              <input type="checkbox" className="accent-navy" checked={marcados.has(i)}
                onChange={() => setMarcados((m) => { const n = new Set(m); n.has(i) ? n.delete(i) : n.add(i); return n })} />
              <span className="num w-24 text-muted">{fmtNcm(x.ncm)}</span>
              <span className="flex-1">{x.descricao}</span>
              <span className="text-xs text-muted">{x.codigo}</span>
            </label>
          ))}
          {cat.novos > cat.amostra.length && <div className="px-3 py-2 text-xs text-muted">Mostrando {cat.amostra.length} de {cat.novos}. "Salvar todos" grava todos.</div>}
        </div>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button className="btn-primary" onClick={() => salvar(null)}>Salvar todos</button>
        {escolher
          ? <button className="btn-ghost" onClick={() => salvar([...marcados])}>Salvar os marcados ({marcados.size})</button>
          : <button className="btn-ghost" onClick={() => setEscolher(true)}>Escolher quais</button>}
        <button className="btn-ghost" onClick={descartar}>Não salvar</button>
        <label className={`ml-2 flex items-center gap-2 text-xs text-muted ${admin ? '' : 'hidden'}`}>
          <input type="checkbox" className="accent-navy" checked={sempre} onChange={(e) => setSempre(e.target.checked)} />
          Daqui em diante, salvar sempre sem perguntar
        </label>
      </div>
    </div>
  )
}

function Catalogo({ versao, admin }) {
  const [q, setQ] = useState('')
  const [dados, setDados] = useState(null)
  const [auto, setAuto] = useState(false)
  const carregar = (busca = q) => api.get(`/api/ncm/catalogo?q=${encodeURIComponent(busca)}`).then(setDados).catch(() => {})
  useEffect(() => { carregar(''); api.get('/api/configuracoes').then((c) => setAuto(!!c.catalogo_automatico)).catch(() => {}) }, [versao])
  const mudarAuto = async (v) => { setAuto(v); await api.post('/api/configuracoes', { catalogo_automatico: v }) }
  const excluir = async (id) => { await api.del(`/api/ncm/catalogo/${id}`); carregar() }
  return (
    <div className="card p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="font-semibold text-navy">Catálogo de produtos {dados && <span className="font-normal text-muted">({dados.total.toLocaleString('pt-BR')})</span>}</div>
          <div className="text-xs text-muted">Produtos aprendidos das planilhas e XMLs consultados. A busca por nome usa este catálogo primeiro.</div>
        </div>
        <label className={`flex items-center gap-2 text-sm ${admin ? '' : 'hidden'}`}>
          <input type="checkbox" className="h-4 w-4 accent-navy" checked={auto} onChange={(e) => mudarAuto(e.target.checked)} />
          Salvar produtos novos automaticamente
        </label>
      </div>
      <div className="mt-3 flex gap-2">
        <input className="input" placeholder="Procurar no catálogo (descrição, NCM ou código)" value={q}
          onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && carregar()} />
        <button className="btn-ghost" onClick={() => carregar()}>Procurar</button>
      </div>
      {dados?.linhas?.length > 0 && (
        <div className="mt-3 max-h-80 overflow-y-auto rounded-md border border-line">
          <table className="w-full">
            <thead className="bg-navy-50"><tr><th className="th">Descrição</th><th className="th">NCM</th><th className="th">Código</th><th className="th">Origem</th><th className="th"></th></tr></thead>
            <tbody>
              {dados.linhas.map((x) => (
                <tr key={x.id}>
                  <td className="td">{x.descricao}</td><td className="td num">{fmtNcm(x.ncm)}</td>
                  <td className="td num text-muted">{x.codigo}</td><td className="td text-xs text-muted">{x.origem}</td>
                  <td className="td text-right">{admin && <button className="text-xs text-bad hover:underline" onClick={() => excluir(x.id)}>Excluir</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {dados && dados.total === 0 && <div className="mt-3 text-sm text-muted">Catálogo vazio. Ele se forma quando você consulta planilhas ou XMLs em "Vários produtos".</div>}
    </div>
  )
}

const quando = (s) => (s ? `${s.slice(8, 10)}/${s.slice(5, 7)}/${s.slice(0, 4)} ${s.slice(11, 16)}` : '')

function Listas({ atual, versao, ocupado, aoReanalisar, aoExcluir }) {
  const [listas, setListas] = useState([])
  const [aberto, setAberto] = useState(false)
  const [apagar, setApagar] = useState(null)
  useEffect(() => { api.get('/api/ncm/lotes').then(setListas).catch(() => {}) }, [versao])
  if (!listas.length) return null
  const mostrar = aberto ? listas : listas.slice(0, 5)
  return (
    <div className="mt-4 rounded-lg border border-line">
      <div className="flex items-center justify-between border-b border-line bg-slate-50 px-4 py-2">
        <div className="text-sm font-semibold text-navy">Listas analisadas ({listas.length})</div>
        <div className="text-xs text-muted">Analise de novo com as regras atualizadas, sem importar outra vez.</div>
      </div>
      <table className="w-full text-sm">
        <tbody>
          {mostrar.map((l) => {
            const duv = (l.por_situacao['Conferir descrição'] || 0) + (l.por_situacao['Escolher entre opções'] || 0)
            return (
              <tr key={l.lote} className={`border-b border-line last:border-0 ${l.lote === atual ? 'bg-gold-100/40' : ''}`}>
                <td className="px-4 py-2"><div className="font-medium text-navy">{l.nome}</div>
                  <div className="text-xs text-muted">Importada em {quando(l.criado_em)}{l.analisado_em !== l.criado_em ? ` · analisada em ${quando(l.analisado_em)}` : ''}</div></td>
                <td className="px-2 py-2 text-xs text-muted">{l.produtos.toLocaleString('pt-BR')} produtos{duv ? <span className="text-warn"> · {duv} para conferir</span> : <span className="text-ok"> · tudo certo</span>}</td>
                <td className="px-4 py-2 text-right whitespace-nowrap">
                  {apagar === l.lote ? (
                    <span className="text-xs">Excluir esta lista?{' '}
                      <button className="font-semibold text-bad" onClick={async () => { await aoExcluir(l.lote); setApagar(null); setListas((x) => x.filter((y) => y.lote !== l.lote)) }}>Sim, excluir</button>{' · '}
                      <button className="text-muted" onClick={() => setApagar(null)}>Não</button></span>
                  ) : (
                    <>
                      <button className="btn-ghost !px-2.5 !py-1 text-xs" disabled={ocupado} onClick={() => aoReanalisar(l.lote)}><Icon name="atualizar" />{l.lote === atual ? 'Analisar de novo' : 'Abrir e analisar de novo'}</button>
                      <button className="ml-1 rounded p-1.5 text-muted hover:text-bad" title="Excluir lista" disabled={ocupado} onClick={() => setApagar(l.lote)}><Icon name="lixo" /></button>
                    </>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
      {listas.length > 5 && <button className="w-full border-t border-line py-1.5 text-xs text-navy" onClick={() => setAberto(!aberto)}>{aberto ? 'Mostrar menos' : `Ver todas (${listas.length})`}</button>}
    </div>
  )
}

function VariosProdutos({ aoSalvar, remoto, admin }) {
  const [versaoListas, setVersaoListas] = useState(0)
  const [job, setJob] = useState(null)
  const [res, setRes] = useState(null)
  const [erro, setErro] = useState(null)
  const [arrastando, setArrastando] = useState(false)
  const [filtro, setFiltro] = useState('')
  const [escolhas, setEscolhas] = useState({})
  const [salvando, setSalvando] = useState(false)
  const [salvandoLinha, setSalvandoLinha] = useState(null)
  const [msgEscolha, setMsgEscolha] = useState(null)
  const [paraCliente, setParaCliente] = useState(null)
  const [editaNcm, setEditaNcm] = useState({})
  const [previas, setPrevias] = useState({})
  const [abreNotas, setAbreNotas] = useState({})
  const [abreMotivo, setAbreMotivo] = useState({})
  const [sugestoes, setSugestoes] = useState({})
  const sugerir = async (idx) => {
    setEditaNcm((x) => ({ ...x, [idx]: true }))
    setSugestoes((x) => ({ ...x, [idx]: null }))
    try { const lst = await api.post('/api/ncm/sugerir', { lote: res.lote, idx }); setSugestoes((x) => ({ ...x, [idx]: lst })) }
    catch (e) { setSugestoes((x) => ({ ...x, [idx]: [] })) }
  }
  const timers = useRef({})
  const input = useRef()
  const inputPasta = useRef()
  const mudar = (idx, campo, valor) => {
    setEscolhas((e) => {
      const atual = { ...(e[idx] || {}), [campo]: valor }
      if (campo === 'ncm') delete atual.cclasstrib      // NCM novo: o código sai das opções dele
      return { ...e, [idx]: atual }
    })
    if (campo === 'ncm') {
      clearTimeout(timers.current[idx])
      const n = valor.replace(/\D/g, '')
      if (n.length !== 8) { setPrevias((p) => ({ ...p, [idx]: null })); return }
      timers.current[idx] = setTimeout(async () => {
        try {
          const pv = await api.post('/api/ncm/previa', { lote: res.lote, idx, ncm: n })
          setPrevias((p) => ({ ...p, [idx]: pv }))
          const sug = pv.sugestao?.cclasstrib
          if (pv.ok && sug && pv.opcoes?.length === 1) setEscolhas((e) => ({ ...e, [idx]: { ...(e[idx] || {}), cclasstrib: sug } }))
        } catch (e) { setPrevias((p) => ({ ...p, [idx]: { ok: false, nivel: 'erro', avisos: [e.message] } })) }
      }, 350)
    }
  }
  const limparLinha = (idx) => {
    clearTimeout(timers.current[idx])
    setEditaNcm((x) => ({ ...x, [idx]: false })); setPrevias((p) => ({ ...p, [idx]: null })); setSugestoes((x) => { const n = { ...x }; delete n[idx]; return n })
    setEscolhas((e) => { const n = { ...e }; delete n[idx]; return n })
  }
  const cancelarNcm = limparLinha   // "Desfazer" e "cancelar": a linha volta ao que estava antes da alteração
  const alterada = (l) => { const e = escolhas[l.idx]; return !!e && (!!(e.ncm || '').replace(/\D/g, '') || (e.cclasstrib != null && e.cclasstrib !== '')) }
  // grava as escolhas pela mesma rota do "Salvar escolhas"; com idx, manda só aquele produto
  const salvarEscolhas = async (so = null) => {
    if (so == null) setSalvando(true); else setSalvandoLinha(so)
    setMsgEscolha(null)
    try {
      const lista = Object.entries(escolhas).filter(([idx]) => so == null || Number(idx) === so)
        .map(([idx, v]) => ({ idx: Number(idx), ...v, ncm: v.ncm ? v.ncm.replace(/\D/g, '') : undefined }))
      const r = await api.post('/api/ncm/escolhas', { lote: res.lote, escolhas: lista })
      const porIdx = Object.fromEntries(r.linhas.map((x) => [x.idx, x]))
      setRes((old) => ({ ...old, linhas: old.linhas.map((l) => (porIdx[l.idx] ? { ...l, ...porIdx[l.idx] } : l)) }))
      if (so == null) { setEscolhas({}); setEditaNcm({}); setPrevias({}); setSugestoes({}) } else limparLinha(so)
      setMsgEscolha({ tipo: 'ok', texto: so == null
        ? `${r.linhas.length} produtos confirmados. Ficam gravados para este cliente: na próxima importação já aparecem como Certo.`
        : `Produto confirmado: ${res.linhas.find((l) => l.idx === so)?.descricao || ''}. Fica gravado para este cliente.` })
    } catch (e) { setMsgEscolha({ tipo: 'erro', texto: e.message }) } finally { if (so == null) setSalvando(false); else setSalvandoLinha(null) }
  }
  const gerarParaCliente = async () => {
    setMsgEscolha(null)
    try {
      if (Object.keys(escolhas).length) await salvarEscolhas()
      const r = await api.post('/api/ncm/planilha-cliente', { lote: res.lote })
      const agora = new Date().toISOString().slice(0, 19).replace('T', ' ')
      setRes((old) => ({ ...old, linhas: old.linhas.map((l) => (aCorrigir(l) ? { ...l, enviado_em: agora, ultimo_errado: null, confirmado: true } : l)) }))
      setParaCliente(r)
      if (remoto) baixarArquivo(r.arquivo)
    } catch (e) { setMsgEscolha({ tipo: 'erro', texto: e.message }) }
  }

  const rodar = async (promessa) => {
    setErro(null); setRes(null)
    try {
      const { job: id } = await promessa
      setJob({ etapa: 'Iniciando', progresso: 0 })
      setRes(await aguardar(id, setJob))
      setFiltro(''); setEscolhas({}); setEditaNcm({}); setParaCliente(null); setMsgEscolha(null)
    } catch (e) { setErro(e.message) } finally { setJob(null); setVersaoListas((v) => v + 1) }
  }
  const reanalisar = (lote) => rodar(api.post(`/api/ncm/lotes/${lote}/reanalisar`))
  const excluir = async (lote) => {
    await api.del(`/api/ncm/lotes/${lote}`)
    if (res?.lote === lote) setRes(null)
  }
  const enviar = (files) => {
    if (!files?.length) return
    const fd = new FormData()
    for (const f of files) fd.append('files', f)
    rodar(api.upload('/api/ncm/lote', fd))
  }
  const escolher = async (tipo) => {
    const { caminhos } = await api.post(`/api/selecionar?tipo=${tipo}`)
    if (caminhos.length) rodar(api.post('/api/ncm/lote/caminhos', { caminhos }))
  }
  const abrir = async () => {
    try {
      const r = await api.post('/api/relatorios/abrir', { nome: res.arquivo })
      if (!r.aberto) baixarArquivo(res.arquivo)
    } catch { baixarArquivo(res.arquivo) }
  }
  const precisa = (l) => (l.ncm !== l.ncm_informado) || (l.usado && !l.confere && (l.situacao === 'Certo' || l.confirmado))
  const reenviar = (l) => l.enviado_em && l.ultimo_errado && l.ultimo_errado > l.enviado_em.slice(0, 10)
  const aCorrigir = (l) => precisa(l) && (!l.enviado_em || reenviar(l))
  const linhas = res ? res.linhas.filter((l) => !filtro || l.situacao === filtro || (filtro === 'nao' && !l.confere)
    || (filtro === 'alerta' && l.alerta_ncm) || (filtro === 'cliente' && aCorrigir(l))
    || (filtro === 'tipo' && ['07', '08', '09'].includes(l.tipo_sped))
    || (filtro === 'cesta' && (l.cesta_nacional || l.cesta_conferir || l.cesta_sc))) : []
  const nEscolhas = Object.keys(escolhas).length

  return (
    <div className="card p-5">
      <div className="mb-3 font-semibold text-navy">Vários produtos</div>
      <div
        onDragOver={(e) => { e.preventDefault(); setArrastando(true) }}
        onDragLeave={() => setArrastando(false)}
        onDrop={(e) => { e.preventDefault(); setArrastando(false); enviar(e.dataTransfer.files) }}
        className={`flex flex-col items-center rounded-lg border-2 border-dashed px-6 py-10 text-center ${arrastando ? 'border-gold bg-gold-100/40' : 'border-line'}`}>
        <Icon name="importar" className="h-7 w-7 text-navy-600" />
        <div className="mt-2 font-semibold text-navy">Arraste a planilha de produtos ou os XMLs</div>
        <div className="mt-1 max-w-xl text-sm text-muted">Planilha do Excel (.xlsx ou .xls) ou .csv com a coluna NCM, e se tiver, código, código de barras (EAN/GTIN), descrição e valor (calcula a CBS e o IBS de 2027). Sem a coluna NCM, o programa usa o NCM dos produtos que já estão no catálogo. Ou XMLs de NF-e/NFC-e (soltos, em pasta ou .zip): o programa refaz o IBS/CBS de cada item como a apuração assistida e compara com a nota. Ou o SPED Fiscal/Contribuições (.txt): usa o cadastro de produtos do cliente (registro 0200).</div>
        <div className="mt-4 flex flex-wrap justify-center gap-2">
          <button className="btn-primary" disabled={!!job} onClick={() => remoto ? input.current.click() : escolher('arquivos')}><Icon name="arquivo" />Escolher arquivos</button>
          <button className="btn-ghost" disabled={!!job} onClick={() => remoto ? inputPasta.current.click() : escolher('pasta')}><Icon name="pasta" />Escolher pasta de XMLs</button>
          <input ref={input} type="file" multiple className="hidden" onChange={(e) => enviar(e.target.files)} />
          <input ref={inputPasta} type="file" multiple webkitdirectory="" directory="" className="hidden" onChange={(e) => enviar(e.target.files)} />
        </div>
      </div>
      <Listas atual={res?.lote} versao={versaoListas} ocupado={!!job} aoReanalisar={reanalisar} aoExcluir={excluir} />
      <div className="mt-4 space-y-4">
        {job && <Progresso job={job} />}
        {erro && <Aviso tipo="erro">{erro}</Aviso>}
        {res && (
          <>
            {res.catalogo && <CartaoCatalogo key={res.arquivo + (res.catalogo.lote || '')} cat={res.catalogo} aoSalvar={aoSalvar} admin={admin} />}
            {res.catalogo?.ncm_do_catalogo > 0 && <Aviso tipo="ok">{res.catalogo.ncm_do_catalogo} produtos sem NCM na planilha tiveram o NCM preenchido pelo catálogo.</Aviso>}
            <div className="grid gap-3 md:grid-cols-4">
              <Kpi rotulo="Produtos" valor={res.produtos.toLocaleString('pt-BR')} detalhe={res.notas ? `${res.notas} notas, ${res.itens} itens` : `${res.itens} linhas`} />
              <Kpi rotulo="Certo" valor={res.por_situacao['Certo'] || 0} />
              <Kpi rotulo="Conferir ou escolher" tom="verificar" valor={(res.por_situacao['Conferir descrição'] || 0) + (res.por_situacao['Escolher entre opções'] || 0)} />
              {res.diferenca_total != null
                ? <Kpi rotulo="Diferença de IBS/CBS (correto − nota)" tom={res.diferenca_total < 0 ? 'verificar' : 'risco'} valor={brl(res.diferenca_total)} detalhe={`${res.divergentes} itens com diferença`} destaque />
                : res.total_referencia != null
                  ? <Kpi rotulo={`CBS + IBS em ${res.ano_referencia}`} valor={brl(res.total_referencia)} detalhe={res.aliquotas.map((a) => `${{ CBS: 'CBS', IBSUF: 'IBS UF', IBSMun: 'IBS Mun.' }[a.tributo]} ${String(a.valor).replace('.', ',')}%`).join(' · ')} destaque />
                  : <Kpi rotulo="NCM inválido" tom="risco" valor={res.por_situacao['NCM inválido'] || 0} />}
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap gap-1.5 text-xs">
                {[['', 'Todos'], ['cesta', 'Cesta básica'], ['Escolher entre opções', 'Escolher'], ['Conferir descrição', 'Conferir'], ['alerta', 'NCM suspeito'], ['NCM inválido', 'NCM inválido'], ['Certo', 'Certo']].concat(res.notas ? [['nao', 'cClassTrib diferente na nota']] : [])
                  .concat((res.linhas || []).some((l) => ['07', '08', '09'].includes(l.tipo_sped)) ? [['tipo', 'Uso e consumo / ativo no SPED']] : [])
                  .concat([['cliente', 'A corrigir no cliente']]).map(([k, t]) => (
                  <button key={k} onClick={() => setFiltro(k)} className={`rounded border px-2.5 py-1 ${filtro === k ? 'border-navy bg-navy text-white' : 'border-line bg-white'}`}>{t}</button>
                ))}
              </div>
              <div className="flex flex-wrap gap-2">
                <button className="btn-primary" disabled={!nEscolhas || salvando} onClick={() => salvarEscolhas()}>{salvando ? 'Salvando...' : `Salvar escolhas${nEscolhas ? ` (${nEscolhas})` : ''}`}</button>
                <button className="btn-ghost" onClick={gerarParaCliente}><Icon name="excel" />Gerar planilha para o cliente</button>
                <button className="btn-ghost" disabled={!!job} onClick={() => reanalisar(res.lote)}><Icon name="atualizar" />Analisar de novo</button>
                <button className="btn-gold" onClick={abrir}><Icon name="excel" />Abrir planilha completa</button>
              </div>
            </div>
            {msgEscolha && <Aviso tipo={msgEscolha.tipo}>{msgEscolha.texto}</Aviso>}
            {paraCliente && <ParaCliente r={paraCliente} remoto={remoto} />}
            <p className="text-xs text-muted">Escolha o cClassTrib certo na coluna da tabela (ou clique no NCM para corrigir) e salve: um produto por vez, no botão Salvar da linha, ou todos de uma vez em Salvar escolhas. Desfazer volta a linha ao que estava. A escolha fica gravada para este cliente, e a planilha para o cliente traz o que ele precisa mudar no sistema dele.</p>
            <TabelaRolavel className="rounded-md border border-line">
              <table className="w-full">
                <thead className="bg-navy-50"><tr>
                  <th className="th">Código</th><th className="th">Código de barras</th><th className="th">Descrição</th><th className="th">NCM</th><th className="th">Situação</th>
                  <th className="th">cClassTrib</th><th className="th">Tratamento</th>{res.notas > 0 && <th className="th">Na nota</th>}
                </tr></thead>
                <tbody>
                  {linhas.map((l, i) => (
                    <React.Fragment key={i}>
                    <tr>
                      <td className="td num">{l.codigo}</td>
                      <td className="td num text-xs">{l.cod_barras}</td>
                      <td className="td min-w-[180px]">{l.descricao}
                        {l.notas_total > 0 && <div className="mt-1">
                          <button className="text-[11px] text-navy underline decoration-dotted" onClick={() => setAbreNotas((x) => ({ ...x, [l.idx]: !x[l.idx] }))}>
                            {abreNotas[l.idx] ? 'esconder notas' : `ver notas (${l.notas_total})`}</button>
                          {abreNotas[l.idx] && <div className="mt-1 max-h-40 overflow-y-auto rounded border border-line bg-slate-50 p-1.5 text-[11px] leading-5">
                            {l.notas.map((n, j) => <div key={j}><b>NF {n.numero}</b>{n.serie ? `/${n.serie}` : ''} · {n.tipo} · {n.data ? `${n.data.slice(8, 10)}/${n.data.slice(5, 7)}/${n.data.slice(0, 4)}` : ''} · {n.participante}</div>)}
                            {l.notas_total > l.notas.length && <div className="text-muted">e mais {l.notas_total - l.notas.length} (todas na planilha para o cliente)</div>}
                          </div>}
                        </div>}
                        {['07', '08', '09'].includes(l.tipo_sped) && <div className="mt-1"><span className="chip bg-red-50 text-bad border border-red-200" title="Tipo do item no cadastro do SPED (registro 0200). Se o cliente vende este produto, o tipo certo é 00 - Mercadoria para revenda.">SPED: {l.tipo_sped} - {l.tipo_sped_nome}</span></div>}
                        {(l.cesta_nacional || l.cesta_conferir || l.cesta_sc) && <div className="mt-1 flex flex-wrap gap-1">
                          {l.cesta_nacional && <span className="chip bg-green-100 text-ok">Cesta Básica Nacional</span>}
                          {l.cesta_conferir && <span className="chip bg-green-50 text-ok border border-green-200" title="O Anexo I da LC 214 cita este NCM, com uma condição de produto (próprio para consumo). Confira e confirme a escolha.">Cesta Nacional · conferir</span>}
                          {l.cesta_sc && <span className="chip bg-gold-100 text-navy" title={l.cesta_sc}>ICMS SC: 7%</span>}
                        </div>}</td>
                      <td className={`td num ${l.alerta_ncm ? 'text-bad' : ''}`}>
                        {editaNcm[l.idx]
                          ? <div className="min-w-[230px]">
                              <div className="flex items-center gap-1">
                                <input className="input num !w-28 !px-2 !py-1" autoFocus placeholder="NCM novo" value={escolhas[l.idx]?.ncm ?? ''}
                                  onChange={(e) => mudar(l.idx, 'ncm', e.target.value)} />
                                <button className="text-[11px] text-muted hover:text-bad" onClick={() => cancelarNcm(l.idx)}>cancelar</button>
                              </div>
                              {sugestoes[l.idx] === undefined
                                ? <button className="mt-1 text-[11px] font-semibold text-navy underline" onClick={() => sugerir(l.idx)}>Sugerir NCM</button>
                                : sugestoes[l.idx] === null ? <div className="mt-1 text-[11px] text-muted">procurando...</div>
                                : sugestoes[l.idx].length === 0 ? <div className="mt-1 text-[11px] text-muted">Sem sugestão pela descrição: digite o NCM.</div>
                                : <div className="mt-1 max-h-44 overflow-y-auto rounded border border-navy-100 bg-white text-left font-sans">
                                    <div className="border-b border-line bg-navy-50 px-2 py-1 text-[10px] font-semibold uppercase tracking-wide text-muted">Sugestões (clique para usar)</div>
                                    {sugestoes[l.idx].map((g) => (
                                      <button key={g.ncm} title={g.motivo} onClick={() => mudar(l.idx, 'ncm', g.ncm)}
                                        className={`block w-full border-b border-line px-2 py-1 text-left text-[11px] leading-4 last:border-0 hover:bg-gold-100 ${escolhas[l.idx]?.ncm === g.ncm ? 'bg-gold-100' : ''}`}>
                                        <b className="num">{g.ncm_fmt}</b> · {g.descricao}<span className="block text-muted">{g.tratamento} · {g.motivo}</span>
                                      </button>))}
                                  </div>}
                              {previas[l.idx] && <div className={`mt-1 rounded border p-1.5 text-left font-sans text-[11px] leading-4 ${previas[l.idx].nivel === 'erro' ? 'border-red-200 bg-red-50 text-bad' : previas[l.idx].nivel === 'atencao' ? 'border-amber-200 bg-amber-50 text-amber-900' : 'border-green-200 bg-green-50 text-ok'}`}>
                                {previas[l.idx].nivel === 'atencao' && <div className="mb-0.5 font-semibold">Atenção: confira antes de salvar</div>}
                                {previas[l.idx].ncm_descricao && <div className="mb-0.5 italic">{previas[l.idx].ncm_descricao}</div>}
                                {previas[l.idx].avisos.map((a, j) => <div key={j}>• {a}</div>)}
                              </div>}
                            </div>
                          : <div>
                              <button className="num underline decoration-dotted hover:text-navy" title="Trocar o NCM (mesmo que a análise diga que está certo)" onClick={() => setEditaNcm((x) => ({ ...x, [l.idx]: true }))}>{fmtNcm(l.ncm)} <span className="text-[10px] no-underline">✎</span></button>
                              {(l.situacao === 'NCM inválido' || l.alerta_ncm) && <button className="mt-1 block rounded bg-navy px-2 py-0.5 font-sans text-[11px] font-semibold text-white hover:bg-navy-700" onClick={() => sugerir(l.idx)}>Sugerir NCM</button>}
                            </div>}
                        {l.ncm !== l.ncm_informado && <div className="text-[10px] text-muted">era {fmtNcm(l.ncm_informado)}</div>}
                        {l.ncm_catalogo && <div className="text-[10px] text-muted">do catálogo</div>}
                      </td>
                      <td className="td"><span className={`chip ${SIT_TXT[l.situacao]}`}>{l.situacao}</span>{l.confirmado && <div className="mt-1 text-[10px] text-ok">confirmado</div>}
                        {l.enviado_em && <div className={`mt-1 text-[10px] ${reenviar(l) ? 'font-semibold text-bad' : 'text-muted'}`}>{reenviar(l) ? 'enviado, mas voltou errado' : `enviado ${l.enviado_em.slice(8, 10)}/${l.enviado_em.slice(5, 7)}`}</div>}</td>
                      <td className="td num">
                        {escolhas[l.idx]?.ncm
                          ? (previas[l.idx]?.ok && previas[l.idx].opcoes?.length
                            ? <select className="max-w-[190px] rounded border border-gold bg-gold-100 px-1 py-1 text-sm font-semibold"
                                value={escolhas[l.idx]?.cclasstrib ?? ''} onChange={(e) => mudar(l.idx, 'cclasstrib', e.target.value)}>
                                {!escolhas[l.idx]?.cclasstrib && <option value="">escolher...</option>}
                                {previas[l.idx].opcoes.map((o) => <option key={o.cclasstrib} value={o.cclasstrib} title={o.descricao}>{o.rotulo}</option>)}
                              </select>
                            : <span className="text-xs text-muted">pelo NCM novo</span>)
                          : l.opcoes?.length
                            ? <select className={`max-w-[190px] rounded border px-1 py-1 text-sm font-semibold ${escolhas[l.idx]?.cclasstrib ? 'border-gold bg-gold-100' : 'border-line'}`}
                                value={escolhas[l.idx]?.cclasstrib ?? l.cclasstrib ?? ''} onChange={(e) => mudar(l.idx, 'cclasstrib', e.target.value)}>
                                {!l.cclasstrib && <option value="">escolher...</option>}
                                {l.opcoes.map((o) => <option key={o.cclasstrib} value={o.cclasstrib} title={o.descricao}>{o.rotulo}</option>)}
                              </select>
                            : <span className="font-semibold">{l.cclasstrib || '—'}</span>}
                        {alterada(l) && <div className="mt-1.5 flex gap-1 font-sans">
                          <button className="rounded bg-navy px-2 py-0.5 text-[11px] font-semibold text-white hover:bg-navy-700 disabled:opacity-50"
                            title="Grava só este produto (o mesmo que o Salvar escolhas faz)"
                            disabled={salvando || salvandoLinha != null || previas[l.idx]?.ok === false}
                            onClick={() => salvarEscolhas(l.idx)}>{salvandoLinha === l.idx ? 'Salvando...' : 'Salvar'}</button>
                          <button className="rounded border border-line bg-white px-2 py-0.5 text-[11px] text-muted hover:text-bad"
                            title="Volta a linha ao NCM e ao cClassTrib que estavam antes" disabled={salvandoLinha === l.idx}
                            onClick={() => limparLinha(l.idx)}>Desfazer</button>
                        </div>}
                      </td>
                      <td className="td text-xs">{l.reducao == null ? '' : red({ reducao_cbs: l.reducao })}</td>
                      {res.notas > 0 && <td className={`td num ${l.confere ? '' : 'font-semibold text-bad'}`}>{l.usado || '—'}</td>}
                    </tr>
                    {l.conferir && (
                      <tr><td colSpan={res.notas > 0 ? 8 : 7} className="border-0 px-3 pb-2.5 pt-0 text-xs text-muted">
                        <button className="text-navy underline decoration-dotted" onClick={() => setAbreMotivo((x) => ({ ...x, [l.idx]: !x[l.idx] }))}>
                          {abreMotivo[l.idx] ? 'esconder o que conferir' : 'o que conferir / base legal'}</button>
                        {abreMotivo[l.idx] && <div className="mt-1 rounded bg-slate-50 p-2 leading-5">{l.conferir}</div>}
                      </td></tr>
                    )}
                    </React.Fragment>
                  ))}
                </tbody>
              </table>
            </TabelaRolavel>
            {res.produtos > res.linhas.length && <div className="p-3 text-xs text-muted">Mostrando {res.linhas.length} de {res.produtos} produtos. A lista completa está na planilha.</div>}
          </>
        )}
      </div>
    </div>
  )
}

export default function ConsultaNcm({ remoto, admin = true }) {
  const [tabela, setTabela] = useState(null)
  const [versaoCat, setVersaoCat] = useState(0)
  useEffect(() => { api.get('/api/ncm/tabela').then(setTabela).catch(() => {}) }, [])
  return (
    <>
      <Titulo sub="Tributação de IBS, CBS e Imposto Seletivo de qualquer NCM, pela tabela oficial da Calculadora de Tributos da Receita Federal.">
        Consulta de NCM (Reforma Tributária)
      </Titulo>
      <div className="space-y-6">
        <UmProduto tabela={tabela} />
        <VariosProdutos aoSalvar={() => setVersaoCat((v) => v + 1)} remoto={remoto} admin={admin} />
        <Catalogo versao={versaoCat} admin={admin} />
      </div>
    </>
  )
}
