-- Recuperador de Tributos - modelo de dados (SQLite)
-- Equivalente ao modelo PostgreSQL do projeto; SQLite foi escolhido por rodar
-- dentro do próprio programa, sem servidor de banco de dados.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS empresas (
    regime_manual TEXT,                          -- regime informado pelo usuário (sem EFD-Contribuições)
    id            INTEGER PRIMARY KEY,
    cnpj          TEXT NOT NULL UNIQUE,      -- CNPJ do estabelecimento principal (14 dígitos)
    raiz_cnpj     TEXT NOT NULL,             -- 8 primeiros dígitos (agrupa filiais)
    nome          TEXT,
    uf            TEXT,
    regime        TEXT,                      -- LUCRO_REAL, LUCRO_PRESUMIDO, SIMPLES, MISTO
    ind_ativ      TEXT,                      -- 0 industrial, 1 serviços, 2 comércio... (0000 EFD-Contribuições)
    criado_em     TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS arquivos_sped (
    id            INTEGER PRIMARY KEY,
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    tipo          TEXT NOT NULL,             -- EFD_CONTRIB, EFD_ICMS_IPI, XML_NFE
    nome          TEXT,
    caminho       TEXT,
    hash          TEXT NOT NULL UNIQUE,      -- SHA-256 do conteúdo (evita importar o mesmo arquivo 2x)
    periodo_ini   TEXT,
    periodo_fim   TEXT,
    finalidade    TEXT,                      -- original / retificadora
    regime        TEXT,                      -- EFD-Contribuições: regime do período (registro 0110)
    assinado      INTEGER,                   -- 1 = tem a assinatura digital do PVA (arquivo transmitido)
    le_ajustes    INTEGER,                   -- 1 = importado por versão que grava M220/M620 (1.4.25+)
    cnpj          TEXT,                      -- SPED: CNPJ do registro 0000
    qtd_registros INTEGER,
    importado_em  TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS notas_fiscais (
    id            INTEGER PRIMARY KEY,
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    arquivo_id    INTEGER NOT NULL REFERENCES arquivos_sped(id) ON DELETE CASCADE,
    origem        TEXT NOT NULL,             -- SPED_CONTRIB, SPED_ICMS, XML
    chave         TEXT,
    modelo        TEXT,
    serie         TEXT,
    numero        TEXT,
    data          TEXT,
    periodo       TEXT,                      -- AAAA-MM
    ind_oper      TEXT,                      -- 0 entrada, 1 saída
    ind_emit      TEXT,                      -- 0 emissão própria, 1 terceiros
    cnpj_emit     TEXT,
    cnpj_part     TEXT,
    crt_emit      TEXT,                      -- XML: regime tributário do emitente (1/2/4 = Simples Nacional)
    fin_nfe       TEXT,                      -- XML: finalidade (1 normal, 2 complementar, 3 ajuste, 4 devolução)
    chave_ref     TEXT,                      -- XML: chave da nota referenciada (refNFe), ex.: a venda devolvida
    vl_cred_sn    REAL,
    resumo_pis    TEXT,                      -- EFD-Contribuições: C175 da NFC-e (JSON por CFOP/CST)                      -- XML: crédito de ICMS permitido ao comprador de fornecedor do Simples
    cod_sit       TEXT,
    cancelada     INTEGER DEFAULT 0,
    vl_doc        REAL,
    vl_icms       REAL,
    vl_icms_st    REAL,
    vl_pis        REAL,
    vl_cofins     REAL,
    ind_pag       TEXT,                      -- XML: indicador da forma de pagamento (0 à vista, 1 a prazo)
    mod_frete     TEXT,                      -- XML: modalidade do frete (transp/modFrete)
    dt_sai        TEXT,                      -- XML: data de saída/entrada (dhSaiEnt), se informada
    cred_sn_txt   TEXT,                      -- XML do Simples sem o valor do crédito: "nao" (o texto nega) ou "sem_valor"
    cnpj_estab    TEXT                       -- CNPJ do estabelecimento da empresa na nota (SPED: 0000/C010; XML: emitente
                                             -- na emissão própria, destinatário nas compras)
);
CREATE INDEX IF NOT EXISTS ix_nf_chave ON notas_fiscais(chave);
CREATE INDEX IF NOT EXISTS ix_nf_emp ON notas_fiscais(empresa_id, origem, periodo);

CREATE TABLE IF NOT EXISTS itens_nota (
    id            INTEGER PRIMARY KEY,
    nota_id       INTEGER REFERENCES notas_fiscais(id) ON DELETE CASCADE,
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    arquivo_id    INTEGER NOT NULL REFERENCES arquivos_sped(id) ON DELETE CASCADE,
    origem        TEXT NOT NULL,             -- registro de origem: C170, C181, C185, C191, C195, XML
    periodo       TEXT,
    data          TEXT,
    chave         TEXT,
    num_doc       TEXT,
    ind_oper      TEXT,
    cnpj_part     TEXT,
    num_item      TEXT,
    cod_item      TEXT,
    descricao     TEXT,
    ncm           TEXT,
    cfop          TEXT,
    unidade       TEXT,
    qtd           REAL,
    vl_item       REAL,
    vl_desc       REAL,
    cst_icms      TEXT,
    vl_bc_icms    REAL,
    aliq_icms     REAL,
    vl_icms       REAL,
    vl_bc_icms_st REAL,
    vl_icms_st    REAL,
    vl_ipi        REAL,
    cst_pis       TEXT,
    vl_bc_pis     REAL,
    aliq_pis      REAL,
    vl_pis        REAL,
    cst_cofins    TEXT,
    vl_bc_cofins  REAL,
    aliq_cofins   REAL,
    vl_cofins     REAL,
    cst_ibscbs    TEXT,
    cclasstrib    TEXT,
    vl_frete      REAL,                      -- XML: frete, seguro e outras despesas do item (vFrete, vSeg, vOutro)
    vl_seg        REAL,
    vl_outro      REAL,
    vl_cred_sn    REAL,                      -- XML: crédito de ICMS do Simples Nacional do item (vCredICMSSN)
    aliq_icms_st  REAL,                      -- XML: alíquota do ICMS-ST (pICMSST)
    gtin          TEXT,                      -- código de barras da unidade comercial (cEAN) e da tributável (cEANTrib)
    gtin_trib     TEXT,
    cest          TEXT
);
CREATE INDEX IF NOT EXISTS ix_itens_emp ON itens_nota(empresa_id, origem, periodo);
CREATE INDEX IF NOT EXISTS ix_itens_chave ON itens_nota(chave);

CREATE TABLE IF NOT EXISTS produtos (
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    cod_item      TEXT NOT NULL,
    descricao     TEXT,
    ncm           TEXT,
    tipo_item     TEXT,                      -- 0200 TIPO_ITEM: 00 revenda, 01 matéria-prima, 07 uso e consumo...
    unidade       TEXT,
    PRIMARY KEY (empresa_id, cod_item)
);

CREATE TABLE IF NOT EXISTS apuracoes (
    id            INTEGER PRIMARY KEY,
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    arquivo_id    INTEGER NOT NULL REFERENCES arquivos_sped(id) ON DELETE CASCADE,
    periodo       TEXT NOT NULL,
    tributo       TEXT NOT NULL,             -- PIS, COFINS, ICMS
    debitos       REAL,
    creditos      REAL,
    valor_recolher REAL,
    saldo_credor  REAL,
    UNIQUE (empresa_id, periodo, tributo)
);

CREATE TABLE IF NOT EXISTS ajustes_contrib (    -- EFD-Contribuições: M220/M225 (PIS) e M620/M625 (COFINS)
    id            INTEGER PRIMARY KEY,
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    arquivo_id    INTEGER NOT NULL REFERENCES arquivos_sped(id) ON DELETE CASCADE,
    periodo       TEXT NOT NULL,
    tributo       TEXT NOT NULL,             -- PIS, COFINS
    nivel         TEXT NOT NULL,             -- AJUSTE (M220/M620) ou DETALHE (M225/M625)
    ind_aj        TEXT,                      -- 0 redução, 1 acréscimo
    cod_aj        TEXT,                      -- Tabela 4.3.8 (11 = redução linear da LC 224/2025)
    valor         REAL,
    cst           TEXT,
    vl_bc         REAL,
    aliq          REAL,
    data          TEXT,
    chave         TEXT,                      -- chave de acesso citada no detalhamento, se houver
    descricao     TEXT
);
CREATE INDEX IF NOT EXISTS ix_ajustes_empresa ON ajustes_contrib (empresa_id, periodo);

CREATE TABLE IF NOT EXISTS tabela_ncm_regras (
    codigo        TEXT PRIMARY KEY,          -- identificador estável da regra
    tipo          TEXT NOT NULL,             -- MONOFASICO, ALIQ_ZERO, ICMS_ALIQ_UF
    grupo         TEXT,
    ncm_prefixos  TEXT NOT NULL,             -- JSON: lista de prefixos de NCM (só dígitos)
    excecoes      TEXT,                      -- JSON: prefixos excluídos
    uf            TEXT,
    valor         REAL,
    vigencia_ini  TEXT,
    vigencia_fim  TEXT,
    fundamento    TEXT NOT NULL,
    confianca     TEXT NOT NULL,             -- ALTA, MEDIA, BAIXA
    observacao    TEXT,
    versao_base   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analises (
    desatualizada INTEGER DEFAULT 0,             -- arquivos da empresa mudaram depois desta análise
    id            INTEGER PRIMARY KEY,
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    criado_em     TEXT DEFAULT CURRENT_TIMESTAMP,
    periodo_ini   TEXT,
    periodo_fim   TEXT,
    filtro_ini    TEXT,                      -- período escolhido por quem analisou (AAAA-MM); vazio = tudo
    filtro_fim    TEXT,
    versao_regras TEXT,
    base_atualizada_em TEXT,
    selic_ate     TEXT,
    data_corte_prescricao TEXT,
    status        TEXT,
    resumo_json   TEXT,
    avisos_json   TEXT
);

CREATE TABLE IF NOT EXISTS creditos_identificados (
    id            INTEGER PRIMARY KEY,
    analise_id    INTEGER NOT NULL REFERENCES analises(id) ON DELETE CASCADE,
    modulo        TEXT,                      -- PIS_COFINS, ICMS, CRUZAMENTO
    tese          TEXT NOT NULL,
    tributo       TEXT NOT NULL,             -- PIS, COFINS, ICMS
    periodo       TEXT,
    data          TEXT,
    chave         TEXT,
    num_doc       TEXT,
    num_item      TEXT,                      -- número do item na nota (C170 / det nItem)
    cod_item      TEXT,
    descricao     TEXT,
    ncm           TEXT,
    cfop          TEXT,
    cst_escriturado TEXT,
    cst_correto   TEXT,
    base_original REAL,
    base_correta  REAL,
    valor_pago    REAL,
    valor_recuperar REAL,                    -- valor apurado da tese (antes de limites)
    valor_restituivel REAL,                  -- parte que vira dinheiro/compensação
    valor_saldo_credor REAL,                 -- parte que só vira saldo credor
    valor_corrigido REAL,                    -- restituível + Selic
    natureza      TEXT,                      -- RESTITUICAO, CREDITO_EXTEMPORANEO, RISCO
    via           TEXT,                      -- ADMINISTRATIVO_FEDERAL, ADMINISTRATIVO_ESTADUAL, JUDICIAL
    fundamento    TEXT,
    confianca     TEXT,
    regra_codigo  TEXT,
    prescrito     INTEGER DEFAULT 0,
    excluido      INTEGER DEFAULT 0,
    observacao    TEXT
);
CREATE INDEX IF NOT EXISTS ix_cred_analise ON creditos_identificados(analise_id, tese);
-- EFD ICMS/IPI: registro analítico do documento (C190), por CST/CFOP/alíquota. É o único detalhe das vendas
-- em NFC-e e NF-e própria no SPED Fiscal.
CREATE TABLE IF NOT EXISTS analitico_icms (
    id            INTEGER PRIMARY KEY,
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    arquivo_id    INTEGER NOT NULL REFERENCES arquivos_sped(id) ON DELETE CASCADE,
    nota_id       INTEGER REFERENCES notas_fiscais(id) ON DELETE CASCADE,
    cst_icms      TEXT,
    cfop          TEXT,
    aliq_icms     REAL,
    vl_opr        REAL,
    vl_bc_icms    REAL,
    vl_icms       REAL,
    vl_bc_icms_st REAL,
    vl_icms_st    REAL
);
CREATE INDEX IF NOT EXISTS ix_c190_emp ON analitico_icms(empresa_id);
CREATE INDEX IF NOT EXISTS ix_c190_nota ON analitico_icms(nota_id);
CREATE INDEX IF NOT EXISTS ix_c190_arq ON analitico_icms(arquivo_id);
-- chaves estrangeiras indexadas: exclusão de empresa/arquivo e consultas por nota ficam rápidas
CREATE INDEX IF NOT EXISTS ix_itens_nota ON itens_nota(nota_id);
CREATE INDEX IF NOT EXISTS ix_itens_arquivo ON itens_nota(arquivo_id);
CREATE INDEX IF NOT EXISTS ix_nf_arquivo ON notas_fiscais(arquivo_id);
CREATE INDEX IF NOT EXISTS ix_arq_empresa ON arquivos_sped(empresa_id);
CREATE INDEX IF NOT EXISTS ix_analises_empresa ON analises(empresa_id);

CREATE TABLE IF NOT EXISTS revisoes_ncm (
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    ncm           TEXT NOT NULL,
    tese          TEXT NOT NULL,
    decisao       TEXT NOT NULL,             -- CONFIRMADO, DESCARTADO
    revisado_em   TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (empresa_id, ncm, tese)
);

CREATE TABLE IF NOT EXISTS selic (
    competencia   TEXT PRIMARY KEY,          -- AAAA-MM
    taxa          REAL NOT NULL,             -- % no mês (BCB, série SGS 4390)
    atualizado_em TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS atualizacoes (
    id            INTEGER PRIMARY KEY,
    executado_em  TEXT DEFAULT CURRENT_TIMESTAMP,
    fonte         TEXT,
    status        TEXT,                      -- OK, ALTERADA, ERRO, SEM_MUDANCA
    detalhe       TEXT
);

CREATE TABLE IF NOT EXISTS fontes_monitoradas (
    url           TEXT PRIMARY KEY,
    nome          TEXT,
    hash          TEXT,
    verificado_em TEXT,
    alterado_em   TEXT,
    pendente_revisao INTEGER DEFAULT 0
);

-- Catálogo de produtos aprendido das planilhas e XMLs da Consulta de NCM (busca por nome do produto)
CREATE TABLE IF NOT EXISTS catalogo_produtos (
    id            INTEGER PRIMARY KEY,
    codigo        TEXT,
    descricao     TEXT NOT NULL,
    desc_norm     TEXT NOT NULL,
    ncm           TEXT NOT NULL,
    cclasstrib    TEXT,
    origem        TEXT,
    empresa       TEXT,
    criado_em     TEXT DEFAULT CURRENT_TIMESTAMP,
    vezes         INTEGER DEFAULT 1,
    UNIQUE (desc_norm, ncm)
);
CREATE INDEX IF NOT EXISTS ix_catalogo_ncm ON catalogo_produtos (ncm);
CREATE INDEX IF NOT EXISTS ix_catalogo_codigo ON catalogo_produtos (codigo);

-- Usuários e sessões (acesso pela rede do escritório)
CREATE TABLE IF NOT EXISTS usuarios (
    id            INTEGER PRIMARY KEY,
    nome          TEXT NOT NULL,
    login         TEXT NOT NULL UNIQUE,
    senha_hash    TEXT NOT NULL,
    admin         INTEGER DEFAULT 0,
    ativo         INTEGER DEFAULT 1,
    trocar_senha  INTEGER DEFAULT 1,
    falhas        INTEGER DEFAULT 0,
    bloqueado_ate TEXT,
    ultimo_acesso TEXT,
    criado_em     TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS sessoes (
    token         TEXT PRIMARY KEY,
    usuario_id    INTEGER NOT NULL REFERENCES usuarios (id) ON DELETE CASCADE,
    criado_em     TEXT DEFAULT CURRENT_TIMESTAMP,
    expira_em     TEXT NOT NULL,
    ip            TEXT
);

-- Correções de cadastro escolhidas na Consulta de NCM, por cliente (CNPJ do emitente) e produto
CREATE TABLE IF NOT EXISTS correcoes_produtos (
    id            INTEGER PRIMARY KEY,
    cnpj          TEXT NOT NULL DEFAULT '',
    empresa       TEXT,
    codigo        TEXT,
    descricao     TEXT NOT NULL,
    desc_norm     TEXT NOT NULL,
    ncm_informado TEXT NOT NULL,
    ncm_correto   TEXT NOT NULL,
    cclasstrib    TEXT NOT NULL,
    usuario       TEXT,
    criado_em     TEXT DEFAULT CURRENT_TIMESTAMP,
    enviado_em    TEXT,                      -- quando foi para o cliente na planilha de correção
    UNIQUE (cnpj, desc_norm, ncm_informado)
);

-- Precificação: clientes (regime e percentuais) e grupos de produto com margem
CREATE TABLE IF NOT EXISTS prec_clientes (
    id              INTEGER PRIMARY KEY,
    cnpj            TEXT UNIQUE,
    nome            TEXT NOT NULL,
    uf              TEXT DEFAULT 'SC',
    regime          TEXT NOT NULL DEFAULT 'SIMPLES',   -- SIMPLES, SIMPLES_HIBRIDO, PRESUMIDO, REAL
    aliq_das        REAL DEFAULT 0,                   -- alíquota efetiva do DAS (%)
    parte_icms_das  REAL DEFAULT 33.5,                -- parcela do ICMS dentro do DAS (%), tirada quando há ST
    icms_interno    REAL DEFAULT 17,
    irpj_csll       REAL DEFAULT 2.28,                -- Presumido: % sobre a receita
    ir_real         REAL DEFAULT 34,                  -- Real: % sobre o lucro (estimativa)
    comissao        REAL DEFAULT 0,
    cartao          REAL DEFAULT 0,
    margem_padrao   REAL DEFAULT 30,
    cesta_sc        INTEGER DEFAULT 1,                -- aplica a carga de 7% da cesta básica de SC (art. 11-A)
    criado_em       TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS prec_grupos (
    id              INTEGER PRIMARY KEY,
    cliente_id      INTEGER NOT NULL REFERENCES prec_clientes (id) ON DELETE CASCADE,
    nome            TEXT NOT NULL,
    ncm_prefixos    TEXT DEFAULT '',                  -- separados por vírgula (ex.: 22, 2106)
    margem          REAL NOT NULL,
    icms            REAL                               -- alíquota de ICMS própria do grupo (opcional)
);

-- Participantes lidos dos XMLs (emitente e destinatário): o "Corrigir SPED pelo SEFAZ" cadastra no 0150 quem falta
CREATE TABLE IF NOT EXISTS participantes_xml (
    cnpj          TEXT PRIMARY KEY,          -- CNPJ ou CPF (só dígitos)
    nome          TEXT,
    ie            TEXT,
    cod_mun       TEXT,
    uf            TEXT,
    endereco      TEXT,
    numero        TEXT,
    complemento   TEXT,
    bairro        TEXT,
    atualizado_em TEXT DEFAULT CURRENT_TIMESTAMP
);

-- Provas para o PER/DCOMP: dados do DARF pago e andamento do pedido, por competência e tributo (um pedido por DARF)
CREATE TABLE IF NOT EXISTS perdcomp_darf (
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    periodo       TEXT NOT NULL,             -- AAAA-MM
    tributo       TEXT NOT NULL,             -- PIS, COFINS
    data_pagto    TEXT,                      -- data de arrecadação do DARF (dela conta o prazo de 5 anos)
    principal     REAL,                      -- valor principal pago
    multa         REAL,
    juros         REAL,
    num_darf      TEXT,
    efd_retificada  INTEGER DEFAULT 0,
    dctf_retificada INTEGER DEFAULT 0,
    num_perdcomp  TEXT,
    codigo        TEXT,                      -- código da receita, da lista de pagamentos do e-CAC
    qtd_darfs     INTEGER DEFAULT 1,         -- mês pago em mais de um DARF: cada um é um pedido
    atualizado_em TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (empresa_id, periodo, tributo)
);

-- Mês que a usuária já conferiu (ex.: vendas fora da EFD com o imposto pago pela DCTF): sai do alerta, a observação vai
-- para a análise e os relatórios
CREATE TABLE IF NOT EXISTS periodo_conferido (
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    periodo       TEXT NOT NULL,             -- AAAA-MM
    obs           TEXT NOT NULL,
    usuario       TEXT,
    em            TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (empresa_id, periodo)
);

-- ECD: PIS e COFINS lançados na contabilidade, por mês (prova da apuração quando a EFD-Contribuições veio vazia)
CREATE TABLE IF NOT EXISTS ecd_pis_cofins (
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    arquivo_id    INTEGER NOT NULL REFERENCES arquivos_sped(id) ON DELETE CASCADE,
    periodo       TEXT NOT NULL,
    tributo       TEXT NOT NULL,
    debito        REAL,
    credito       REAL,
    receita       REAL,                      -- receita bruta de vendas do mês (conferência com as notas)
    PRIMARY KEY (empresa_id, periodo, tributo)
);

-- Respostas da contadora para o que nenhum arquivo do cliente diz (ex.: quem recebe o aluguel); sem resposta vale o menor risco
CREATE TABLE IF NOT EXISTS apuracao_respostas (
    empresa_id    INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    pergunta      TEXT NOT NULL,             -- aluguel
    valor         TEXT NOT NULL,             -- EMPRESA, PESSOA
    usuario       TEXT,
    em            TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (empresa_id, pergunta)
);

-- cadastro da empresa e da contabilidade e texto do contrato, editados na tela do dossiê
CREATE TABLE IF NOT EXISTS cadastros (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL,
    atualizado_em TEXT DEFAULT CURRENT_TIMESTAMP
);
