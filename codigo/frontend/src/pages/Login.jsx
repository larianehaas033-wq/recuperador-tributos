import React, { useState } from 'react'
import { api } from '../api'
import { Aviso } from '../ui'

export default function Login({ onEntrar }) {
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
            <div className="text-lg font-bold text-navy">Recuperador de Tributos</div>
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
      </form>
    </div>
  )
}
