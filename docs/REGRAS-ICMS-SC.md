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
| ST de SC (Anexo 1-A) | `regras_base.json` `icms_st_incluidos` |
| 581 cBenef com tipo, CST, dispositivo, NCMs citados no texto, condições e vigência | `rules/beneficios_sc.json` (gerado por `build/extrair_beneficios_sc.py`) |

O que depende do Anexo 1 (ainda não carregado): 25% de todos os supérfluos (Seção I), 12% de consumo popular (Seção II) e
produtos primários (Seção III), informática (Seção XIX, Anexo 2 art. 7º, VII), ferros e aços (Seção XI), cesta básica
da construção civil (Seção XXXII).
