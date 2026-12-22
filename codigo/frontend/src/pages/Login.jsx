import React, { useState } from 'react'
import { api } from '../api'
import { Aviso } from '../ui'

export default function Login({ onEntrar, versao }) {
  const [login, setLogin] = useState('')
  const [senha, setSenha] = useState('')
  const [erro, setErro] = useState(null)
  const [entrando, setEntrando] = useState(false)
  const entrar = async (e) => {
    e.preventDefault()
    setErro(null); setEntrando(true)
    try { await api.post('/api/auth/login', { login, senha }); onEntrar() }
    catch (err) { setErro(err.message) } finally { setEntrando(false) }
  }
  return (
    <div className="flex h-full items-center justify-center bg-paper">
      <form onSubmit={entrar} className="card w-[360px] p-7">
        <div className="mb-6 flex items-center gap-3">
          <img src="./icone.png" alt="" className="h-10 w-10 rounded-md" />
          <div className="leading-tight">
            <div className="text-lg font-bold text-navy">Fiscal - TekHaas</div>
            <div className="text-xs text-muted">Entre com seu usuário e senha</div>
          </div>
        </div>
        <label className="text-xs font-semibold text-muted">Usuário</label>
        <input className="input mb-3 mt-1" autoFocus value={login} onChange={(e) => setLogin(e.target.value)} autoComplete="username" />
        <label className="text-xs font-semibold text-muted">Senha</label>
        <input className="input mt-1" type="password" value={senha} onChange={(e) => setSenha(e.target.value)} autoComplete="current-password" />
        {erro && <div className="mt-3"><Aviso tipo="erro">{erro}</Aviso></div>}
        <button className="btn-primary mt-5 w-full justify-center" disabled={entrando || !login || !senha}>{entrando ? 'Entrando...' : 'Entrar'}</button>
        <p className="mt-4 text-center text-xs text-muted">Esqueceu a senha? Peça ao administrador para criar uma nova.</p>
        {!['127.0.0.1', 'localhost'].includes(window.location.hostname) && (
          <p className="mt-2 text-center text-xs"><a className="text-navy underline" href="/api/rede/atalho">Criar atalho do programa neste computador</a>
            <span className="block text-muted">Baixa um arquivo: abra-o e o atalho com o ícone aparece na Área de Trabalho.</span></p>
        )}
        {versao && <p className="mt-4 text-center text-xs text-muted">Versão {versao}</p>}
      </form>
    </div>
  )
}
