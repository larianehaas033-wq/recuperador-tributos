import { useEffect, useState } from 'react'
import { aguardar, api } from '../api'
import { Aviso, Icon } from '../ui'

const EMPRESA = [
  ['nome', 'Razão social', 'md:col-span-2'], ['fantasia', 'Nome fantasia'], ['cnpj', 'CNPJ'], ['ie', 'Inscrição estadual'],
  ['endereco', 'Endereço', 'md:col-span-2'], ['numero', 'Número'], ['complemento', 'Complemento'], ['bairro', 'Bairro'],
  ['municipio', 'Município'], ['uf', 'UF'], ['cep', 'CEP'], ['telefone', 'Telefone'], ['email', 'E-mail', 'md:col-span-2'],
  ['representante', 'Representante legal', 'md:col-span-2'], ['cpf_representante', 'CPF do representante'], ['cargo_representante', 'Cargo'],
]
const CONTABILIDADE = [
  ['nome', 'Razão social da contabilidade', 'md:col-span-2'], ['cnpj', 'CNPJ'], ['crc', 'CRC'],
  ['responsavel', 'Responsável técnico', 'md:col-span-2'], ['cpf_responsavel', 'CPF do responsável'], ['telefone', 'Telefone'],
  ['endereco', 'Endereço', 'md:col-span-2'], ['municipio', 'Município'], ['uf', 'UF'], ['cep', 'CEP'], ['email', 'E-mail', 'md:col-span-2'],
]

function Ficha({ titulo, sub, campos, valor, salvar }) {
  const [d, setD] = useState(valor)
  const [ok, setOk] = useState(false)
  useEffect(() => setD(valor), [valor])
  const set = (k) => (e) => { setD({ ...d, [k]: e.target.value }); setOk(false) }
  return (
    <div className="card p-5">
      <div className="font-semibold text-navy">{titulo}</div>
      <p className="mt-1 text-xs text-muted">{sub}</p>
      <div className="mt-3 grid gap-2 md:grid-cols-4">
        {campos.map(([k, rot, cls]) => (
          <label key={k} className={`text-xs text-muted ${cls || ''}`}>{rot}
            <input className="input mt-1" value={d?.[k] || ''} onChange={set(k)} />
          </label>
        ))}
      </div>
      <div className="mt-3 flex items-center gap-3">
        <button className="btn-primary" onClick={async () => { await salvar(d); setOk(true) }}>Salvar</button>
        {ok && <span className="text-xs text-ok">Salvo.</span>}
      </div>
    </div>
  )
}

export default function DossieContrato({ id, baixar }) {
  const [cad, setCad] = useState(null)
  const [contrato, setContrato] = useState(null)
  const [texto, setTexto] = useState('')
  const [erro, setErro] = useState(null)
  const [gerando, setGerando] = useState(null)
  const [pronto, setPronto] = useState(null)
  const [salvo, setSalvo] = useState(false)

  const carregarContrato = async () => { const c = await api.get(`/api/analises/${id}/contrato`); setContrato(c); setTexto(c.texto) }
  useEffect(() => {
    api.get(`/api/analises/${id}/cadastro`).then(setCad).catch((e) => setErro(e.message))
    carregarContrato().catch((e) => setErro(e.message))
  }, [id])

  const salvarCad = async (parte, dados) => {
    setErro(null)
    try { setCad(await api.post(`/api/analises/${id}/cadastro`, { [parte]: dados })) } catch (e) { setErro(e.message); throw e }
  }
  const salvarContrato = async (t) => {
    setErro(null)
    try { const c = await api.post(`/api/analises/${id}/contrato`, { texto: t }); setContrato(c); setTexto(c.texto); setSalvo(true) } catch (e) { setErro(e.message) }
  }
  const gerar = async (url, qual) => {
    setErro(null); setPronto(null); setGerando(qual)
    try {
      if (qual !== 'dossie' && contrato && texto !== contrato.texto) await salvarContrato(texto)
      const { job } = await api.post(url)
      const r = await aguardar(job, () => {})
      baixar(r); setPronto(r)
    } catch (e) { setErro(e.message) } finally { setGerando(null) }
  }

  return (
    <div className="space-y-4">
      <div className="card flex flex-wrap items-center gap-3 p-5">
        <div className="mr-auto">
          <div className="font-semibold text-navy">Dossiê da recuperação</div>
          <p className="mt-1 text-sm text-muted">Identificação, valores mês a mês, ponto a ponto com a lei, achados de cada mês, pendências e roteiro de transmissão.</p>
        </div>
        <button className="btn-primary" disabled={!!gerando} onClick={() => gerar(`/api/analises/${id}/dossie`, 'dossie')}>
          <Icon name="excel" />{gerando === 'dossie' ? 'Gerando...' : 'Baixar dossiê (PDF)'}
        </button>
      </div>
      {erro && <Aviso tipo="erro">{erro}</Aviso>}
      {pronto && <Aviso tipo="ok"><b>{pronto.nome}</b> foi para a sua pasta <b>Downloads</b>.</Aviso>}

      {cad && <Ficha titulo="Cadastro da empresa" sub="Preenchido pelos arquivos do cliente (SPED Fiscal, EFD e ECD). O que você corrigir aqui vale no dossiê e no contrato."
        campos={EMPRESA} valor={cad.empresa} salvar={(d) => salvarCad('empresa', d)} />}
      {cad && <Ficha titulo="Dados da contabilidade" sub={cad.contabilidade_gravada ? 'Valem para todas as empresas.' : 'Sugestão tirada do contabilista informado no SPED. Confira e salve: vale para todas as empresas.'}
        campos={CONTABILIDADE} valor={cad.contabilidade} salvar={(d) => salvarCad('contabilidade', d)} />}

      <div className="card p-5">
        <div className="flex flex-wrap items-center gap-3">
          <div className="mr-auto">
            <div className="font-semibold text-navy">Contrato com o cliente</div>
            <p className="mt-1 text-xs text-muted">{contrato?.editado ? 'Texto editado por você.' : 'Modelo preenchido com o cadastro e os valores da análise.'} Edite aqui, salve e gere o PDF. Os trechos entre [colchetes] são para completar.</p>
          </div>
          <button className="btn-ghost" onClick={() => { salvarContrato(texto) }}>Salvar</button>
          <button className="btn-ghost" onClick={async () => { if (window.confirm('Voltar ao modelo? O texto editado será trocado pelo modelo preenchido.')) { await salvarContrato(''); setSalvo(false) } }}>Voltar ao modelo</button>
          <button className="btn-ghost" disabled={!!gerando} onClick={() => gerar(`/api/analises/${id}/contrato/doc`, 'doc')}>{gerando === 'doc' ? 'Gerando...' : 'Baixar para o Word'}</button>
          <button className="btn-primary" disabled={!!gerando} onClick={() => gerar(`/api/analises/${id}/contrato/pdf`, 'pdf')}>{gerando === 'pdf' ? 'Gerando...' : 'Gerar PDF do contrato'}</button>
        </div>
        {salvo && texto === contrato?.texto && <div className="mt-2 text-xs text-ok">Contrato salvo.</div>}
        <textarea className="input mt-3 min-h-[520px] w-full font-mono text-xs leading-relaxed" value={texto} onChange={(e) => { setTexto(e.target.value); setSalvo(false) }} />
        <p className="mt-2 text-xs text-muted">Antes de usar, peça para um advogado revisar. O contrato precisa ser assinado antes do primeiro PER/DCOMP.</p>
      </div>
    </div>
  )
}
