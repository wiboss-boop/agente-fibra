"""Qué día de cada semana se apunta a quien tiene el contrato por semana (RICARDO D).

  venv/bin/python3 -m unittest tests.test_jornada_semanal -v
"""
import unittest

from scripts.gen_jornada_mensual import dias_semanales


class Diciembre2026(unittest.TestCase):
    # El 1 es martes; los lunes son 7, 14, 21 y 28.

    def test_sin_altas_se_apunta_cada_lunes(self):
        self.assertEqual(dias_semanales(2026, 12, set()), [7, 14, 21, 28])

    def test_con_altas_se_apunta_el_primer_dia_que_las_hizo(self):
        self.assertEqual(dias_semanales(2026, 12, {9, 10, 11, 23}), [9, 14, 23, 28])

    def test_varios_dias_con_altas_en_la_semana_siguen_siendo_uno(self):
        self.assertEqual(len(dias_semanales(2026, 12, set(range(1, 32)))), 4)

    def test_los_dias_antes_del_primer_lunes_son_de_la_semana_de_noviembre(self):
        # El lunes 30-nov ya se apuntó en el registro de noviembre
        self.assertEqual(dias_semanales(2026, 12, {1, 2, 3})[0], 7)

    def test_la_ultima_semana_no_se_sale_del_mes(self):
        self.assertEqual(dias_semanales(2026, 12, {31})[-1], 31)


class MesDelAlta(unittest.TestCase):
    def test_alta_en_lunes(self):
        # Noviembre de 2026: alta el lunes 16
        self.assertEqual(dias_semanales(2026, 11, set(), desde=16), [16, 23, 30])

    def test_alta_a_mitad_de_semana_cuenta_esa_semana_desde_el_alta(self):
        # Alta el miércoles 18-nov
        self.assertEqual(dias_semanales(2026, 11, set(), desde=18), [18, 23, 30])
        self.assertEqual(dias_semanales(2026, 11, {20}, desde=18), [20, 23, 30])

    def test_alta_antes_del_primer_lunes_del_mes(self):
        # Alta el miércoles 2-dic: su primera semana va del 2 al 6
        self.assertEqual(dias_semanales(2026, 12, set(), desde=2), [2, 7, 14, 21, 28])


if __name__ == "__main__":
    unittest.main()
