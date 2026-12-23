# Regras de ICMS de SC usadas na sugestão por item (Validar SPED)

Fontes (arquivos da SEF/SC entregues pelo usuário, guardados fora do repositório): RICMS/SC-01 texto principal
(art. 26 e 27), Anexo 2 (benefícios) e Tabela 5.2 de cBenef por CST.

| Regra | Onde |
|---|---|
| Alíquota interna 17% (art. 26, I); 25% supérfluos (II, b, só cosméticos 3303-3307 por enquanto) | `regras_base.json` `icms_aliquota_modal` / `icms_aliquota_ncm` |
| 12%: louças sanitárias 6910 (III, i), cerâmica 6907/6908 (III, j), pré-moldados 6810 (III, l), diesel (III, g) | `icms_aliquota_ncm` |
| 12% para contribuinte de SC (III, n, desde 01/03/2020), menos 25%, uso/consumo/ativo, têxteis do fabricante, energia, gasolina e álcool (§ 5º) | `sugestao_icms.py` |
| Interestadual 12% (MG, PR, RJ, RS, SP), 7% (demais), 4% importado (art. 27) | `sugestao_icms.py` |
| Isenção hortifrútis (Anexo 2, art. 2º, I, cBenef SC810027), ovos (II, SC810028), maçã e pera (LXXVI, SC810091) | `sugestao_icms.py` |
| Cesta básica: carga de 7% (Anexo 2, art. 11-A, cBenef SC820030) | `regras_base.json` `icms_cesta_basica` |
| Isento na venda interna a consumidor final, de 01/09/2025 a 31/12/2026: farinha de trigo/milho/mandioca/arroz, feijão preto e carioquinha, arroz polido/parboilizado/integral (Anexo 2, art. 1º, XXXVI e XXXVII; Leis 19.397/2025 e 19.837/2026). Feijão vermelho e arroz arbóreo, basmati etc. ficam nos 7%. Compra para essa revenda: crédito vedado (RICMS, art. 35, II), o programa só avisa | `regras_base.json` `icms_isencao_consumidor` |
| ST de SC (Anexo 1-A) | `regras_base.json` `icms_st_incluidos` |
| 581 cBenef com tipo, CST, dispositivo, NCMs citados no texto, condições e vigência | `rules/beneficios_sc.json` (gerado por `build/extrair_beneficios_sc.py`) |

Do Anexo 1 (carregado em 21/12/2026), em `regras_base.json`:
- 25%: Seção I (bebidas alcoólicas 2203-2208, fumo 2402/2403, cosméticos 3303-3307, peleteria cap. 43, armas cap. 93).
- 12% para todos: Seção II, consumo popular (lista por descrição, NCMs atribuídos com confiança MEDIA) e Seção III, produtos
  primários em estado natural; Seção XXXII, cesta básica da construção civil.
- Redução por carga (`icms_reducao_carga`): Seção XIX informática (Anexo 2, art. 7º, VII, carga 12%, cBenef SC820006) e
  Seção XI ferros e aços (art. 7º, IV, carga 12%, até 31/12/2026, cBenef SC820004).
- NCMs das Seções XI, XIX e XXXII extraídos por `build/extrair_secoes_anexo1.py`.
Isso também muda os motores de recuperação (alíquota esperada): cerveja passa a 25% e arroz sem cesta a 12%.

## Exceções por produto (2.1.31): o mesmo NCM muda de tratamento pela descrição
- Isentos: cebola com NCM 0712.20 (o da fresca é 0703.10.19), tempero verde e cebolinha, milho verde (Anexo 2, art. 2º, I). Congelado, seco, cozido ou temperado não é isento (§ 9º).
- 12%, e não 7%: carne temperada (Anexo 1, Seção II, itens 1 e 22). 12%: macarrão instantâneo (item 12, RN COPAT 61/2008), banha 1501.20, pães com NCM 1901.20 (itens 13 e 19).
- 7%: macarrão de sêmola (só o grano duro fica fora), pão francês com NCM 1901.20, massa de pão (Anexo 2, art. 11-A, II, III e XIII).
- 17%: massa de pastel e de lasanha, uva-passa, conexão que não é soldável (Anexo 1, Seção XXXII, 2.5 e 2.6), mistura para pássaros, curry e colorau.
- ST: refrigerante abreviado (CC, CCO, FTA, SCHW, FYS, H2O, tubaína). Achocolatado e bebida láctea não são refrigerante.

## Crédito das compras (2.1.31), sozinho e com desfazer
- Venda isenta a consumidor final: sem crédito (RICMS/SC, art. 35, II).
- Produto da cesta vendido a 7% (ao menos 90% do valor do mês): fica 58,333% do destacado (Lei 10.297/96, art. 23; RICMS/SC, art. 30), também na compra que já veio a 7%. Esta última parte é decisão da usuária de 23/12/2026, com consulta à SEF. Produto desmembrado (5.926) segue as vendas das peças de mesmo NCM (4 dígitos).
- Compra fora das planilhas da SEFAZ do mês: a redução é pelo item do SPED (CST x20, ou x90 se veio com base cheia).
- Cópia corrigida em outro computador (2.1.32): compra com CST x20 e carga de 4,08% (7% x 58,333%) só existe depois da redução. Com um item assim no arquivo, o x20 a 7% sem memória não é reduzido de novo. O x90 com base parcial também não.
- Compra em 1.403 de produto da lista de ST, sem ICMS: CST x60, e não x90 (2.1.32). CST 51, 61 e x90 com base proporcional ficam como estão.
- Item que volta de uso e consumo para revenda leva o crédito destacado na nota (2.1.32).
