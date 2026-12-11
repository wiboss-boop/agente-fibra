"""Instalaciones de Orange que usan la acometida de la comunidad (ICT).

  venv/bin/python3 -m unittest tests.test_acometida_ict -v

El texto es el del PDF «Datos acometida» de Polar tal como lo extrae pdfplumber
(noviembre de 2026), con los datos del cliente cambiados.
"""
import unittest

from src.parsers.pdf_parser import _codigo_orange, _reutiliza_acometida

_CABECERA = """Datos acometida
Nombre del técnico: TECNICO PRUEBA
Identificador OT: MYSIM_00000001
Fecha y hora: 04/11/2026 10:32
IUA: J00000AAA000
Gescal 37: 00000000000000000 0000
Tipo Cliente:
Tipo Orden: Alta FTTH y VOIP
--TipoOT: Alta FTTH y VOIP --TipoCliente:
"""

ICT = _CABECERA + """--Reutiliza Acometida: Acometida de la comunidad ICT --Necesita Reutilizar: --Alta Portabilidad:
¿La acometida es reutilizada?:
• Acometida de la comunidad ICT
Operador acometida anterior:
SIN DEFINIR
Código acometida anterior: SIN
Foto de la roseta con visibilidad del IUA:
Acometida de la comunidad ICT
¿Tiene la acometida reutilizada una etiqueta “Datamatrix”?:
• No tiene etiqueta “Datamatrix”
P: 1/1
"""

REUTILIZADA = _CABECERA + """--Reutiliza Acometida: SI --Necesita Reutilizar: --Alta Portabilidad:
¿La acometida es reutilizada?:
• SI
P: 1/1
"""

NUEVA_30M = _CABECERA + """--Reutiliza Acometida: NO --Necesita Reutilizar: --Alta Portabilidad:
¿La acometida es reutilizada?:
• NO
Modelo del componente: ACOMETIDA EXTERIOR 030M PRODIGY ETIQ
Acción: Alta
P: 1/1
"""


class AcometidaDeLaComunidad(unittest.TestCase):
    def test_se_apunta_como_reutilizada(self):
        # Antes no era ni SI ni NO y la instalación se quedaba sin código
        self.assertIs(_reutiliza_acometida(ICT), True)
        self.assertEqual(_codigo_orange(ICT), ("MM17", False))

    def test_con_un_cable_declarado_no_se_decide_a_ciegas(self):
        texto = ICT + "Modelo del componente: ACOMETIDA EXTERIOR 030M PRODIGY ETIQ\nAcción: Alta\n"
        self.assertEqual(_codigo_orange(texto), (None, True))

    def test_bandera_no_y_respuesta_ict_se_contradicen(self):
        texto = ICT.replace("--Reutiliza Acometida: Acometida de la comunidad ICT",
                            "--Reutiliza Acometida: NO")
        self.assertIsNone(_reutiliza_acometida(texto))
        self.assertEqual(_codigo_orange(texto), (None, True))


class LoQueYaFuncionaba(unittest.TestCase):
    def test_reutilizada(self):
        self.assertEqual(_codigo_orange(REUTILIZADA), ("MM17", False))

    def test_nueva_con_metros(self):
        self.assertEqual(_codigo_orange(NUEVA_30M), ("MM02", False))

    def test_nueva_sin_metros_va_a_incidencia(self):
        texto = NUEVA_30M.replace("Modelo del componente: ACOMETIDA EXTERIOR 030M PRODIGY ETIQ\n", "")
        self.assertEqual(_codigo_orange(texto), (None, True))

    def test_sin_respuesta_va_a_incidencia(self):
        self.assertEqual(_codigo_orange(_CABECERA + "P: 1/1\n"), (None, True))


if __name__ == "__main__":
    unittest.main()
