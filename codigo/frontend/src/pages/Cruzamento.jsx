import React, { useEffect, useMemo, useState } from 'react'
import { api, brl, cnpj, competencia } from '../api'
import { Ajuda, Aviso, Icon, Kpi, TabelaRolavel, Titulo } from '../ui'
import { ArquivoGerado, baixar } from './Analise'
import { QuadroValidacao } from './ValidarSped'

const GRAV = { ALTA: ['Alta', 'bg-red-50 text-bad'], MEDIA: ['Média', 'bg-amber-50 text-warn'], BAIXA: ['Baixa', 'bg-navy-50 text-muted'] }
const POR_PAGINA = 100

const dataBR = (d) => (d && d.length >= 10 ? `${d.slice(8, 10)}/${d.slice(5, 7)}/${d.slice(0, 4)}` : d || '')
const valor = (v) => (typeof v === 'number' ? v.toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 4 }) : (v ?? '—'))

// Textos dos balões de ajuda da conferência dos totais (linguagem simples).
const AJUDA_TITULO = {
  saidas: 'Notas que o cliente emitiu (vendas, devoluções, remessas). Aqui o SPED tem de bater com o SEFAZ: qualquer diferença é erro do SPED.',
  entradas: 'Notas que o cliente recebeu de fornecedores. Nem sempre batem no mês, porque a nota entra no SPED no mês em que a mercadoria chegou. As linhas abaixo mostram de onde vem cada diferença.',
}
const AJUDA_FONTE = {
  SEFAZ: 'O que existe no SEFAZ: as notas autorizadas no mês, lidas dos XMLs ou da planilha que você importou. Quando aparece "não importado", não há com o que comparar e o sistema só mostra o SPED.',
  SPED: 'O que o arquivo SPED do cliente declarou no mês.',
  'Diferença (SPED − SEFAZ)': 'SPED menos SEFAZ. Negativo: falta no SPED. Positivo: o SPED tem a mais. Zero: bate.',
}
const AJUDA_GRUPO = {
  divergente: {
    saidas: 'A nota está no SPED e no SEFAZ, mas com valores diferentes. Vale o que está na nota. ICMS positivo: o SPED debitou a mais. Negativo: debitou a menos. Clique para ver nota a nota.',
    entradas: 'A nota está no SPED e no SEFAZ, mas com valores diferentes. Vale o que está na nota. ICMS positivo: o cliente tomou crédito acima do destacado na nota, o que dá malha. Negativo: tomou crédito a menos. Clique para ver nota a nota.',
  },
  nao_lancada: {
    saidas: 'Notas que o cliente emitiu e que não estão em nenhum SPED. É imposto que deixou de ser declarado: precisam ser lançadas.',
    entradas: 'Notas que fornecedores emitiram para o cliente e que não estão em nenhum SPED. Se a mercadoria chegou no mês, lance (é crédito do cliente). Se chegou no mês seguinte, ela entra no SPED do mês seguinte. Se o cliente não reconhece a compra, manifeste o desconhecimento no SEFAZ.',
  },
  outro_mes: {
    saidas: 'Notas emitidas neste mês, mas lançadas no SPED de outro mês. Na saída, a nota tem de ir no mês em que foi emitida.',
    entradas: 'Notas emitidas neste mês e lançadas no SPED de outro mês (a mercadoria chegou depois). É normal: a entrada vale pela data de chegada.',
  },
  emitida_antes: {
    saidas: 'Notas emitidas em outro mês, mas lançadas neste. Na saída, a nota tem de ir no mês em que foi emitida.',
    entradas: 'Notas emitidas em meses anteriores que chegaram neste mês. É normal: a entrada vale pela data de chegada. Só aparecem aqui para fechar a conta.',
  },
  sem_sefaz: {
    saidas: 'Estão no SPED, mas não aparecem nos XMLs ou na planilha do SEFAZ. Confira se o download do SEFAZ está completo, se a nota foi cancelada ou denegada, ou se a chave está errada.',
    entradas: 'Estão no SPED, mas não aparecem nos XMLs ou na planilha do SEFAZ. Confira se o download do SEFAZ está completo, se a nota foi cancelada, ou se a chave foi digitada errada.',
  },
}
const AJUDA_ICMS = {
  'Débitos (documentos)': 'ICMS das vendas do mês. Negativo: o SPED debitou menos do que as notas mostram (falta imposto). Positivo: debitou a mais.',
  'Créditos (documentos)': 'ICMS das compras que o cliente abateu. Positivo: crédito acima do destacado nas notas, o que dá malha. Negativo: crédito que o cliente deixou de aproveitar.',
  'ICMS a recolher (E110)': 'O imposto a pagar no mês: débitos menos créditos, mais ou menos os ajustes. Negativo: pelo SPED, o cliente vai pagar menos do que as notas indicam. É o número que o fisco cobra.',
  'Saldo credor a transportar': 'Crédito que sobra para o mês seguinte quando os créditos passam os débitos.',
}

const num2 = (v) => (v == null ? '—' : (Math.abs(v) < 0.005 ? 0 : v).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 }))

// Totais do mês: SPED x SEFAZ. Saídas têm de bater; nas entradas a diferença é explicada pelas datas de lançamento.
function Totais({ id, mes }) {
  const [c, setC] = useState(null)
  const [aberto, setAberto] = useState(null)
  useEffect(() => { setC(null); if (mes) api.get(`/api/empresas/${id}/conferencia?periodo=${mes}`).then(setC).catch(() => {}) }, [id, mes])
  if (!c || !c.saidas) return null
  const Tabela = ({ chave, titulo }) => (
    <div className="mb-4">
      <div className="mb-1 text-sm font-semibold text-navy">{titulo}<Ajuda>{AJUDA_TITULO[chave]}</Ajuda></div>
      <table className="w-full text-xs">
        <thead><tr className="bg-navy-50 text-left text-muted">
          <th className="px-3 py-1.5">Modelo</th><th>Fonte</th><th className="text-right">Notas</th><th className="text-right">Valor</th>
          <th className="text-right">Base ICMS</th><th className="text-right">ICMS</th><th className="text-right">ICMS-ST</th><th className="pl-4">Situação</th>
        </tr></thead>
        <tbody>
          {c[chave].linhas.map((l) => [['SEFAZ', l.sefaz], ['SPED', l.sped], ['Diferença (SPED − SEFAZ)', l.dif]].map(([f, t], i) => (
            <tr key={l.modelo + f} className={`${i === 0 ? 'border-t border-line' : ''} ${f.startsWith('Diferença') ? 'font-semibold' : ''}`}>
              <td className="px-3 py-1">{i === 0 ? l.modelo : ''}</td><td>{f}<Ajuda>{AJUDA_FONTE[f]}</Ajuda></td>
              {t ? <>
                <td className="num text-right">{t.n}</td><td className="num text-right">{num2(t.vl)}</td><td className="num text-right">{num2(t.bc)}</td>
                <td className="num text-right">{num2(t.icms)}</td><td className="num text-right">{num2(t.st)}</td>
              </> : <td colSpan={5} className="text-muted">{f === 'SEFAZ' ? 'XML/planilha do SEFAZ não importado' : ''}</td>}
              <td className="pl-4">{i === 1 && l.bate === true && <span className="chip bg-green-50 text-ok">Bate</span>}
                {i === 1 && l.bate === false && <span className={`chip ${chave === 'saidas' ? 'bg-red-50 text-bad' : 'bg-amber-50 text-warn'}`}>{chave === 'saidas' ? 'Não bate' : 'Diferença explicada abaixo'}</span>}
                {i === 1 && l.bate === false && <Ajuda lado="direita">{chave === 'saidas' ? 'O SPED não bate com o SEFAZ nas saídas. As linhas abaixo mostram quais notas causam a diferença.' : 'Nas entradas a diferença é esperada. As linhas abaixo somam exatamente a diferença e dizem o motivo de cada parte.'}</Ajuda>}</td>
            </tr>
          )))}
        </tbody>
      </table>
      {c[chave].composicao.map((g) => g.itens.map((it) => {
        const k = `${chave}${g.modelo}${it.codigo}`
        return (
          <div key={k} className="border-b border-line text-xs">
            <button className="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-navy-50/60" onClick={() => setAberto(aberto === k ? null : k)}>
              <span className="text-muted">{aberto === k ? '▾' : '▸'}</span>
              <span className="flex-1">{g.modelo}: {it.titulo}{AJUDA_GRUPO[it.codigo] && <Ajuda>{AJUDA_GRUPO[it.codigo][chave]}</Ajuda>}</span>
              <span className="num w-16 text-right">{it.total.n}</span><span className="num w-28 text-right">{num2(it.total.vl)}</span>
              <span className="num w-24 text-right">ICMS {num2(it.total.icms)}</span>
            </button>
            {aberto === k && (
              <table className="mb-2 ml-8 w-[calc(100%-2rem)]">
                <tbody>{it.notas.slice(0, 100).map((n, j) => (
                  <tr key={j} className="border-t border-line/60"><td className="num py-0.5">{n.numero}</td><td className="num">{dataBR(n.data)}</td>
                    <td className="num">{cnpj(n.participante)}</td><td className="num text-right">{num2(n.vl)}</td><td className="num text-right">{num2(n.icms)}</td>
                    <td className="pl-3 text-muted">{n.detalhe}</td></tr>
                ))}</tbody>
              </table>
            )}
          </div>
        )
      }))}
    </div>
  )
  const a = c.apuracao
  return (
    <div className="card mb-6 p-5">
      <div className="mb-1 font-semibold text-navy">Conferência dos totais de {competencia(mes)}: EFD ICMS/IPI x SEFAZ</div>
      <p className="mb-3 text-xs text-muted">Saídas: o SPED tem de bater com o SEFAZ. Entradas: a diferença vem das notas lançadas em outro mês e das divergências, nota a nota (clique para ver).</p>
      {c.avisos.map((x, i) => <div key={i} className="mb-1 text-xs text-warn">{x}</div>)}
      <Tabela chave="saidas" titulo="Saídas" />
      <Tabela chave="entradas" titulo="Entradas" />
      {a && (
        <div>
          <div className="mb-1 text-sm font-semibold text-navy">ICMS do mês<Ajuda>Quanto de ICMS o SPED declara e quanto deveria declarar pelas notas do SEFAZ. A última coluna mostra a diferença.</Ajuda></div>
          <table className="w-full max-w-2xl text-xs">
            <thead><tr className="bg-navy-50 text-left text-muted"><th className="px-3 py-1.5" /><th className="text-right">No SPED</th><th className="text-right">Esperado pelo SEFAZ<Ajuda lado="direita">Calculado pelas notas do SEFAZ. Notas sem XML (por exemplo, NFC-e sem planilha importada) entram pelo valor do SPED.</Ajuda></th><th className="pr-3 text-right">Diferença (SPED − SEFAZ)</th></tr></thead>
            <tbody>
              {[['Débitos (documentos)', a.sped.debitos_documentos, a.sefaz.debitos], ['Créditos (documentos)', a.sped.creditos_documentos, a.sefaz.creditos],
                ['ICMS a recolher (E110)', a.sped.recolher, a.sefaz.recolher], ['Saldo credor a transportar', a.sped.saldo_credor, a.sefaz.saldo_credor]].map(([r, x, y]) => (
                <tr key={r} className="border-t border-line"><td className="px-3 py-1">{r}<Ajuda>{AJUDA_ICMS[r]}</Ajuda></td><td className="num text-right">{num2(x)}</td><td className="num text-right">{num2(y)}</td>
                  <td className={`num pr-3 text-right font-semibold ${x != null && y != null && Math.abs(x - y) > 0.05 ? 'text-bad' : ''}`}>{x != null && y != null ? num2(x - y) : '—'}</td></tr>
              ))}
            </tbody>
          </table>
          <div className="mt-1 text-xs text-muted"><Ajuda>De onde vem a diferença do ICMS. Crédito acima do destacado: crédito que o SPED tomou a mais que as notas. Débito de saídas não lançadas: imposto das vendas que ficaram fora do SPED. Sem XML: valores que o sistema não pôde conferir e aceitou como estão no SPED.</Ajuda> Crédito lançado acima do destacado: {brl(a.credito_acima_destacado)} · débito de saídas autorizadas e não lançadas: {brl(a.debito_saidas_nao_lancadas)} · sem XML do SEFAZ (vale o SPED): débitos {brl(a.sem_xml.debitos)}, créditos {brl(a.sem_xml.creditos)}</div>
        </div>
      )}
    </div>
  )
}

// mesma regra do programa (ajuste_sped): a opção de correção de cada inconsistência
const opcaoDe = (a) => (a.codigo === 'SO_NO_SEFAZ' && a.gravidade !== 'ALTA' ? 'SO_NO_SEFAZ_FIM_MES'
  : a.codigo === 'ICMS_ST_DIVERGENTE' && a.operacao === 'Entrada' ? 'ICMS_ST_ENTRADA' : a.codigo)

// Quais arquivos entram no cruzamento: o mesmo cliente (CNPJ) e o mesmo mês, com alerta do que não confere
function Fontes({ f }) {
  if (!f) return null
  return (
    <div className={`card mb-6 p-5 ${f.tudo_ok ? '' : 'border-red-200'}`}>
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
        <div className={`font-semibold ${f.tudo_ok ? 'text-navy' : 'text-bad'}`}>
          {f.tudo_ok ? '✓ ' : '⚠ '}Arquivos deste cruzamento: {f.cliente} · CNPJ {cnpj(f.cnpj)} · {competencia(f.periodo)}
        </div>
        <div className="text-xs text-muted">Só entram notas do SEFAZ emitidas no mês e do mesmo CNPJ do SPED</div>
      </div>
      <ul className="mb-3 space-y-0.5 text-sm">
        {f.checks.map((c, i) => <li key={i} className={c.ok ? 'text-ok' : 'text-bad'}>{c.ok ? '✓' : '⚠'} {c.texto}</li>)}
      </ul>
      <table className="w-full text-xs">
        <thead><tr className="bg-navy-50 text-left text-muted">
          <th className="px-3 py-1.5">Fonte</th><th>Arquivo</th><th>CNPJ</th><th>Período / datas</th><th className="text-right">Notas</th><th className="pl-4">Situação</th>
        </tr></thead>
        <tbody>
          {f.sped.map((s, i) => (
            <tr key={'s' + i} className="border-t border-line">
              <td className="px-3 py-1">SPED · {s.tipo}</td><td className="max-w-[260px] truncate" title={s.nome}>{s.nome}</td><td className="num">{cnpj(s.cnpj)}</td>
              <td className="num">{dataBR(s.inicio)} a {dataBR(s.fim)}</td><td className="num text-right">{s.notas}</td>
              <td className="pl-4">{s.assinado ? <span className="chip bg-green-50 text-ok">transmitido</span> : <span className="chip bg-amber-50 text-warn">sem assinatura</span>}</td>
            </tr>
          ))}
          {f.sefaz.map((g, i) => (
            <tr key={'x' + i} className="border-t border-line">
              <td className="px-3 py-1">SEFAZ · {g.modelo} {g.operacao.toLowerCase()}</td><td className="max-w-[260px] truncate" title={g.arquivo}>{g.arquivo}</td>
              <td className="num">{g.cnpj ? cnpj(g.cnpj) : '—'}</td><td className="num">{dataBR(g.inicio)} a {dataBR(g.fim)}</td>
              <td className="num text-right">{g.notas}{g.canceladas ? ` (${g.canceladas} canc.)` : ''}</td>
              <td className="pl-4">{g.mesmo_cnpj ? <span className="chip bg-green-50 text-ok">mesmo CNPJ</span> : <span className="chip bg-red-50 text-bad">outro CNPJ</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Corrigir({ id, d, periodo }) {
  const [opcoes, setOpcoes] = useState([])
  const [sel, setSel] = useState(null)
  const [gerando, setGerando] = useState(false)
  const [res, setRes] = useState(null)
  const [erro, setErro] = useState(null)
  const mes = periodo || (d.meses.length === 1 ? d.meses[0] : '')
  const icms = d.inconsistencias.filter((a) => a.escrituracao === 'EFD ICMS/IPI')
  const qtd = useMemo(() => {
    const c = {}
    for (const a of icms) c[opcaoDe(a)] = (c[opcaoDe(a)] || 0) + 1
    return c
  }, [d])
  useEffect(() => {
    api.get('/api/cruzamento/opcoes').then((o) => { setOpcoes(o); setSel(new Set(o.filter((x) => x.padrao).map((x) => x.codigo))) })
  }, [])
  if (!icms.length || !sel) return null
  const visiveis = opcoes.filter((o) => qtd[o.codigo])
  const marcar = (c) => setSel((s) => { const n = new Set(s); if (n.has(c)) n.delete(c); else n.add(c); return n })
  const gerar = async () => {
    setGerando(true); setErro(null); setRes(null)
    try {
      const r = await api.post(`/api/empresas/${id}/cruzamento/corrigir`, { periodo: mes, opcoes: [...sel] })
      baixar(r.sped); setTimeout(() => baixar(r.relatorio), 800)
      setRes(r)
    } catch (e) { setErro(e.message) } finally { setGerando(false) }
  }
  return (
    <div className="card mb-6 p-5">
      <div className="mb-1 font-semibold text-navy">Corrigir SPED pelo SEFAZ (EFD ICMS/IPI)</div>
      <p className="mb-3 text-sm text-muted">
        Gera uma cópia da EFD ICMS/IPI com as notas e os itens iguais aos XMLs, para importar no sistema contábil antes
        de transmitir. O arquivo importado não muda. Desmarque o que não quiser corrigir.
      </p>
      <div className="grid gap-x-6 gap-y-1.5 text-sm md:grid-cols-2">
        {visiveis.map((o) => (
          <label key={o.codigo} className="flex cursor-pointer items-start gap-2">
            <input type="checkbox" className="mt-1" checked={sel.has(o.codigo)} onChange={() => marcar(o.codigo)} />
            <span>{o.titulo} <span className="num text-muted">({qtd[o.codigo]})</span></span>
          </label>
        ))}
      </div>
      {qtd.SO_NO_SPED ? <div className="mt-2 text-xs text-muted">Notas só no SPED ({qtd.SO_NO_SPED}) não são apagadas: confira se falta o XML.</div> : null}
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button className="btn-gold" disabled={gerando || !mes} onClick={gerar}><Icon name="play" />{gerando ? 'Gerando...' : 'Gerar SPED corrigido'}</button>
        {!mes && <span className="text-sm text-warn">Escolha o mês no alto da página.</span>}
        {mes && <span className="text-sm text-muted">Competência {competencia(mes)}</span>}
      </div>
      {erro && <div className="mt-3"><Aviso tipo="erro">{erro}</Aviso></div>}
      {res && (
        <div className="mt-4 space-y-2">
          <Aviso tipo="ok">
            <b>{res.sped.nome}</b> e o relatório <b>{res.relatorio.nome}</b> foram salvos na pasta <b>Downloads</b>
            {res.sped.caminho ? <> (cópia em {res.sped.caminho.replace(/[\\/][^\\/]*$/, '')})</> : null}.
            {' '}{res.notas_alteradas} nota(s) alterada(s), {res.alteracoes} alteração(ões); ICMS: débitos {brl(res.delta_debitos)}, créditos {brl(res.delta_creditos)}.
            {res.nao_corrigido > 0 && <> {res.nao_corrigido} ponto(s) não corrigido(s): veja a aba "Não corrigido" do relatório.</>}
          </Aviso>
          {res.avisos.map((a, i) => <Aviso key={i}>{a}</Aviso>)}
          <QuadroValidacao v={res.validacao} titulo="O arquivo corrigido passou pela validação no padrão do PVA" />
        </div>
      )}
    </div>
  )
}

// Cruzamento SPED x SEFAZ: a escrituração do cliente contra as notas autorizadas (XML ou planilha do DF-e)
export default function Cruzamento({ id, ir }) {
  const [periodo, setPeriodo] = useState('ultimo')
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
    try { const r = await api.post(`/api/empresas/${id}/cruzamento/abrir`, { periodo: d?.periodo || null }); baixar(r); setArquivo(r) }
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
          <select className="input !w-auto !py-1.5" value={d?.periodo || ''} onChange={(e) => setPeriodo(e.target.value)}>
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
          <Fontes f={d.fontes} />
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

          <Totais id={id} mes={d.periodo || d.meses[0]} />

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

          <Corrigir id={id} d={d} periodo={d.periodo} />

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
                    <th>Item</th><th>Produto</th><th>Campo</th><th className="text-right">No SPED</th><th className="text-right">No SEFAZ</th><th className="pr-5 text-right">Diferença (SPED − SEFAZ)</th>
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
