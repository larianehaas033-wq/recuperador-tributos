import React, { useEffect, useState } from 'react'
import { api } from '../api'
import { Aviso, Icon, Titulo } from '../ui'
import { Rede, TrocarSenha, Usuarios } from './Acesso'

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
