"""Mês conferido pela usuária: sai do alerta de vendas fora da EFD e a observação vai para o aviso dos relatórios."""
from app.engine import periodo


def test_aviso_inclui_observacao_do_mes_conferido():
    conf = dict(completo=False, ini="2030-01", fim="2030-02", meses_ok=1, total_meses=2, importar=[],
                nao_declaradas=dict(notas=0, valor=0, meses=[]),
                conferidos=[dict(periodo="2030-02", notas=10, valor=1000.0, obs="pago via DCTF")])
    assert "02/2030: vendas fora da EFD conferidas (pago via DCTF)" in periodo.aviso(conf)
