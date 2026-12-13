#!/usr/bin/env python3
"""Genera REGISTRO_JORNADA_<MES>.xlsx a partir del registro del mes anterior.

- Solo se llenan los días que el técnico trabajó (= días con al menos un alta en
  ALTAS_<MES>_<AÑO>.xlsx). Los demás quedan en blanco.
- Cada hoja conserva encabezado, formato, fórmula de total y firmas.
- La jornada de cada uno es la de su nómina (cotejada con la de noviembre de 2026):
    FULL (7h): 09:00 / 16:00 · 13:00 / 19:00 · ordinarias 7 · total 7
               Todos los de contrato a jornada completa; JOSE y RICARDO también, desde
               que pasaron a completa el 26-oct-2026.
    PART (4h): 11:00 · 15:00 · ordinarias 4 · total 4      (AYMAN: media jornada)
    PART9 (2h): 09:00 · 11:00 · ordinarias 2 · total 2     (RICARDO D)
- RICARDO D (el segundo Ricardo de alarmas) tiene el contrato por semana, no por día: se
  le apuntan 2 h UN día de cada semana, haya hecho las alarmas que haya hecho. Ver
  dias_semanales().
- DIEGO y JOEL ya no trabajan → hoja en blanco.
- Quien ya no trabaja puede no tener hoja en la plantilla (en noviembre de 2026 se quitaron
  las de JOEL, DIEGO, ERCS y LUIS E). Sin hoja y sin altas no hay nada que registrar; sin
  hoja y CON altas el registro quedaría incompleto, y eso sí para el script.
- Un trabajador nuevo no tiene hoja en la plantilla: se clona la de otro (HOJAS_NUEVAS) y
  se le pone su encabezado, que sale de config/trabajadores_registro.json. Ese fichero no
  va en git porque el repo es público y lleva NIF y NAF. Los días anteriores a su alta
  quedan en blanco y el periodo de liquidación empieza el día del alta.
- OJO: las hojas NO están todas alineadas — algunas no tienen fila "Periodo de
  liquidación", así que su rejilla arranca una fila más arriba. Por eso la rejilla se
  localiza por contenido ("Día del mes" / "Total horas mes"), no por fila fija.
- OJO 2: la plantilla es el registro del mes anterior, al que este mismo script le borró
  del calendario los días que sobraban. Al pasar de un mes de 30 días a uno de 31 hay que
  RESTAURAR el día 31 en la col A (la fila sigue existiendo y la fórmula del total ya la
  cubre); si no, ese día no se registra.
- No escribe encima de un registro que ya exista: después de generarlo se retoca a mano
  (vacaciones…) y regenerarlo se lo llevaría por delante. Para rehacerlo, --force.

Uso:  gen_jornada_mensual.py --mes JULIO [--anio 2026] [--plantilla X] [--altas Y] [--out Z]
                             [--force]
"""
import argparse
import calendar
import json
import sys
from datetime import date, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell

from src import meses
from src.reconciliation.extract import parse_date

MESES = {nombre: i + 1 for i, nombre in enumerate(meses.MESES)}

# hoja del registro -> (técnico en ALTAS, patrón)   None = dejar en blanco
# La hoja de JAMES se llamaba ALVARO hasta que el usuario la renombró en junio;
# se resuelve contra los nombres reales de la plantilla.
MAPEO = {
    "CRISTIAN":   (None,       "FULL"),   # trabajó hasta el 30-nov-2026; hoja en blanco
    "HANS":       ("HANS",     "FULL"),
    "JEAN MARCO": ("JEAN",     "FULL"),
    "JOEL":       (None,       "PART"),   # dejó de trabajar en sept-2026; hoja en blanco
    "JOSE":       ("JOSE",     "FULL"),   # entra el 16-oct-2026 en las alarmas de JOEL
    "RICARDO":    ("RICARDO",  "FULL"),   # entra el 21-oct-2026 en alarmas
    "RICARDO D":  ("RICARDO D", "PART9"), # alta el 16-nov-2026; en alarmas desde diciembre
    "JAMES":      ("JAMES",    "FULL"),
    "ERCS":       (None,       "FULL"),   # dejó de trabajar en oct-2026; hoja en blanco
    "YOHAN":      (None,       "FULL"),   # trabajó hasta el 30-nov-2026; hoja en blanco
    "MARTIN":     ("MARTIN",   "FULL"),
    "DIANA":      ("DIANA",    "FULL"),
    "DIEGO":      (None,       "FULL"),   # ya no trabaja; hoja en blanco
    "AYMAN":      ("AYMAN",    "PART"),
    "LUIS E":     (None,       "FULL"),   # dejó de trabajar en oct-2026; hoja en blanco
}
ALIAS_HOJA = {"JAMES": "ALVARO"}   # nombre alternativo si la plantilla es antigua

# Hojas con el contrato por semana: su patrón se apunta un solo día de cada semana.
SEMANAL = {"RICARDO D"}

# hoja nueva -> hoja de la plantilla que se clona para crearla (solo el mes de su alta:
# a partir del siguiente ya viene en la plantilla)
HOJAS_NUEVAS = {"JOSE": "JOEL", "RICARDO": "JOEL", "RICARDO D": "JOEL"}
DATOS_TRABAJADORES = Path(__file__).resolve().parents[1] / "config" / "trabajadores_registro.json"
CAMPOS_TRABAJADOR = ("nombre", "nif", "naf", "horas_contrato", "alta")


def dias_trabajados(path, mes_num):
    """Devuelve {tecnico: set(días)} a partir de las altas del mes."""
    wb = load_workbook(path, data_only=True)
    dias = {}
    for ws in wb.worksheets:
        s = set()
        for row in list(ws.iter_rows(values_only=True))[2:]:
            # el pie (SUBTOTAL ALTAS / DESCUENTOS / TOTAL…) no son días trabajados:
            # sus filas también traen fecha y concepto, así que hay que parar aquí.
            if row and row[1] == "SUBTOTAL ALTAS":
                break
            if not row or row[0] is None or row[1] in (None, "", "ORDEN"):
                continue
            fecha = parse_date(row[0])
            if fecha and fecha.month == mes_num:
                s.add(fecha.day)
        dias[ws.title] = s
    return dias


def _set(ws, fila, col, valor, fmt=None):
    cell = ws.cell(row=fila, column=col)
    if isinstance(cell, MergedCell):
        return
    cell.value = valor
    if fmt:
        cell.number_format = fmt


def _texto(ws, fila):
    v = ws.cell(fila, 1).value
    return str(v).strip() if v is not None else ""


def localizar(ws):
    """Devuelve (fila_dia1, fila_total, fila_periodo|None, fila_recibido|None)."""
    fila_header = fila_total = fila_periodo = fila_recibido = None
    for r in range(1, ws.max_row + 1):
        t = _texto(ws, r).lower()
        if t.startswith("día del mes") or t.startswith("dia del mes"):
            fila_header = r
        elif t.startswith("total horas mes"):
            fila_total = r
        elif t.startswith("periodo de liquidaci"):
            fila_periodo = r
        elif t.startswith("recibido por el trabajador"):
            fila_recibido = r + 1   # la fecha va en la fila siguiente, col A
    return fila_header + 2, fila_total, fila_periodo, fila_recibido


def escribir_full(ws, fila):
    _set(ws, fila, 2, "09:00")
    _set(ws, fila, 3, time(16, 0), "hh:mm")
    _set(ws, fila, 4, "13:00")
    _set(ws, fila, 5, "19:00")
    _set(ws, fila, 6, 7)
    _set(ws, fila, 9, 7)


def escribir_part(ws, fila):
    _set(ws, fila, 2, time(11, 0), "hh:mm")
    _set(ws, fila, 3, None)
    _set(ws, fila, 4, time(15, 0), "hh:mm")
    _set(ws, fila, 5, None)
    _set(ws, fila, 6, 4)
    _set(ws, fila, 9, 4)


def escribir_part9(ws, fila):
    _set(ws, fila, 2, time(9, 0), "hh:mm")
    _set(ws, fila, 3, None)
    _set(ws, fila, 4, time(11, 0), "hh:mm")
    _set(ws, fila, 5, None)
    _set(ws, fila, 6, 2)
    _set(ws, fila, 9, 2)


ESCRIBIR = {"FULL": escribir_full, "PART": escribir_part, "PART9": escribir_part9}


def dias_semanales(anio, mes_num, con_altas, desde=1):
    """Qué día de cada semana se apunta a quien tiene el contrato por semana.

    Uno por semana (de lunes a domingo): el primero en que hizo altas y, si esa semana
    no hizo ninguna, el lunes. Una semana partida entre dos meses es del mes en que cae
    su lunes, para no apuntarla dos veces; los días 1, 2… anteriores al primer lunes ya
    los cubrió el registro del mes pasado. La excepción es el mes del alta: si entró a
    mitad de semana, esa primera semana empieza el día del alta (`desde`).
    """
    dias_mes = calendar.monthrange(anio, mes_num)[1]
    lunes = [d for d in range(1, dias_mes + 1) if date(anio, mes_num, d).weekday() == 0]
    semanas = [(max(l, desde), min(l + 6, dias_mes)) for l in lunes]
    if desde > 1 and lunes and desde < lunes[0]:
        semanas.insert(0, (desde, lunes[0] - 1))
    elegidos = []
    for ini, fin in semanas:
        if ini > fin:
            continue        # semana entera anterior al alta
        con = [d for d in range(ini, fin + 1) if d in con_altas]
        elegidos.append(con[0] if con else ini)
    return elegidos


def datos_trabajador(hoja):
    """Encabezado de una hoja nueva, de config/trabajadores_registro.json."""
    try:
        datos = json.loads(DATOS_TRABAJADORES.read_text())[hoja]
    except (FileNotFoundError, KeyError):
        datos = {}
    faltan = [c for c in CAMPOS_TRABAJADOR if not datos.get(c)]
    if faltan:
        # Sin estos datos la hoja clonada saldría con los del trabajador al que sustituye.
        sys.exit(
            f"✗ Faltan datos de la hoja nueva {hoja} ({', '.join(faltan)}) en:\n"
            f"    {DATOS_TRABAJADORES}\n"
            f'  Formato: {{"{hoja}": {{"nombre": "…", "nif": "…", "naf": "…", '
            '"horas_contrato": 12, "alta": "AAAA-MM-DD"}}')
    return datos


def crear_hoja(wb, hoja, origen, datos):
    """Clona `origen` como `hoja`, detrás de ella y de las ya clonadas de ella, con el
    encabezado del trabajador nuevo.
    Las horas las limpia después el bucle general, como en cualquier otra hoja."""
    ws = wb.copy_worksheet(wb[origen])
    ws.title = hoja
    hermanas = [h for h, o in HOJAS_NUEVAS.items() if o == origen and h != hoja and h in wb.sheetnames]
    destino = max(wb.sheetnames.index(h) for h in [origen] + hermanas) + 1
    wb.move_sheet(ws, offset=destino - wb.sheetnames.index(hoja))

    # Nombre en E; NIF, NAF y horas de contrato en B, B y F de sus filas.
    puestos = {}
    for r in range(1, ws.max_row + 1):
        t = _texto(ws, r).lower()
        if t.startswith("nombre y apellidos"):
            puestos["nombre"] = (r, 5)
        elif t.startswith("nif"):
            puestos["nif"], puestos["horas"] = (r, 2), (r, 6)
        elif t.startswith("naf"):
            puestos["naf"] = (r, 2)
    # Si algún dato no está donde se espera, se quedaría el del trabajador anterior.
    raros = [k for k in ("nombre", "nif", "naf", "horas")
             if k not in puestos or not ws.cell(*puestos[k]).value]
    if raros:
        sys.exit(f"✗ La hoja {origen} no tiene el encabezado donde se espera ({', '.join(raros)}):"
                 f" no se puede clonar para {hoja}.")
    ws.cell(*puestos["nombre"]).value = datos["nombre"]
    ws.cell(*puestos["nif"]).value = datos["nif"]
    ws.cell(*puestos["naf"]).value = datos["naf"]
    ws.cell(*puestos["horas"]).value = f"Nº horas según contrato:  {datos['horas_contrato']}"

    # La firma diaria (VACACIONES…) es del trabajador anterior y el bucle general no la toca.
    fila1, fila_total, _, _ = localizar(ws)
    for r in range(fila1, fila_total):
        _set(ws, r, 10, None)
    return ws


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mes", required=True, help="mes en mayúsculas, p.ej. JULIO")
    ap.add_argument("--anio", type=int, default=2026)
    ap.add_argument("--plantilla", help="xlsx base (por defecto, el registro del mes anterior)")
    ap.add_argument("--altas", help="xlsx de altas (por defecto ALTAS_<MES>_<AÑO>.xlsx)")
    ap.add_argument("--out", help="xlsx de salida (por defecto REGISTRO_JORNADA_<MES>.xlsx)")
    ap.add_argument("--force", action="store_true",
                    help="escribe encima del xlsx de salida aunque ya exista")
    args = ap.parse_args()

    mes = args.mes.upper()
    if mes not in MESES:
        ap.error(f"mes desconocido: {mes}")
    mes_num, anio = MESES[mes], args.anio
    dias_mes = calendar.monthrange(anio, mes_num)[1]
    inicio, fin = date(anio, mes_num, 1), date(anio, mes_num, dias_mes)

    mes_prev_num, anio_prev = meses.anterior(mes_num, anio)
    mes_prev = meses.nombre(mes_prev_num)

    altas_path = args.altas or str(meses.ruta_altas(mes, anio))
    out_path = args.out or str(meses.ruta_jornada(mes, anio))
    # La plantilla es el registro del mes anterior — que en enero está en el año anterior.
    template = args.plantilla or str(meses.ruta_jornada(mes_prev, anio_prev))

    # Antes de leer nada: el registro ya generado se retoca a mano, y escribir encima lo
    # pisaría sin avisar.
    if Path(out_path).exists() and not args.force:
        sys.exit(
            f"✗ No se sobrescribe un registro de jornada que ya existe:\n    {out_path}\n"
            "  Después de generarlo se retoca a mano, y regenerarlo perdería esos cambios.\n"
            "  · Generarlo aparte para comparar:    --out <otra ruta>\n"
            "  · Rehacerlo encima de todas formas:  --force (haz antes una copia)")

    print(f"Mes:       {mes} {anio} ({dias_mes} días)")
    print(f"Altas:     {altas_path}")
    print(f"Plantilla: {template}")
    print(f"Salida:    {out_path}\n")

    dias = dias_trabajados(altas_path, mes_num)
    wb = load_workbook(template)

    resumen = []
    sin_hoja = []
    sin_hoja_ni_altas = []
    escritas = set()
    for hoja, (tecnico, patron) in MAPEO.items():
        if hoja not in wb.sheetnames and ALIAS_HOJA.get(hoja) in wb.sheetnames:
            hoja = ALIAS_HOJA[hoja]      # plantilla antigua: JAMES aún se llama ALVARO
        desde = 1                        # primer día del mes que cuenta para esta hoja
        if hoja not in wb.sheetnames and HOJAS_NUEVAS.get(hoja) in wb.sheetnames:
            datos = datos_trabajador(hoja)
            crear_hoja(wb, hoja, HOJAS_NUEVAS[hoja], datos)
            alta = date.fromisoformat(datos["alta"])
            if (alta.year, alta.month) == (anio, mes_num):
                desde = alta.day
            print(f"  ℹ {hoja}: hoja nueva, clonada de {HOJAS_NUEVAS[hoja]}; alta el {alta:%d/%m/%Y}")
        if hoja not in wb.sheetnames:
            # Solo es un problema si hay jornada que apuntar: la hoja de quien ya no
            # trabaja se quita de la plantilla y no por eso falta nada en el registro.
            (sin_hoja if tecnico and dias.get(tecnico) else sin_hoja_ni_altas).append(hoja)
            continue
        escritas.add(hoja)
        ws = wb[hoja]
        fila1, fila_total, fila_periodo, fila_recibido = localizar(ws)

        # mapa día -> fila (primera aparición del número de día en col A)
        dia_a_fila = {}
        for r in range(fila1, fila_total):
            v = ws.cell(r, 1).value
            if isinstance(v, int) and 1 <= v <= 31 and v not in dia_a_fila:
                dia_a_fila[v] = r

        # limpiar toda la rejilla (cols B..J) y borrar días que sobran del mes. La J es la
        # firma diaria (VACACIONES, FORMACION…): la del mes anterior no vale para este,
        # porque los días de la semana ya no caen en las mismas fechas.
        for r in range(fila1, fila_total):
            for c in range(2, 11):
                _set(ws, r, c, None)
            v = ws.cell(r, 1).value
            if isinstance(v, int) and v > dias_mes:
                _set(ws, r, 1, None)

        # restaurar días que falten (la plantilla viene de un mes más corto:
        # el generador anterior borró el 31 de la col A, pero la fila sigue ahí)
        faltantes = []
        d, r = max(dia_a_fila, default=0), dia_a_fila.get(max(dia_a_fila, default=0), fila1 - 1)
        while d < dias_mes and r + 1 < fila_total:
            d, r = d + 1, r + 1
            _set(ws, r, 1, d)
            dia_a_fila[d] = r
            faltantes.append(d)
        if faltantes:
            print(f"  ℹ {hoja}: restaurados días {faltantes} en el calendario")
        if max(dia_a_fila, default=0) < dias_mes:
            print(f"  ⚠ {hoja}: la rejilla no tiene sitio para el día {dias_mes}")

        # periodo (si la hoja tiene esa fila) y fecha de recibido
        if fila_periodo:
            _set(ws, fila_periodo, 4, date(anio, mes_num, desde))
            _set(ws, fila_periodo, 10, fin)
        if fila_recibido:
            _set(ws, fila_recibido, 1, fin)

        trabajados = sorted(d for d in dias.get(tecnico, set()) if desde <= d <= dias_mes) if tecnico else []
        if hoja in SEMANAL:
            apuntados = dias_semanales(anio, mes_num, set(trabajados), desde)
            fuera = [d for d in trabajados if d not in apuntados]
            if fuera:
                print(f"  ℹ {hoja}: contrato por semana; las altas de los días {fuera} van"
                      " dentro de las horas ya apuntadas esa semana")
            trabajados = apuntados
        antes_del_alta = sorted(d for d in dias.get(tecnico, set()) if d < desde) if tecnico else []
        if antes_del_alta:
            print(f"  ⚠ {hoja}: altas antes de su alta, días {antes_del_alta}: no se registran")
        for d in trabajados:
            fila = dia_a_fila.get(d)
            if fila:
                ESCRIBIR[patron](ws, fila)

        etiqueta = hoja if (tecnico is None or tecnico == hoja) else f"{hoja}→{tecnico}"
        resumen.append((etiqueta, patron, len(trabajados), fila_periodo is not None, trabajados))

    if sin_hoja:
        # Sin hoja no hay jornada registrada, y el registro es un documento laboral:
        # mejor no escribir nada que escribirlo incompleto sin que se note.
        sys.exit(
            f"\n✗ La plantilla no tiene hoja para: {', '.join(sin_hoja)}\n"
            f"  {template}\n"
            "  Duplica en esa plantilla la hoja de un compañero con el mismo patrón,\n"
            "  renómbrala y cambia el nombre del trabajador en su encabezado; luego repite.")

    # Una hoja que no está en MAPEO no se limpia ni se rellena: se queda tal cual venía
    # de la plantilla, o sea con las horas del mes anterior dentro del archivo nuevo.
    sin_mapear = [t for t in wb.sheetnames if t not in escritas]

    wb.save(out_path)

    print("\nHoja             patrón  días  periodo?  (días)")
    for etiqueta, patron, n, tiene_periodo, dd in resumen:
        print(f"  {etiqueta:16} {patron:5} {n:4}   {'sí' if tiene_periodo else 'NO':7} {dd}")
    if sin_hoja_ni_altas:
        print(f"\nSin hoja en la plantilla y sin altas (nada que registrar): {sin_hoja_ni_altas}")
    faltan = {t for t, d in dias.items() if d} - {t for t, _ in MAPEO.values() if t}
    print("\nTécnicos con altas SIN hoja en el registro:", sorted(faltan) or "ninguno")
    if sin_mapear:
        print(f"⚠ Hojas fuera del MAPEO — CONSERVAN las horas de {mes_prev}: {sin_mapear}")
    print(f"\n✅ Escrito: {out_path}")


if __name__ == "__main__":
    main()
