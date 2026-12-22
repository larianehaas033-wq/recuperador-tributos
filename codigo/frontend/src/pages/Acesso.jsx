import React, { useEffect, useState } from 'react'
import { api } from '../api'
import { Aviso, Icon } from '../ui'

export function TrocarSenha({ obrigatoria, onFeito }) {
  const [atual, setAtual] = useState('')
  const [nova, setNova] = useState('')
  const [repete, setRepete] = useState('')
  const [msg, setMsg] = useState(null)
  const salvar = async (e) => {
    e.preventDefault()
    if (nova !== repete) { setMsg({ tipo: 'erro', texto: 'As duas senhas novas não são iguais.' }); return }
    try {
      await api.post('/api/auth/senha', { atual, nova })
      setMsg({ tipo: 'ok', texto: 'Senha trocada.' }); setAtual(''); setNova(''); setRepete('')
      onFeito?.()
    } catch (err) { setMsg({ tipo: 'erro', texto: err.message }) }
  }
  return (
    <form onSubmit={salvar} className="space-y-2">
      {obrigatoria && <Aviso>Esta é a senha provisória criada pelo administrador. Crie a sua senha para continuar.</Aviso>}
      <input className="input" type="password" placeholder="Senha atual" value={atual} onChange={(e) => setAtual(e.target.value)} autoComplete="current-password" />
      <input className="input" type="password" placeholder="Senha nova (8 ou mais caracteres, letras e números)" value={nova} onChange={(e) => setNova(e.target.value)} autoComplete="new-password" />
      <input className="input" type="password" placeholder="Repita a senha nova" value={repete} onChange={(e) => setRepete(e.target.value)} autoComplete="new-password" />
      {msg && <Aviso tipo={msg.tipo}>{msg.texto}</Aviso>}
      <button className="btn-primary" disabled={!atual || !nova}>Trocar senha</button>
    </form>
  )
}

export function Usuarios({ sessao }) {
  const [lista, setLista] = useState([])
  const [novo, setNovo] = useState({ nome: '', login: '', senha: '', admin: false })
  const [msg, setMsg] = useState(null)
  const carregar = () => api.get('/api/usuarios').then(setLista).catch(() => {})
  useEffect(() => { carregar() }, [])
  const primeiro = !sessao.existem_usuarios
  const criar = async (e) => {
    e.preventDefault()
    try {
      await api.post('/api/usuarios', novo)
      if (primeiro) { window.location.reload(); return }
      setMsg({ tipo: 'ok', texto: `Usuário ${novo.login} criado. Passe a senha provisória para a pessoa: ela troca no primeiro acesso.` })
      setNovo({ nome: '', login: '', senha: '', admin: false }); carregar()
    } catch (err) { setMsg({ tipo: 'erro', texto: err.message }) }
  }
  const alterar = async (u, dados, texto) => {
    try { await fetchPut(`/api/usuarios/${u.id}`, dados); setMsg({ tipo: 'ok', texto }); carregar() }
    catch (err) { setMsg({ tipo: 'erro', texto: err.message }) }
  }
  // pergunta antes e diz como ficou: o botão alterna, e dois cliques devolviam o perfil antigo sem ninguém notar
  const mudarPerfil = (u) => {
    const pergunta = u.admin ? `Tirar o perfil de administrador de ${u.nome} (usuário ${u.login})?`
      : `Tornar ${u.nome} (usuário ${u.login}) administrador? A pessoa poderá atualizar o programa, excluir empresas e mexer nos usuários.`
    if (window.confirm(pergunta)) alterar(u, { admin: !u.admin }, `${u.nome} (usuário ${u.login}) agora é ${u.admin ? 'Usuário comum' : 'Administrador'}.`)
  }
  const novaSenha = (u) => {
    const s = window.prompt(`Nova senha provisória para ${u.nome} (8 ou mais caracteres, letras e números):`)
    if (s) alterar(u, { senha: s }, `Senha de ${u.nome} trocada. A pessoa cria a dela no próximo acesso.`)
  }
  const excluir = async (u) => {
    if (!window.confirm(`Excluir o usuário ${u.nome}?`)) return
    try { await api.del(`/api/usuarios/${u.id}`); carregar() } catch (err) { setMsg({ tipo: 'erro', texto: err.message }) }
  }
  return (
    <div className="card p-5 lg:col-span-2">
      <div className="font-semibold text-navy">Usuários</div>
      <p className="mt-1 text-sm text-muted">
        {primeiro
          ? 'Crie primeiro o seu usuário. Ele será o administrador. A partir daí, todo acesso pede usuário e senha, inclusive neste computador.'
          : 'O administrador cria os usuários com uma senha provisória; cada pessoa troca pela dela no primeiro acesso. Só o administrador exclui empresas e arquivos, mexe nas configurações, no catálogo e nos usuários.'}
      </p>
      {msg && <div className="mt-3"><Aviso tipo={msg.tipo}>{msg.texto}</Aviso></div>}
      {lista.length > 0 && (
        <table className="mt-4 w-full">
          <thead className="bg-navy-50"><tr><th className="th">Nome</th><th className="th">Usuário</th><th className="th">Perfil</th><th className="th">Último acesso</th><th className="th"></th></tr></thead>
          <tbody>
            {lista.map((u) => (
              <tr key={u.id} className={u.ativo ? '' : 'opacity-50'}>
                <td className="td font-medium">{u.nome}{u.bloqueado && <span className="chip ml-2 bg-red-50 text-bad">bloqueado</span>}{!u.ativo && <span className="chip ml-2 bg-navy-50 text-muted">desativado</span>}</td>
                <td className="td num">{u.login}</td>
                <td className="td">{u.admin ? 'Administrador' : 'Usuário'}</td>
                <td className="td text-xs text-muted">{u.ultimo_acesso ? u.ultimo_acesso.replace('T', ' ').slice(0, 16) : '—'}</td>
                <td className="td space-x-3 text-right text-xs">
                  {u.bloqueado && <button className="text-navy hover:underline" onClick={() => alterar(u, { desbloquear: true }, `${u.nome} desbloqueado.`)}>Desbloquear</button>}
                  <button className="text-navy hover:underline" onClick={() => novaSenha(u)}>Nova senha</button>
                  <button className="text-navy hover:underline" onClick={() => mudarPerfil(u)}>{u.admin ? 'Tirar admin' : 'Tornar admin'}</button>
                  <button className="text-navy hover:underline" onClick={() => alterar(u, { ativo: !u.ativo }, u.ativo ? `${u.nome} desativado.` : `${u.nome} reativado.`)}>{u.ativo ? 'Desativar' : 'Reativar'}</button>
                  {sessao.usuario?.id !== u.id && <button className="text-bad hover:underline" onClick={() => excluir(u)}>Excluir</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <form onSubmit={criar} className="mt-4 grid gap-2 md:grid-cols-[1fr_160px_200px_auto_auto]">
        <input className="input" placeholder="Nome" value={novo.nome} onChange={(e) => setNovo({ ...novo, nome: e.target.value })} />
        <input className="input" placeholder="Usuário (ex.: maria)" value={novo.login} onChange={(e) => setNovo({ ...novo, login: e.target.value })} autoComplete="off" />
        <input className="input" type="password" placeholder={primeiro ? 'Sua senha' : 'Senha provisória'} value={novo.senha} onChange={(e) => setNovo({ ...novo, senha: e.target.value })} autoComplete="new-password" />
        {!primeiro && <label className="flex items-center gap-2 text-sm"><input type="checkbox" className="accent-navy" checked={novo.admin} onChange={(e) => setNovo({ ...novo, admin: e.target.checked })} />Criar como administrador</label>}
        <button className="btn-primary">{primeiro ? 'Criar meu usuário (administrador)' : 'Criar usuário'}</button>
      </form>
    </div>
  )
}

async function fetchPut(url, body) {
  const r = await fetch(url, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const d = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(d.detail || `Erro ${r.status}`)
  return d
}

export function Rede({ sessao }) {
  const [est, setEst] = useState(null)
  const [msg, setMsg] = useState(null)
  const [fazendo, setFazendo] = useState(false)
  useEffect(() => { api.get('/api/rede/estado').then(setEst).catch(() => {}) }, [])
  if (!est) return null
  const reiniciarEm = (porta) => {
    setMsg({ tipo: 'ok', texto: 'Reiniciando o programa...' })
    api.post('/api/reiniciar').catch(() => {})
    setTimeout(() => { window.location.href = `http://127.0.0.1:${porta}/` }, 7000)
  }
  const ativar = async () => {
    setFazendo(true); setMsg(null)
    try {
      const r = await api.post('/api/rede/ativar')
      setMsg({ tipo: r.avisos.length ? 'alerta' : 'ok', texto: (r.avisos.join(' ') + ' O programa vai reiniciar em modo servidor.').trim() })
      reiniciarEm(r.porta)
    } catch (e) { setMsg({ tipo: 'erro', texto: e.message }); setFazendo(false) }
  }
  const desativar = async () => {
    if (!window.confirm('Desligar o acesso pela rede? Os outros computadores deixam de entrar.')) return
    setFazendo(true)
    await api.post('/api/rede/desativar')
    setMsg({ tipo: 'ok', texto: 'Acesso pela rede desligado. Feche o programa e abra de novo pelo atalho.' })
  }
  return (
    <div className="card p-5 lg:col-span-2">
      <div className="flex items-center gap-3">
        <div className="font-semibold text-navy">Acesso pela rede do escritório</div>
        <span className={`chip ${est.modo_rede ? 'bg-green-50 text-ok' : 'bg-navy-50 text-muted'}`}>{est.modo_rede ? 'Ligado' : 'Desligado'}</span>
      </div>
      <p className="mt-1 text-sm text-muted">Este computador ({est.computador}) passa a ser o servidor: o programa fica ligado sozinho desde que o Windows inicia, e os outros computadores do escritório entram pelo navegador, com usuário e senha. Todos usam o mesmo banco (empresas, análises e catálogo). Não fica acessível pela internet.</p>
      {msg && <div className="mt-3"><Aviso tipo={msg.tipo}>{msg.texto}</Aviso></div>}
      {est.modo_rede ? (
        <>
          <div className="mt-3 text-sm">Endereço para os outros computadores:</div>
          <div className="mt-1 space-y-1">{est.enderecos.map((e) => <div key={e} className="rounded-md bg-navy-50 px-3 py-1.5 font-mono text-sm">{e}</div>)}</div>
          <div className="mt-3 flex flex-wrap gap-2">
            <a className="btn-ghost" href="/api/rede/atalho"><Icon name="arquivo" />Baixar atalho para os outros computadores</a>
            {sessao.local && <button className="btn-danger" disabled={fazendo} onClick={desativar}>Desligar acesso pela rede</button>}
          </div>
          <p className="mt-2 text-xs text-muted">Copie o atalho para a Área de Trabalho de cada computador. Se o primeiro endereço não abrir, use o que tem o número (IP).</p>
        </>
      ) : sessao.local ? (
        <>
          {!sessao.existem_usuarios && <div className="mt-3"><Aviso>Crie o seu usuário de administrador (acima) antes de ligar.</Aviso></div>}
          <button className="btn-primary mt-3" disabled={fazendo || !sessao.existem_usuarios} onClick={ativar}>Ligar acesso pela rede</button>
          <p className="mt-2 text-xs text-muted">O Windows vai pedir confirmação de administrador para liberar a porta {est.porta} no Firewall (só para a rede privada do escritório).</p>
        </>
      ) : null}
    </div>
  )
}
