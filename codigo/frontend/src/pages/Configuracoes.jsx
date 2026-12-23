import React, { useEffect, useState } from 'react'
import { api, dataHora } from '../api'
import { Aviso, Icon, Titulo } from '../ui'
import { Rede, TrocarSenha, Usuarios } from './Acesso'

// Pasta com uma cópia do que é importado e gerado, para o assistente ler sem ninguém mandar arquivo por arquivo
function Copias({ sessao }) {
  const [est, setEst] = useState(null)
  const [erro, setErro] = useState(null)
  useEffect(() => {
    const ler = () => api.get('/api/copias').then(setEst).catch(() => {})
    ler()
    const t = setInterval(ler, 10000)
    return () => clearInterval(t)
  }, [])
  if (!est) return null
  const mudar = (ligada) => api.post('/api/copias', { ligada }).then((r) => { setEst(r); setErro(null) }).catch((e) => setErro(e.message))
  return (
    <div className="card p-5 lg:col-span-2">
      <div className="flex items-center gap-3">
        <div className="font-semibold text-navy">Cópia automática dos arquivos</div>
        <span className={`chip ${est.ligada ? 'bg-green-50 text-ok' : 'bg-navy-50 text-muted'}`}>{est.ligada ? 'Ligada' : 'Desligada'}</span>
      </div>
      <p className="mt-1 text-sm text-muted">Guarda sozinho, em pastas por cliente e mês, uma cópia dos SPEDs, XMLs e planilhas importados, do TXT corrigido e dos relatórios em Excel. É esta a pasta para autorizar no aplicativo Claude, no computador onde o programa está instalado. As cópias ficam só nele.</p>
      <div className="mt-3 rounded-md bg-navy-50 px-3 py-2 font-mono text-xs">{est.pasta}</div>
      {est.ligada && <p className="mt-2 text-sm">{est.arquivos ? <>{est.arquivos} arquivos, {(est.bytes / 1048576).toLocaleString('pt-BR', { maximumFractionDigits: 0 })} MB. Última cópia: {dataHora(new Date(est.ultimo).toISOString())}.</> : 'Nenhum arquivo copiado ainda.'}</p>}
      {est.ligada && est.erro && <div className="mt-3"><Aviso>A última cópia falhou ({est.erro}). A importação e a validação não foram afetadas.</Aviso></div>}
      {erro && <div className="mt-3"><Aviso tipo="erro">{erro}</Aviso></div>}
      <div className="mt-3 flex flex-wrap gap-2">
        <button className={est.ligada ? 'btn-ghost' : 'btn-primary'} onClick={() => mudar(!est.ligada)}>{est.ligada ? 'Desligar a cópia' : 'Ligar a cópia'}</button>
        {sessao.local && <button className="btn-ghost" onClick={() => api.post('/api/copias/abrir').catch((e) => setErro(e.message))}><Icon name="pasta" />Abrir a pasta</button>}
      </div>
      <p className="mt-2 text-xs text-muted">As cópias saem sozinhas depois de {est.meses} meses, ou antes, se passarem de {est.limite_gb} GB. O que você mesmo puser na pasta não é apagado.</p>
    </div>
  )
}

// Captura das NFC-e e NF-e dos clientes de SC pela SEF/SC (web service para contabilistas, com o e-CPF do contador)
function Captura({ admin }) {
  const [est, setEst] = useState(null)
  const [empresas, setEmpresas] = useState([])
  const [cpf, setCpf] = useState('')
  const [erro, setErro] = useState(null)
  useEffect(() => {
    const ler = () => api.get('/api/captura').then((r) => { setEst(r); setCpf((c) => c || r.cpf || '') }).catch(() => {})
    ler()
    api.get('/api/empresas').then((l) => setEmpresas((l || []).filter((e) => (e.uf || 'SC') === 'SC'))).catch(() => {})
    const t = setInterval(ler, 15000)
    return () => clearInterval(t)
  }, [])
  if (!est) return null
  const enviar = (dados) => api.post('/api/captura', dados).then((r) => { setEst(r); setErro(null) }).catch((e) => setErro(e.message))
  const marcada = (c) => est.empresas.includes(c)
  const alternar = (c) => enviar({ empresas: marcada(c) ? est.empresas.filter((x) => x !== c) : [...est.empresas, c] })
  const nome = (c) => (empresas.find((e) => e.cnpj === c) || {}).nome || c
  return (
    <div className="card p-5 lg:col-span-2">
      <div className="flex items-center gap-3">
        <div className="font-semibold text-navy">Captura das NFC-e e NF-e (SEF/SC)</div>
        <span className={`chip ${est.ligada ? 'bg-green-50 text-ok' : 'bg-navy-50 text-muted'}`}>{est.ligada ? 'Ligada' : 'Desligada'}</span>
      </div>
      <p className="mt-1 text-sm text-muted">Baixa sozinho, uma vez por dia, as NFC-e e as NF-e (emitidas e recebidas) dos clientes marcados, pelo serviço da SEF/SC para contabilistas, e importa como XML. A nota chega com até 1 dia de atraso; depois de baixar tudo, a SEF/SC só deixa consultar de novo em 12 horas. Usa o e-CPF A1 do contador instalado no Windows deste servidor (dois cliques no arquivo .pfx, no usuário que abre o programa): o programa não guarda arquivo nem senha. O contador tem de estar vinculado ao cliente no SAT.</p>
      {!est.windows && <div className="mt-3"><Aviso>Este computador não é Windows: a captura só roda no servidor do escritório.</Aviso></div>}
      {admin && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <input className="input w-48" aria-label="CPF do contador" placeholder="CPF do contador" value={cpf} onChange={(e) => setCpf(e.target.value)} />
          <button className="btn-ghost" onClick={() => enviar({ cpf })}>Salvar CPF</button>
          <button className={est.ligada ? 'btn-ghost' : 'btn-primary'} onClick={() => enviar({ ligada: !est.ligada })}>{est.ligada ? 'Desligar a captura' : 'Ligar a captura'}</button>
          {est.ligada && est.windows && <button className="btn-ghost" onClick={() => api.post('/api/captura/agora').then(setEst).catch((e) => setErro(e.message))}>Buscar agora</button>}
        </div>
      )}
      {erro && <div className="mt-3"><Aviso tipo="erro">{erro}</Aviso></div>}
      {admin && empresas.length > 0 && (
        <div className="mt-4">
          <div className="text-sm font-medium">Clientes</div>
          <div className="mt-1 grid gap-1 md:grid-cols-2">
            {empresas.map((e) => (
              <label key={e.cnpj} className="flex items-center gap-2 text-sm">
                <input type="checkbox" className="h-4 w-4 accent-navy" checked={marcada(e.cnpj)} onChange={() => alternar(e.cnpj)} />
                {e.nome || e.cnpj}
              </label>
            ))}
          </div>
        </div>
      )}
      {est.linhas.length > 0 && (
        <table className="mt-4 w-full text-sm">
          <thead><tr><th className="th">Cliente</th><th className="th">Tipo</th><th className="th text-right">Baixadas</th><th className="th">Última consulta</th><th className="th">Próxima</th><th className="th">Resposta da SEF/SC</th></tr></thead>
          <tbody>
            {est.linhas.map((l) => (
              <tr key={l.cnpj + l.servico}>
                <td className="td">{nome(l.cnpj)}</td><td className="td">{l.servico}</td>
                <td className="td text-right">{l.docs}{l.ultimos ? ` (+${l.ultimos})` : ''}</td>
                <td className="td">{l.quando ? l.quando.replace('T', ' ') : '—'}</td>
                <td className="td">{l.proxima ? l.proxima.replace('T', ' ') : 'na próxima volta'}</td>
                <td className={`td ${l.cstat && !['117', '118'].includes(l.cstat) ? 'text-bad' : ''}`}>{l.cstat ? `${l.cstat} ` : ''}{l.motivo}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

function Assistente({ cfg, salvar }) {
  const [nome, setNome] = useState(cfg.assistente_nome || 'Tek.IA')
  const [endereco, setEndereco] = useState(cfg.assistente_endereco || '')
  const [msg, setMsg] = useState(null)
  const enviar = async (e) => {
    e.preventDefault()
    try {
      await salvar({ assistente_nome: nome.trim(), assistente_endereco: endereco.trim() })
      window.dispatchEvent(new Event('assistente-mudou'))
      setMsg({ tipo: 'ok', texto: endereco.trim() ? `O botão "Falar com o ${nome.trim() || 'Tek.IA'}" está no menu à esquerda.` : 'Sem endereço, o botão não aparece no menu.' })
    } catch (err) { setMsg({ tipo: 'erro', texto: err.message }) }
  }
  return (
    <form onSubmit={enviar} className="card p-5 lg:col-span-2">
      <div className="font-semibold text-navy">Botão do assistente no menu</div>
      <p className="mt-1 text-sm text-muted">Abre a conversa do projeto em outra janela. Só entra quem tiver acesso à conta dessa conversa.</p>
      <div className="mt-3 grid gap-2 md:grid-cols-[160px_1fr_auto]">
        <input className="input" aria-label="Nome do assistente" placeholder="Nome" maxLength={30} value={nome} onChange={(e) => setNome(e.target.value)} />
        <input className="input" aria-label="Endereço da conversa" placeholder="Endereço da conversa (https://claude.ai/...)" value={endereco} onChange={(e) => setEndereco(e.target.value)} />
        <button className="btn-primary">Salvar</button>
      </div>
      {msg && <div className="mt-3"><Aviso tipo={msg.tipo}>{msg.texto}</Aviso></div>}
    </form>
  )
}

export default function Configuracoes({ status, sessao, admin, versao }) {
  const [cfg, setCfg] = useState(null)
  const [msg, setMsg] = useState(null)
  const [procurando, setProcurando] = useState(false)
  const procurar = async () => {
    setProcurando(true)
    try {
      const v = await api.post('/api/versao/verificar')
      window.dispatchEvent(new Event('versao-verificada'))
      setMsg(v.nova ? { tipo: 'ok', texto: `Versão ${v.disponivel} disponível: clique em "Atualizar programa" no menu à esquerda. O programa se reinicia sozinho.` }
        : { tipo: 'ok', texto: `O programa já está na versão mais recente (${v.atual}).` })
    } catch (e) { setMsg({ tipo: 'erro', texto: e.message }) } finally { setProcurando(false) }
  }

  useEffect(() => { api.get('/api/configuracoes').then(setCfg).catch(() => setCfg({})) }, [])
  if (!cfg) return null
  if (!admin) {
    return (
      <>
        <Titulo sub="As configurações do programa ficam com o administrador.">Minha conta</Titulo>
        <div className="grid items-start gap-4 lg:grid-cols-2">
          <div className="card p-5">
            <div className="font-semibold text-navy">Versão do programa</div>
            <div className="mt-2 text-sm">Versão instalada: <b>{status?.versao_programa}</b></div>
            {versao?.nova && <div className="mt-3"><Aviso>A versão {versao.disponivel} já está disponível. Peça ao administrador para instalar.</Aviso></div>}
            <p className="mt-2 text-sm text-muted">{sessao.local ? 'Quem instala a versão nova é o administrador do programa.' : 'O programa fica no servidor do escritório. Quando o administrador instala a versão nova lá, ela vale para todos os computadores: aqui não há nada para atualizar.'}</p>
            <p className="mt-2 text-sm text-muted">Seu perfil no programa é <b>Usuário</b>. Ser administrador do Windows não muda isso. Para atualizar por aqui, um administrador do programa precisa abrir Configurações → Usuários e clicar em "Tornar admin" no seu nome.</p>
          </div>
          <div className="card p-5"><div className="mb-3 font-semibold text-navy">Trocar minha senha</div><TrocarSenha /></div>
          {!sessao.local && (
            <div className="card p-5">
              <div className="font-semibold text-navy">Atalho na Área de Trabalho</div>
              <p className="mt-1 text-sm text-muted">Se o atalho deste computador aparece com o ícone do Edge, baixe o arquivo abaixo e abra-o: ele cria o atalho com o ícone do programa.</p>
              <a className="btn-ghost mt-3" href="/api/rede/atalho"><Icon name="arquivo" />Criar atalho neste computador</a>
            </div>
          )}
        </div>
      </>
    )
  }

  const salvar = async (novo) => {
    const r = await api.post('/api/configuracoes', novo)
    setCfg(r)
    setMsg({ tipo: 'ok', texto: 'Configurações salvas.' })
  }

  const agendar = async () => {
    try {
      const r = await api.post('/api/agendar-atualizacao')
      setMsg({ tipo: 'ok', texto: r.mensagem })
    } catch (e) { setMsg({ tipo: 'erro', texto: e.message }) }
  }

  return (
    <>
      <Titulo sub="Como o programa se mantém atualizado e onde guarda os dados.">Configurações</Titulo>
      {msg && <div className="mb-4"><Aviso tipo={msg.tipo}>{msg.texto}</Aviso></div>}

      <div className="grid gap-4 lg:grid-cols-2">
        <Usuarios sessao={sessao} />
        <Rede sessao={sessao} />
        <Copias sessao={sessao} />
        <Captura admin={admin} />
        <Assistente cfg={cfg} salvar={salvar} />
        {sessao.usuario && <div className="card p-5 lg:col-span-2"><div className="mb-3 font-semibold text-navy">Trocar minha senha</div><div className="max-w-md"><TrocarSenha /></div></div>}
        <div className="card p-5">
          <div className="font-semibold text-navy">Atualização diária</div>
          <p className="mt-1 text-sm text-muted">Toda atualização baixa a Selic do Banco Central, confere se o texto oficial das leis monitoradas mudou e, se houver endereço configurado, instala a nova versão das regras.</p>
          <label className="mt-4 flex items-center gap-3 text-sm">
            <input type="checkbox" className="h-4 w-4 accent-navy" checked={!!cfg.atualizacao_automatica}
              onChange={(e) => salvar({ atualizacao_automatica: e.target.checked })} />
            Atualizar sozinho ao abrir o programa (se a última foi há mais de 20 horas; no servidor, uma vez por dia)
          </label>
          <label className="mt-3 flex items-start gap-3 text-sm">
            <input type="checkbox" className="mt-0.5 h-4 w-4 accent-navy" checked={cfg.programa_automatico !== false}
              onChange={(e) => salvar({ programa_automatico: e.target.checked })} />
            <span>No servidor da rede, instalar a versão nova do programa sozinho de segunda a sexta, entre 8h e 9h (até 3 tentativas: 8h00, 8h20 e 8h40)<span className="block text-xs text-muted">Os outros computadores não precisam de nada: eles usam o programa do servidor.</span></span>
          </label>
          <div className="mt-5 border-t border-line pt-4">
            <div className="text-sm font-medium">Atualizar todo dia, mesmo com o programa fechado</div>
            <p className="mt-1 text-xs text-muted">Cria uma tarefa no Agendador do Windows que roda às 07:30.</p>
            <button className="btn-primary mt-3" onClick={agendar}><Icon name="atualizar" />Agendar no Windows</button>
          </div>
        </div>

        <div className="card p-5">
          <div className="font-semibold text-navy">Pacote de regras</div>
          <p className="mt-1 text-sm text-muted">Endereço de onde o programa baixa novas versões das regras (arquivo JSON). Quando a lei muda, a versão nova publicada nesse endereço é instalada na próxima atualização.</p>
          <input className="input mt-4" placeholder="https://..." defaultValue={cfg.url_regras}
            onBlur={(e) => e.target.value !== cfg.url_regras && salvar({ url_regras: e.target.value.trim() })} />
          <p className="mt-2 text-xs text-muted">Sem endereço, o programa usa as regras que vieram com ele e continua avisando quando uma lei monitorada muda.</p>
        </div>

        <div className="card p-5 lg:col-span-2">
          <div className="font-semibold text-navy">Dados</div>
          <p className="mt-1 text-sm text-muted">Tudo fica no seu computador. Nada é enviado para fora, exceto as consultas de atualização (Banco Central e sites oficiais).</p>
          <div className="mt-3 rounded-md bg-navy-50 px-3 py-2 font-mono text-xs">{status?.pasta_dados}</div>
          {sessao.local && <button className="btn-ghost mt-3" onClick={() => api.post('/api/abrir-pasta')}><Icon name="pasta" />Abrir pasta de relatórios</button>}
          <div className="mt-4 flex items-center gap-3">
            <span className="text-sm">Versão instalada: <b>{status?.versao_programa}</b></span>
            <button className="btn-ghost !py-1 text-xs" disabled={procurando} onClick={procurar}><Icon name="atualizar" className="h-3.5 w-3.5" />{procurando ? 'Procurando...' : 'Procurar atualização do programa'}</button>
          </div>
        </div>
      </div>
    </>
  )
}
