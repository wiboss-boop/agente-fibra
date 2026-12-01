"""
Scraper para la plataforma Polar / Orange.
URL: https://polar-tecnicos.orange.es

Usa el mismo motor que Kairos (mismos selectores de login y estructura de URLs):
  - Login: #usuario / #password / #bt_login
  - Doble factor (nov-2026): #form-2FA; el código llega por correo y se lee con codigo_2fa.py
  - Órdenes del día: href /Dashboard/Detalle?codigoOt=XXXX en el dashboard
  - Logout: /Dashboard/Logout
"""

import logging
import re
import time
import unicodedata
from datetime import date
from pathlib import Path
from typing import List, Optional, Tuple

import yaml
from playwright.sync_api import sync_playwright, Page, TimeoutError as PWTimeout

from src.scrapers import fallos
from src.scrapers.codigo_2fa import BuzonCodigos, Codigo2FAError, CodigoNoLlego

logger = logging.getLogger(__name__)

_CONFIG_PATH = Path("config/credentials.yaml")
_BASE_URL = "https://polar-tecnicos.orange.es"
_TIMEOUT = 30_000
# Polar recuerda el método de doble factor en esta cookie (la pone su fa2.js al elegirlo).
_COOKIE_2FA_CORREO = {"name": "fa2prov", "value": "email",
                      "domain": "polar-tecnicos.orange.es", "path": "/"}


def load_technicians(config_path: Path = _CONFIG_PATH) -> List[dict]:
    with open(config_path) as f:
        cfg = yaml.safe_load(f)
    return [t for t in cfg["technicians"] if t.get("orange")]


def run(
    target_date: Optional[date] = None,
    downloads_dir: Path = Path("downloads"),
    headless: bool = True,
    errores: Optional[List[dict]] = None,
) -> Tuple[List[Path], List[dict]]:
    """
    Descarga los PDFs de Orange/Polar para todos los técnicos en la fecha indicada.
    Retorna (lista de PDFs descargados, lista de registros de incidencia sin PDF).
    Si se pasa `errores`, añade ahí un dict por técnico que falló (ver fallos.registrar).
    """
    if target_date is None:
        target_date = date.today()

    downloads_dir.mkdir(parents=True, exist_ok=True)
    technicians = load_technicians()
    logger.info("Orange: %d técnicos para %s", len(technicians), target_date.strftime("%d/%m/%Y"))

    if not technicians:
        logger.info("Orange: ningún técnico configurado, omitiendo")
        return [], []

    all_downloaded: List[Path] = []
    all_incidencias: List[dict] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless)
        for tech in technicians:
            downloaded, incidencias = _process_technician(browser, tech, target_date, downloads_dir,
                                                          errores)
            all_downloaded.extend(downloaded)
            all_incidencias.extend(incidencias)
        browser.close()

    logger.info("Orange: %d PDFs descargados, %d incidencias sin boletín",
                len(all_downloaded), len(all_incidencias))
    return all_downloaded, all_incidencias


# ---------------------------------------------------------------------------
# Procesamiento por técnico
# ---------------------------------------------------------------------------

def _process_technician(
    browser, tech: dict, target_date: date, downloads_dir: Path,
    errores: Optional[List[dict]] = None,
) -> Tuple[List[Path], List[dict]]:
    name = tech["name"]
    logger.info("Orange → %s (%s)", name, tech["orange_user"])

    context = browser.new_context(accept_downloads=True)
    context.add_cookies([_COOKIE_2FA_CORREO])
    page = context.new_page()
    downloaded: List[Path] = []
    incidencias: List[dict] = []

    try:
        _login(page, tech["orange_user"], tech["orange_pass"], nombre=name,
               correo_2fa=tech.get("orange_2fa_email"))
        order_ids = _get_order_ids(page, target_date)
        logger.info("Orange / %s: %d órdenes encontradas", name, len(order_ids))
        dashboard = page.content()

        for order_id in order_ids:
            estado = _estado_orden(order_id, dashboard)
            if _sin_cerrar(estado):
                logger.warning("Orden %s sin cerrar en el portal (estado «%s») — incidencia",
                               order_id, estado)
                incidencias.append({
                    "orden": order_id,
                    "fecha": target_date.strftime("%d/%m/%Y"),
                    "tecnico": name,
                    "codigo": None,
                    "incidencia": True,
                    "_source": f"{order_id}_sin_cerrar",
                })
                continue
            pdf_path = downloads_dir / f"{order_id}_{name}.pdf"
            if pdf_path.exists():
                logger.info("Ya existe, omitido: %s", pdf_path.name)
                continue
            path, is_incidencia = _download_order_pdf(page, order_id, pdf_path)
            if path:
                downloaded.append(path)
            elif is_incidencia:
                incidencias.append({
                    "orden": order_id,
                    "fecha": target_date.strftime("%d/%m/%Y"),
                    "tecnico": name,
                    "codigo": None,
                    "incidencia": True,
                    "_source": f"{order_id}_sin_boletin",
                })

    except PWTimeout as exc:
        logger.error("Orange / %s: timeout — %s", name, exc)
        fallos.registrar(errores, "Orange", tech, tech["orange_user"], exc)
    except Exception as exc:
        logger.error("Orange / %s: error — %s", name, exc, exc_info=True)
        fallos.registrar(errores, "Orange", tech, tech["orange_user"], exc)
    finally:
        try:
            _logout(page)
        except Exception:
            pass
        context.close()

    return downloaded, incidencias


# ---------------------------------------------------------------------------
# Login / logout
# ---------------------------------------------------------------------------

def _login(page: Page, username: str, password: str, nombre: str = "",
           correo_2fa: Optional[str] = None) -> None:
    logger.debug("Orange: login como %s", username)
    page.goto(_BASE_URL, timeout=_TIMEOUT)
    page.wait_for_load_state("networkidle", timeout=_TIMEOUT)

    # Si ya hay sesión activa, redirige directo al Dashboard
    if "/Dashboard" in page.url:
        logger.debug("Orange: sesión ya activa para %s", username)
        return

    page.locator("#usuario").click()
    page.locator("#usuario").clear()
    page.keyboard.type(username)
    page.locator("#password").click()
    page.locator("#password").clear()
    page.keyboard.type(password)

    # La marca se toma ANTES de «Entrar»: el correo con el código sale en cuanto Polar lo pide
    buzon, marca, aviso_buzon = _preparar_2fa()
    page.click("#bt_login")

    if _esperar_dashboard_o_2fa(page) == "2fa":
        _pasar_2fa(page, username, nombre, correo_2fa, buzon, marca, aviso_buzon)
        return
    if "/Dashboard" in page.url:
        logger.debug("Orange: login OK")
        return

    # Cerrar aviso de cambio de contraseña si aparece
    try:
        btn_omitir = page.locator("button:has-text('Omitir'), button:has-text('Saltar'), button:has-text('Cancelar'), button:has-text('No'), a:has-text('Omitir'), a:has-text('Saltar')")
        btn_omitir.first.click(timeout=5_000)
        logger.debug("Orange: aviso de contraseña cerrado")
    except Exception:
        pass

    # Orange es una SPA: detectar login exitoso por cambio de URL al Dashboard
    try:
        page.wait_for_url("**/Dashboard**", timeout=15_000)
        logger.debug("Orange: login OK")
    except PWTimeout:
        raise fallos.LoginFallido(f"Login fallido para {username}: "
                                  f"{_mensaje_error(page) or 'credenciales incorrectas'}")


def _mensaje_error(page: Page) -> str:
    try:
        err = page.locator(".alert-danger, [class*='error']")
        if err.count() > 0:
            return err.first.inner_text().strip()
    except Exception:
        pass
    return ""


def _preparar_2fa() -> "Tuple[Optional[BuzonCodigos], Optional[dict], Optional[str]]":
    """Buzón de códigos y su marca. Si no se puede abrir, el fallo solo cuenta si Polar pide el código."""
    try:
        buzon = BuzonCodigos()
        return buzon, buzon.marca(), None
    except Codigo2FAError as exc:
        return None, None, str(exc)


def _esperar_dashboard_o_2fa(page: Page, timeout: float = 20) -> Optional[str]:
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        if "/Dashboard" in page.url:
            return "dashboard"
        try:
            if page.locator("#form-2FA").is_visible():
                return "2fa"
        except Exception:
            pass  # la página está navegando
        page.wait_for_timeout(500)
    return None


def _pasar_2fa(page: Page, username: str, nombre: str, correo: Optional[str],
               buzon: Optional[BuzonCodigos], marca: Optional[dict], aviso_buzon: Optional[str]) -> None:
    """Polar pide el código de doble factor: se pide por correo y se lee del buzón común."""
    if buzon is None or marca is None:
        raise fallos.LoginFallido(f"Polar pide código 2FA a {username} y no se puede leer el correo: "
                                  f"{aviso_buzon}")
    correo = correo or buzon.direccion(nombre or username)
    try:
        codigo = _codigo_del_correo(page, username, correo, buzon, marca)
    except Codigo2FAError as exc:
        raise fallos.LoginFallido(f"2FA de {username}: {exc}") from None

    page.locator("#txtCodigo2FA").fill(codigo)
    page.click("#btnAceptar2FA")
    try:
        page.wait_for_url("**/Dashboard**", timeout=20_000)
    except PWTimeout:
        raise fallos.LoginFallido(f"Polar no aceptó el código 2FA de {username}: "
                                  f"{_mensaje_error(page) or 'sin mensaje'}") from None
    logger.info("Orange: %s dentro con 2FA por correo", username)


# Los correos de Polar llegan en 1-2 s; esto es margen de sobra.
_ESPERA_CORREO = 90


def _codigo_del_correo(page: Page, username: str, correo: str, buzon: BuzonCodigos,
                       marca: dict) -> str:
    """El código que Polar acaba de mandar al correo del técnico.

    No se mira `#hdnProveedor2FA` para saber por dónde sale: es un valor por defecto del servidor
    que va cambiando entre «SMS» y «Email» y no refleja la cookie `fa2prov`. El 16-nov-2026 decía
    «SMS» y los códigos llegaron igual al correo. Por eso se espera al correo primero, y solo si no
    llega se pide otra vez eligiendo el correo a mano.
    """
    logger.info("Orange: esperando el código 2FA de %s en %s", username, correo)
    try:
        return buzon.esperar_codigo(correo, marca, timeout=_ESPERA_CORREO)
    except CodigoNoLlego:
        pass

    logger.warning("Orange: no llegó el código de %s en %d s; se pide otra vez eligiendo el correo",
                   username, _ESPERA_CORREO)
    marca = buzon.marca()
    try:
        page.click("#mostrarOpcionesFA2", timeout=10_000)
        opcion = page.locator("#Email-option")
        opcion.wait_for(state="visible", timeout=15_000)
        opcion.click()
        page.locator("#form-2FA").wait_for(state="visible", timeout=15_000)
    except PWTimeout:
        raise Codigo2FAError(f"no llegó el código a {correo} en {_ESPERA_CORREO} s y Polar no deja "
                             f"pedirlo de nuevo por correo. ¿Tiene la cuenta puesto ese correo?") from None
    return buzon.esperar_codigo(correo, marca, timeout=_ESPERA_CORREO)


def _logout(page: Page) -> None:
    try:
        page.goto(f"{_BASE_URL}/Dashboard/Logout", timeout=10_000)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Listado de órdenes del día
# ---------------------------------------------------------------------------

def _get_order_ids(page: Page, target_date: date) -> List[str]:
    """
    Navega al Dashboard y usa el botón #previous-day-button para llegar
    a la fecha objetivo. Si es hoy, carga directamente.
    """
    today = date.today()
    days_back = (today - target_date).days

    # Esperar a que el dashboard cargue
    try:
        page.wait_for_selector("#header_listado", state="visible", timeout=15_000)
    except PWTimeout:
        pass

    # Navegar hacia atrás los días necesarios
    for _ in range(days_back):
        try:
            current = page.locator("#current-day-title").inner_text(timeout=5_000).strip()
            page.locator('#previous-day-button').click()
            # Esperar a que el título cambie antes de continuar
            try:
                page.wait_for_function(
                    f"document.getElementById('current-day-title')?.innerText?.trim() !== {repr(current)}",
                    timeout=10_000,
                )
            except Exception:
                page.wait_for_timeout(3_000)
        except Exception as e:
            logger.warning("Orange: no se pudo navegar al día anterior: %s", e)
            break

    # Esperar a que el título muestre la fecha objetivo
    date_str = target_date.strftime("%d/%m/%Y")
    try:
        page.wait_for_function(
            f"document.getElementById('current-day-title')?.innerText?.includes('{date_str}')",
            timeout=15_000,
        )
        logger.debug("Orange: fecha confirmada en dashboard: %s", date_str)
    except Exception:
        shown = ""
        try:
            shown = page.locator("#current-day-title").inner_text(timeout=3_000).strip()
        except Exception:
            pass
        logger.warning("Orange: fecha mostrada '%s' no coincide con objetivo '%s'", shown, date_str)

    # Esperar a que carguen las órdenes del día objetivo
    # Orange actualiza el título antes que el contenido, hay que esperar
    if days_back > 0:
        page.wait_for_timeout(3_000)
    try:
        page.wait_for_selector("a[href*='codigoOt']", state="attached", timeout=20_000)
    except PWTimeout:
        pass

    ids = _extract_order_ids_from_page(page)
    if not ids:
        logger.warning("Orange: no se encontraron órdenes para %s.", target_date.strftime("%d/%m/%Y"))
    return ids


def _extract_order_ids_from_page(page: Page) -> List[str]:
    """Extrae IDs de orden de los href /Dashboard/Detalle?codigoOt=XXXX, aplicando filtros."""
    html = page.content()
    ids = re.findall(r'/(?:Dashboard/Detalle|DetalleOrden)\?codigoOt=([^"\'&\s]+)', html)
    unique = list(dict.fromkeys(ids))

    filtered = []
    for oid in unique:
        reason = _skip_reason(oid, html)
        if reason:
            logger.info("Orden omitida: %s — %s", oid, reason)
        else:
            filtered.append(oid)

    logger.debug("Orange: IDs extraídos: %s", filtered)
    return filtered


# Estados de la etiqueta de la orden en el dashboard. Kairos los escribe en español
# («Anulada», «Fin») y Polar en inglés o en mayúsculas («Canceled», «REALIZADO»).
# Cancelada → no se hizo y se omite (por raíz, para cubrir los dos idiomas).
# Cerrada   → se descarga su parte.
# Cualquier otro («Instalado», «Ticketing», «Inicio»…) es una orden sin cerrar: va a
# incidencia, porque el formulario de reutilización existe aunque no se instale.
_ESTADOS_CANCELADOS = ("anulad", "cancel")
_ESTADOS_CERRADOS = ("realizado", "fin")


def _estado_orden(order_id: str, html: str) -> Optional[str]:
    """Texto de la etiqueta de estado de la orden en el dashboard, o None si no está."""
    # El <a> de esta orden con el id completo: si no, MYSIM_123 casa con el enlace
    # de MYSIM_123_AGILETV y se lee el estado de otra
    m = re.search(
        rf'<a[^>]*codigoOt={re.escape(order_id)}["\'&][^>]*>(.*?)</a>',
        html,
        re.DOTALL | re.IGNORECASE,
    )
    if not m:
        return None
    # El estado va en su propia etiqueta; el resto del enlace es el nombre y la
    # dirección del cliente, que no deben decidir nada
    e = re.search(r'class="estadoOt[^"]*"[^>]*>([^<]*)<', m.group(1))
    return e.group(1).strip() if e else None


def _sin_cerrar(estado: Optional[str]) -> bool:
    """True si el portal muestra la orden a medias. Sin etiqueta no se sabe: False."""
    return estado is not None and estado.lower() not in _ESTADOS_CERRADOS


def _skip_reason(order_id: str, html: str) -> Optional[str]:
    """Devuelve el motivo de exclusión o None si la orden debe procesarse."""
    if "AGILETV" in order_id.upper() or "AGILE_TV" in order_id.upper():
        return "servicio AgileTV"

    estado = _estado_orden(order_id, html)
    if estado and any(s in estado.lower() for s in _ESTADOS_CANCELADOS):
        return f"estado {estado}"
    if estado is None:
        logger.warning("Orden %s: sin etiqueta de estado en el dashboard", order_id)

    return None


# ---------------------------------------------------------------------------
# Descarga de PDF por orden
# ---------------------------------------------------------------------------

def _sin_tildes(txt: str) -> str:
    """minúsculas y sin acentos: Orange escribe los links con y sin tilde."""
    return "".join(
        c for c in unicodedata.normalize("NFD", txt.lower())
        if unicodedata.category(c) != "Mn"
    )


# Cierre OK de una avería ATC. Polar le ha ido cambiando el nombre al documento:
# «Cierre de incidencia OK» y, desde noviembre de 2026, «MM - Cierre incidencia avería
# OK #4» (sin el «de» y con «avería» en medio). Con el nombre nuevo no se reconocía y
# la avería se quedaba sin código. El «KO con actuación» no entra: no termina en OK.
_CIERRE_INCIDENCIA_OK = re.compile(r"cierre (?:de )?incidencia(?: averia)? ok\b")


# Detecta cualquier boletín/cierre exitoso: "boletín ... ok" o "cierre ... ok"
def _is_boletin_ok(txt: str) -> bool:
    t = _sin_tildes(txt)
    # En instalaciones, el link «Reutilización de la acometida» es el ÚNICO documento
    # que dice si la acometida es nueva o reutilizada: el Boletín digital de
    # Instalación no lo trae, así que es ese el que hay que descargar.
    if "reutiliz" in t and "acometida" in t:
        return True
    # Posventa OK = avería resuelta (no tiene PDF de reutilización)
    if ("boletin digital posventa" in t) or ("cierre ok" in t) or ("boletin digital averia ok" in t):
        return True
    if _CIERRE_INCIDENCIA_OK.search(t):
        return True
    return False


def _find_boletin_ok_index(page: Page, order_id: str) -> "Tuple[Optional[int], int]":
    """
    Busca entre los documentos el que hay que descargar: en instalaciones el link
    «Reutilización de la acometida»; en averías, el boletín/cierre cerrado en OK.
    Devuelve (indice, n_total).
    - Si no hay documentos: (None, 0)   → sin partes, no es incidencia gestionable
    - Si hay documentos pero ninguno sirve: (None, n>0) → registrar como incidencia
      (sin el PDF de reutilización no se puede saber si la acometida es nueva)
    - Si se encuentra: (indice, n_total)
    """
    # Buscar por data-orden (nuevo formato Orange) o por id^=instalacion_ (formato antiguo)
    containers = page.locator("[data-orden]").all()
    if not containers:
        containers = page.locator("[id^='instalacion_']").all()
        use_data_orden = False
    else:
        use_data_orden = True
    n_total = len(containers)

    if n_total == 0:
        logger.warning("Orange: orden %s sin partes disponibles", order_id)
        return None, 0

    boletin_idx = None
    for container in containers:
        btn = container.locator("button")
        if btn.count() == 0:
            continue
        txt = btn.first.inner_text().strip().lower()
        if _is_boletin_ok(txt):
            if use_data_orden:
                data_orden = container.get_attribute("data-orden") or ""
                m = re.search(r'_(\d+)$', data_orden)
            else:
                div_id = container.get_attribute("id") or ""
                m = re.search(r'instalacion_(\d+)', div_id)
            if m:
                boletin_idx = int(m.group(1))

    if boletin_idx is None:
        logger.info("Orden %s: sin boletín OK — marcando como incidencia", order_id)
        return None, n_total

    if n_total > 1:
        logger.info("Orden %s: %d intentos, descargando solo el último (verde)", order_id, n_total)

    return boletin_idx, n_total


def _download_order_pdf(page: Page, order_id: str, dest_path: Path) -> "Tuple[Optional[Path], bool]":
    """
    Descarga el 'Boletín digital de Instalación OK' de una orden Orange.
    Retorna (path, is_incidencia):
      - (Path, False)  → descarga exitosa
      - (None, True)   → documentos presentes pero sin boletín OK → registrar incidencia
      - (None, False)  → sin documentos o error técnico
    """
    logger.info("Orange: descargando PDF de %s", order_id)
    try:
        page.goto(f"{_BASE_URL}/DetalleOrden?codigoOt={order_id}", timeout=_TIMEOUT)
        page.wait_for_load_state("networkidle", timeout=_TIMEOUT)

        indice, n_total = _find_boletin_ok_index(page, order_id)
        if indice is None:
            is_incidencia = n_total > 0
            return None, is_incidencia

        # Buscar el contenedor del índice correcto — soporta formato nuevo ([data-orden])
        # y formato antiguo ([id^='instalacion_'])
        btn_clicked = False
        btn = None

        new_containers = page.locator("[data-orden]").all()
        if new_containers:
            for container in new_containers:
                data_orden = container.get_attribute("data-orden") or ""
                if data_orden.endswith(f"_{indice}"):
                    btn = container.locator("button").first
                    break
        else:
            old_containers = page.locator("[id^='instalacion_']").all()
            for container in old_containers:
                div_id = container.get_attribute("id") or ""
                if div_id == f"instalacion_{indice}":
                    btn = container.locator("button").first
                    break

        if btn is None:
            logger.warning("Orange: no se encontró botón para índice %s en orden %s", indice, order_id)
            return None, False

        try:
            # Cerrar alertify-cover si está bloqueando
            try:
                page.evaluate("""
                    var cover = document.querySelector('.alertify-cover');
                    if (cover) cover.style.display = 'none';
                    var log = document.querySelector('.alertify-logs');
                    if (log) log.style.display = 'none';
                """)
            except Exception:
                pass
            with page.expect_download(timeout=30_000) as dl_info:
                btn.click()
            download = dl_info.value
            download.save_as(dest_path)
            logger.info("Orange: guardado %s", dest_path.name)
        except Exception as exc:
            logger.error("Orange: error al descargar %s — %s", order_id, exc)
            return None, False

        return dest_path, False

    except PWTimeout:
        logger.error("Orange: timeout en orden %s", order_id)
        return None, False
    except Exception as exc:
        logger.error("Orange: error en orden %s — %s", order_id, exc)
        return None, False
