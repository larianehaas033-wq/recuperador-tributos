import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { aguardar, api, dataHora } from './api'
import { Icon } from './ui'
import Painel from './pages/Painel'
import Importar from './pages/Importar'
import Empresa from './pages/Empresa'
import Analise from './pages/Analise'
import Cruzamento from './pages/Cruzamento'
import Comparar from './pages/Comparar'
import ValidarSped from './pages/ValidarSped'
import BaseLegal from './pages/BaseLegal'
import ConsultaNcm from './pages/ConsultaNcm'
import Precificacao from './pages/Precificacao'
import Login from './pages/Login'
import { TrocarSenha } from './pages/Acesso'
import Manual from './pages/Manual.jsx'
import Configuracoes from './pages/Configuracoes'

function lerRota() {
  const [view = 'painel', id] = window.location.hash.replace(/^#\/?/, '').split('/')
  return { view, id: id ? Number(id) : null }
}

export default function App() {
  const [sessao, setSessao] = useState(null)
  const carregarSessao = useCallback(() => api.get('/api/auth/estado').then(setSessao).catch(() => setSessao({ precisa_login: false })), [])
  useEffect(() => {
    carregarSessao()
    const f = () => carregarSessao()
    window.addEventListener('sessao-expirada', f)
    return () => window.removeEventListener('sessao-expirada', f)
  }, [carregarSessao])
  if (!sessao) return null
  if (sessao.precisa_login && !sessao.logado) {
    if (!sessao.existem_usuarios) {
      return <div className="flex h-full items-center justify-center p-6 text-center text-sm text-muted">O administrador ainda não criou os usuários. Peça para ele criar o seu no computador onde o Fiscal - TekHaas está instalado (Configurações → Usuários).</div>
    }
    return <Login versao={sessao.versao_programa} onEntrar={() => window.location.reload()} />
  }
  if (sessao.usuario?.trocar_senha) {
    return (
      <div className="flex h-full items-center justify-center bg-paper">
        <div className="card w-[400px] p-7"><div className="mb-3 text-lg font-bold text-navy">Crie a sua senha</div>
          <TrocarSenha obrigatoria onFeito={() => window.location.reload()} /></div>
      </div>
    )
  }
  return <Principal sessao={sessao} />
}

function Principal({ sessao }) {
  const sair = async () => { await api.post('/api/auth/logout'); sessionStorage.clear(); window.location.reload() }
  const [rota, setRota] = useState(lerRota())
  const [status, setStatus] = useState(null)
  // o Validar SPED fica montado depois de aberto: o arquivo, o resultado e as decisões continuam lá ao trocar de aba
  const noValidar = rota.view === 'validar'
  const [validarAberto, setValidarAberto] = useState(noValidar)
  if (noValidar && !validarAberto) setValidarAberto(true)
  const tela = useRef(null)
  const rolagem = useRef(0)
  useLayoutEffect(() => { tela.current.scrollTop = noValidar ? rolagem.current : 0 }, [noValidar, rota.view])
  // o status é renovado a cada minuto: se o perfil mudar (virou administrador), a tela acompanha sem sair e entrar
  const usuario = sessao.usuario && status?.usuario?.id ? status.usuario : sessao.usuario
  const admin = !usuario || usuario.admin
  const [atualizando, setAtualizando] = useState(false)
  const [versao, setVersao] = useState(null)
  const [baixando, setBaixando] = useState(false)
  // versão com que esta tela foi aberta: se o programa foi atualizado por outra janela (ou pelo Claude), a tela que
  // ficou aberta ainda mostra a versão antiga. Ao perceber a troca, recarrega sozinha.
  const versaoTela = useRef(null)
  const carregarVersao = useCallback(() => api.get('/api/versao').then((v) => {
    if (versaoTela.current === null) versaoTela.current = v?.atual || ''
    else if (v?.atual && versaoTela.current && v.atual !== versaoTela.current) { window.location.reload(); return }
    setVersao(v)
  }).catch(() => {}), [])
  useEffect(() => {
    carregarVersao()
    const t = setInterval(carregarVersao, 60 * 1000)  // só lê o estado local; a verificação na internet roda em segundo plano
    window.addEventListener('versao-verificada', carregarVersao)
    window.addEventListener('focus', carregarVersao)
    return () => { clearInterval(t); window.removeEventListener('versao-verificada', carregarVersao); window.removeEventListener('focus', carregarVersao) }
  }, [carregarVersao])

  // reabre o programa na mesma janela: o servidor reinicia com a versão nova e a tela recarrega sozinha
  const reiniciar = async (alvo) => {
    setBaixando('reiniciando')
    try { await api.post('/api/reiniciar') } catch (e) {
      if (/Not Found|404/.test(e.message)) {  // servidor de uma versão antiga ainda rodando
        alert('Para terminar a atualização, feche esta janela e abra o programa de novo pelo atalho.')
        setBaixando(false)
        return
      }
    }
    const inicio = Date.now()
    await new Promise((ok) => setTimeout(ok, 2500))
    while (Date.now() - inicio < 90000) {
      try {
        const s = await api.get('/api/status')
        if (!alvo || s.versao_programa === alvo) { window.location.reload(); return }
      } catch { /* ainda reiniciando */ }
      await new Promise((ok) => setTimeout(ok, 1000))
    }
    alert('O programa não voltou sozinho. Feche a janela e abra de novo pelo atalho.')
    carregarVersao()
    setBaixando(false)
  }

  const atualizarPrograma = async () => {
    setBaixando(true)
    try {
      const { job } = await api.post('/api/atualizar-programa')
      const r = await aguardar(job)
      if (r.ok && r.reiniciar) { await reiniciar(versao?.disponivel); return }
      alert(r.mensagem)
    } catch (e) {
      alert('Não foi possível atualizar: ' + e.message)
    }
    setBaixando(false)
    carregarVersao()
  }

  useEffect(() => {
    // só "#/tela" troca de tela: um link para um ponto da própria página não pode levar ao painel
    const f = () => { if (!window.location.hash || window.location.hash.startsWith('#/')) setRota(lerRota()) }
    window.addEventListener('hashchange', f)
    return () => window.removeEventListener('hashchange', f)
  }, [])

  const carregarStatus = useCallback(() => api.get('/api/status').then(setStatus).catch(() => {}), [])
  useEffect(() => {
    carregarStatus()
    const t = setInterval(carregarStatus, 60000)
    window.addEventListener('assistente-mudou', carregarStatus)
    return () => { clearInterval(t); window.removeEventListener('assistente-mudou', carregarStatus) }
  }, [carregarStatus])

  const ir = (view, id) => { window.location.hash = id ? `/${view}/${id}` : `/${view}` }

  const atualizar = async () => {
    setAtualizando(true)
    try {
      const { job } = await api.post('/api/atualizar')
      await aguardar(job)
    } catch (e) {
      alert('Falha na atualização: ' + e.message)
    } finally {
      setAtualizando(false)
      carregarStatus()
      carregarVersao()
    }
  }

  const menu = [
    ['painel', 'Painel', 'painel'],
    ['importar', 'Importar arquivos', 'importar'],
    ['ncm', 'Consulta de NCM', 'busca'],
    ['comparar', 'Comparar notas', 'arquivo'],
    ['validar', 'Validar SPED', 'lei'],
    ['preco', 'Precificação', 'preco'],
    ['base', 'Base legal e atualizações', 'lei'],
    ['config', 'Configurações', 'config'],
    ['manual', 'Manual de uso', 'arquivo'],
  ]
  const ativo = ['empresa', 'analise', 'cruzamento'].includes(rota.view) ? 'painel' : rota.view

  const desatualizada = status?.base_desatualizada
  const pendentes = status?.fontes_pendentes?.length || 0

  let pagina
  const remoto = !sessao.local
  if (rota.view === 'importar') pagina = <Importar ir={ir} remoto={remoto} />
  else if (rota.view === 'preco') pagina = <Precificacao remoto={remoto} />
  else if (rota.view === 'ncm') pagina = <ConsultaNcm remoto={remoto} admin={admin} />
  else if (rota.view === 'empresa') pagina = <Empresa id={rota.id} ir={ir} />
  else if (rota.view === 'comparar') pagina = <Comparar />
  else if (noValidar) pagina = null
  else if (rota.view === 'cruzamento') pagina = <Cruzamento id={rota.id} ir={ir} />
  else if (rota.view === 'analise') pagina = <Analise id={rota.id} ir={ir} status={status} />
  else if (rota.view === 'base') pagina = <BaseLegal status={status} onAtualizar={atualizar} atualizando={atualizando} recarregar={carregarStatus} />
  else if (rota.view === 'manual') pagina = <Manual />
  else if (rota.view === 'config') pagina = <Configuracoes status={status} sessao={sessao} admin={admin} versao={versao} />
  else pagina = <Painel ir={ir} status={status} admin={admin} />

  return (
    <div className="flex h-full">
      <aside className="barra-escura flex w-60 flex-none flex-col overflow-y-auto bg-navy text-white">
        <div className="px-5 pb-6 pt-6">
          <div className="flex items-center gap-2.5">
            <img src="./icone.png" alt="" className="h-9 w-9 rounded-md ring-1 ring-white/10" />
            <div className="leading-tight">
              <div className="text-[15px] font-bold">Fiscal</div>
              <div className="text-[11px] text-white/60">TekHaas</div>
              <div className="mt-0.5 text-[11px] font-semibold text-gold">Versão {status?.versao_programa || sessao.versao_programa || '-'}</div>
            </div>
          </div>
        </div>
        <nav className="flex-1 space-y-0.5 px-3">
          {menu.map(([k, nome, ic]) => (
            <button key={k} onClick={() => ir(k)}
              className={`flex w-full items-center gap-3 rounded-md px-3 py-2 text-left text-sm ${ativo === k ? 'bg-white/10 font-semibold text-white' : 'text-white/70 hover:bg-white/5 hover:text-white'}`}>
              <Icon name={ic} />{nome}
              {k === 'base' && pendentes > 0 && <span className="ml-auto rounded bg-gold px-1.5 text-[10px] font-bold text-navy">{pendentes}</span>}
            </button>
          ))}
          {status?.assistente?.endereco && (
            <a href={status.assistente.endereco} target="_blank" rel="noopener noreferrer"
              className="flex w-full items-center gap-3 rounded-md px-3 py-2 text-left text-sm text-white/70 hover:bg-white/5 hover:text-white">
              <Icon name="conversa" />Falar com o {status.assistente.nome}
            </a>
          )}
        </nav>
        {versao?.nova && admin && (
          <div className="mx-3 rounded-md border border-gold/60 bg-gold/10 p-3 text-xs">
            <div className="font-semibold text-gold">Nova versão {versao.disponivel}</div>
            {versao.baixada ? (
              <button onClick={() => reiniciar(versao.disponivel)} disabled={!!baixando}
                className="mt-2 w-full rounded bg-white py-1.5 font-semibold text-navy hover:bg-gold-100 disabled:opacity-60">
                {baixando === 'reiniciando' ? 'Reiniciando...' : 'Reiniciar e usar a nova versão'}
              </button>
            ) : (
              <>
                {versao.notas?.length > 0 && <ul className="mt-1 list-disc space-y-0.5 pl-4 text-white/70">{versao.notas.slice(0, 3).map((n, i) => <li key={i}>{n}</li>)}</ul>}
                <button onClick={atualizarPrograma} disabled={baixando}
                  className="mt-2 w-full rounded bg-white py-1.5 font-semibold text-navy hover:bg-gold-100 disabled:opacity-60">
                  {baixando === 'reiniciando' ? 'Reiniciando...' : baixando ? 'Baixando...' : 'Atualizar programa'}
                </button>
              </>
            )}
          </div>
        )}
        {versao?.nova && !admin && (
          <div className="mx-3 rounded-md border border-gold/60 bg-gold/10 p-3 text-xs">
            <div className="font-semibold text-gold">Nova versão {versao.disponivel}</div>
            <div className="mt-1 text-white/70">O administrador instala uma vez e ela vale para todos os computadores.</div>
          </div>
        )}
        {usuario && (
          <div className="mx-3 mt-3 flex items-center justify-between rounded-md bg-white/5 px-3 py-2 text-xs">
            <div className="min-w-0">
              <div className="truncate font-semibold">{usuario.nome}</div>
              <div className="text-white/50">{usuario.admin ? 'Administrador' : 'Usuário'}{remoto ? ' · pela rede' : ''}</div>
            </div>
            <button onClick={sair} className="rounded px-2 py-1 text-white/70 hover:bg-white/10 hover:text-white">Sair</button>
          </div>
        )}
        <div className="m-3 rounded-md bg-white/5 p-3 text-xs">
          <div className="flex items-center gap-2">
            <span className={`h-2 w-2 rounded-full ${desatualizada ? 'bg-amber-400' : 'bg-emerald-400'}`} />
            <span className="font-semibold">{desatualizada ? 'Base desatualizada' : 'Base atualizada'}</span>
          </div>
          <div className="mt-1 text-white/60">
            {status?.ultima_atualizacao ? dataHora(status.ultima_atualizacao.executado_em) : 'Nunca atualizada'}
          </div>
          <div className="mt-0.5 text-white/60">Regras {status?.regras?.versao || '-'}</div>
          <button onClick={atualizar} disabled={atualizando}
            className="mt-2.5 flex w-full items-center justify-center gap-2 rounded bg-gold py-1.5 font-semibold text-navy hover:bg-gold-100 disabled:opacity-60">
            <Icon name="atualizar" className={`h-3.5 w-3.5 ${atualizando ? 'animate-spin' : ''}`} />
            {atualizando ? 'Atualizando...' : 'Atualizar agora'}
          </button>
        </div>
      </aside>
      <main ref={tela} className="min-w-0 flex-1 overflow-auto" onScroll={(e) => { if (noValidar) rolagem.current = e.currentTarget.scrollTop }}>
        {validarAberto && <div className={noValidar ? 'mx-auto max-w-[1280px] px-8 py-8' : 'hidden'}><ValidarSped /></div>}
        {!noValidar && <div className="mx-auto max-w-[1280px] px-8 py-8">{pagina}</div>}
      </main>
    </div>
  )
}
