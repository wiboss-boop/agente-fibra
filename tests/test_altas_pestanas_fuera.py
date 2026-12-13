"""Las órdenes de una pestaña que no está en TECS no van al ALTAS: que al menos se avise.

  venv/bin/python3 -m unittest tests.test_altas_pestanas_fuera -v
"""
import unittest
from unittest.mock import MagicMock

from scripts import gen_altas_mensual as altas
from scripts import crear_sheet_mensual as nuevo
from scripts.gen_jornada_mensual import MAPEO


def servicio(filas_por_pestana):
    """Un servicio de Sheets que devuelve esas filas para '<pestaña>'!A3:E."""
    service = MagicMock()

    def get(spreadsheetId, range):
        pestana = range.split("!")[0].strip("'")
        respuesta = MagicMock()
        respuesta.execute.return_value = {"values": filas_por_pestana[pestana]}
        return respuesta

    service.spreadsheets.return_value.values.return_value.get.side_effect = get
    return service


SIN_ALTAS = [["01/12/2026", "-", "SIN ALTAS"], ["02/12/2026", "-", "SIN ALTAS"]]
CON_ORDENES = SIN_ALTAS + [["03/12/2026", "1527100000", "MM17"], ["03/12/2026", "ATC-9000000", "AVERIA OK"]]


class PestanasFueraDelAltas(unittest.TestCase):

    def setUp(self):
        altas.SID = "sheet-de-prueba"   # en el script lo pone main() según el mes

    def test_quien_se_fue_sin_ordenes_no_avisa(self):
        s = servicio({"YOHAN": SIN_ALTAS, "ERCS": []})
        self.assertEqual(altas.ordenes_fuera_del_altas(s, {"YOHAN", "ERCS", "HANS"}), {})

    def test_quien_se_fue_con_ordenes_avisa_con_cuantas(self):
        s = servicio({"YOHAN": CON_ORDENES, "ERCS": []})
        self.assertEqual(altas.ordenes_fuera_del_altas(s, {"YOHAN", "ERCS", "HANS"}), {"YOHAN": 2})

    def test_no_mira_las_pestanas_que_no_son_de_tecnico_ni_las_de_tecs(self):
        s = servicio({})   # si pidiera alguna, fallaría con KeyError
        pestanas = {"Base", "Hoja6", "Hoja1", "Descuentos", "Discrepancias AGOSTO"} | set(altas.TECS)
        self.assertEqual(altas.ordenes_fuera_del_altas(s, pestanas), {})


class ListasDeTecnicos(unittest.TestCase):

    def test_el_sheet_nuevo_y_el_altas_llevan_los_mismos_tecnicos(self):
        self.assertEqual(sorted(nuevo.TECNICOS), sorted(altas.TECS))

    def test_el_sheet_nuevo_nace_sin_quien_ya_no_trabaja(self):
        for retirado in ("ERCS", "LUIS E", "YOHAN", "CRISTIAN"):
            self.assertNotIn(retirado, nuevo.ORDEN)
            self.assertNotIn(retirado, altas.TECS)
            self.assertIsNone(MAPEO[retirado][0], retirado)


if __name__ == "__main__":
    unittest.main()
