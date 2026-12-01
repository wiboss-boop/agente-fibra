"""Qué documento de Polar se descarga como «boletín OK» de una orden.

  venv/bin/python3 -m unittest tests.test_boletin_ok -v

Los nombres son los que pinta Polar en el botón de cada documento (noviembre de 2026).
"""
import unittest

from src.scrapers.orange import _is_boletin_ok


class CierreDeAveria(unittest.TestCase):
    def test_nombre_nuevo_sin_de_y_con_averia(self):
        # Así llega desde noviembre de 2026: no se reconocía y la avería quedaba sin código
        self.assertTrue(_is_boletin_ok("11/11/2026 - MM - Cierre incidencia avería OK #4"))
        self.assertTrue(_is_boletin_ok("19/11/2026 - MM - Cierre incidencia avería OK #5"))

    def test_nombres_anteriores_siguen_valiendo(self):
        self.assertTrue(_is_boletin_ok("Cierre de incidencia OK"))
        self.assertTrue(_is_boletin_ok("MM - Cierre de incidencia avería OK #4"))
        self.assertTrue(_is_boletin_ok("Cierre OK"))
        self.assertTrue(_is_boletin_ok("Boletín digital Avería OK"))
        self.assertTrue(_is_boletin_ok("Boletín digital Posventa"))

    def test_ko_con_actuacion_no_es_un_cierre_ok(self):
        self.assertFalse(_is_boletin_ok("03/11/2026 - MM - Cierre de incidencia avería KO con actuación #3"))
        self.assertFalse(_is_boletin_ok("MM - Cierre incidencia avería KO con actuación #3"))

    def test_otros_documentos_de_la_orden_no_cuentan(self):
        self.assertFalse(_is_boletin_ok("12/11/2026 - Parte Seguridad y Salud (PRL) MM #4"))
        self.assertFalse(_is_boletin_ok("09/11/2026 - MM - Parte de Avería de TV KO"))
        self.assertFalse(_is_boletin_ok("03/11/2026 - Boletín digital Instalación OK #55"))


class Instalaciones(unittest.TestCase):
    def test_reutilizacion_de_la_acometida(self):
        self.assertTrue(_is_boletin_ok("03/11/2026 - OSP - Reutilización de la acometida v4 #5"))
        self.assertTrue(_is_boletin_ok("04/11/2026 - MM - Reutilizacion de la acometida v4 #5"))


if __name__ == "__main__":
    unittest.main()
