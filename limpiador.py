#!/usr/bin/env python3
"""Limpiador: seudonimiza texto libre en español antes de que llegue a una IA externa.

Motor: 1) regex (correo, IBAN, IP, DNI/NIE, teléfono), 2) `conocidos` (nombres que ya sabes que hay que tapar,
p. ej. los de tu CRM),
3) NER GLiNER multilingüe de PII (personas y direcciones). Servidor stdlib en 127.0.0.1:8790.
Falla cerrado: ante cualquier error responde 500 y nunca devuelve el texto sin limpiar.
"""
import ipaddress
import json
import os
import re
import sys
import threading
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELO = os.environ.get("LIMPIADOR_MODELO", "urchade/gliner_multi_pii-v1")
# revisión fijada del modelo en Hugging Face (la probada); vacía = la última de la rama main
REVISION = os.environ.get("LIMPIADOR_REVISION", "1fcf13e85f4eef5394e1fcd406cf2ca9ea82351d") or None
HOST = "127.0.0.1"
PUERTO = int(os.environ.get("LIMPIADOR_PUERTO", "8790"))
MAX_CARACTERES = 20_000
MAX_BODY = 400_000  # bytes; JSON con 20.000 caracteres ocupa mucho menos
UMBRAL_NER = float(os.environ.get("LIMPIADOR_UMBRAL", "0.5"))
VENTANA = 1000  # caracteres por trozo para el NER (el modelo trunca a ~384 palabras)

_modelo = None
_lock_modelo = threading.Lock()  # un solo predict a la vez (CPU y memoria acotadas)


# ---------------------------------------------------------------- regex
_SEP = r"[\s.\-]?"
# «juan [at] gmail.com», «juan (arroba) gmail punto com», «lluis arroba gmail punto com»
_AT_OFUSCADO = (r"(?<![\w.+\-])[\w.+\-]+(?:\s*[\[({]\s*(?:at|arroba)\s*[\])}]\s*|\s+arroba\s+)[\w\-]+"
                r"(?:(?:\s*[\[({]\s*(?:dot|punto)\s*[\])}]\s*|\s+punto\s+|\.)[A-Za-z0-9\-]+)+(?![\w])")
_PATRONES = [
    ("CORREO", re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")),
    ("CORREO", re.compile(_AT_OFUSCADO, re.IGNORECASE)),
    ("IBAN", re.compile(r"(?<![\w])[A-Za-z]{2}\d{2}(?:[\s.\-]?[A-Za-z0-9]{4}){2,7}(?:[\s.\-]?[A-Za-z0-9]{1,4})?(?![\w])")),
    ("IP", re.compile(r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![\w]|\.\d)")),
    ("DNI", re.compile(r"(?<![\w])(?<![A-Za-z]-)(?:\d{1,2}[.\s]?\d{3}[.\s]?\d{3}(?:\-?[A-Za-z]|\s[A-Z])|[XYZxyz][\s\-]?\d{7}[\s\-]?[A-Za-z])(?![\w])")),
    # español: 9 dígitos que empiezan por 6-9, con prefijo +34/0034 opcional y separadores
    # (admite «(612) 345 678», «6 12 34 56 78», «612.345.678», «+34 (612) 34 56 78»)
    ("TELEFONO", re.compile(r"(?<![\w.,])(?:(?:\+|00)[\s.]?\(?34\)?[\s.\-]?)?\(?[6-9](?:\)?[\s.\-]?\d){8}(?![\w]|[.,]\d)")),
    # internacional: +cc o 00cc y 8-15 dígitos en total
    ("TELEFONO", re.compile(r"(?<![\w.,])(?:\+|00)[\s.]?\d{1,3}(?:[\s.\-]?\(?\d{1,4}\)?){2,6}(?![\w]|[.,]\d)")),
]
_CAND_IPV6 = re.compile(r"(?<![\w:])[0-9A-Fa-f:]{2,39}(?![\w:])")
_CALLE_FUERTE = r"(?:calle|c/|carrer|avenida|avda\.?|avinguda|plaza|plaça|paseo|passeig|camino|carretera|ctra\.?|ronda|rambla)"
_CALLE_DEBIL = r"(?:av\.?|pl\.?|pº|travesía|travessia|polígono|poligono|urbanización|pasaje|passatge|glorieta)"
_CALLE = r"(?:" + _CALLE_FUERTE + "|" + _CALLE_DEBIL + ")"
_PISO = (r"(?:[\s,]+(?:\d{1,2}\s?[ºª°](?:\s?\d{1,2}\s?[ºª°])?(?:\s?(?:izquierda|derecha|izq\.?|dcha\.?|centro|[A-Za-z](?![A-Za-z])))?|piso\s+\d+\s*[ºª°]?\s*[A-Za-z]?(?![A-Za-z])|"
         r"bajos|bajo|escalera\s+\w+|puerta\s+\w+|local\s+\d+))*")
_CONECT = r"(?:(?:d[eo]ls?|de\s+la|de\s+les|del|de|la|el|els|les|los|las|d')\s*)*"
_NOMBRE = r"[^\W\d_][\w'’\-]*(?:\s+(?:(?:d[eo]ls?|de\s+la|de\s+les|del|de|la|el|d')\s*)?[^\W\d_][\w'’\-]*){0,3}"
_NUMERO = r"\s*,?\s*(?:n[ºo°.]?\s*)?\d{1,4}\s?[A-Za-z]?(?![\w]|[.,]\d)"
# vías claras (calle, avenida…): nombre en minúsculas permitido; ambiguas (ronda, camino…): nombre con mayúscula
_DIRECCION = re.compile(
    r"(?<![\w])(?:(?i:calle|c/|carrer|avenida|avda\.?|avinguda)\s+(?i:" + _CONECT + _NOMBRE + r")"
    r"|(?i:plaza|plaça|paseo|passeig|camino|carretera|ctra\.?|ronda|rambla|av\.?|pl\.?|pº|travesía|travessia|polígono|poligono|urbanización|pasaje|passatge|glorieta)\s+(?i:" + _CONECT + r")(?-i:[A-ZÁÉÍÓÚÑÀÈÒÇ])[\w'’\-]*"
    r"(?:\s+(?i:(?:d[eo]ls?|de\s+la|de\s+les|del|de|la|el|d')\s*)?[^\W\d_][\w'’\-]*){0,3})"
    + r"(?i:" + _NUMERO + _PISO + r")")
_PALABRAS_CALLE = re.compile(r"^\s*(?:" + _CALLE_FUERTE + r")\s+\S", re.IGNORECASE)


def _ipv6_validas(texto):
    for m in _CAND_IPV6.finditer(texto):
        s = m.group(0)
        if s.count(":") < 2:
            continue
        try:
            ipaddress.IPv6Address(s)
        except ValueError:
            continue
        yield m.start(), m.end()


def _tel_valido(s):
    digitos = re.sub(r"\D", "", s)
    if s.lstrip().startswith(("+", "00")):
        return 8 <= len(digitos.lstrip("0")) <= 15 if s.startswith("+") else 10 <= len(digitos) <= 17
    return len(digitos) == 9


def _aplicar(texto, spans, conteo):
    """Sustituye spans [(ini, fin, etiqueta)] sin solapes (gana el que empieza antes / más largo)."""
    spans = sorted(spans, key=lambda s: (s[0], -(s[1] - s[0])))
    salida, pos = [], 0
    for ini, fin, et in spans:
        if ini < pos:
            continue
        salida.append(texto[pos:ini])
        salida.append(f"[{et}]")
        conteo[et] = conteo.get(et, 0) + 1
        pos = fin
    salida.append(texto[pos:])
    return "".join(salida)


def _regex(texto, conteo):
    spans = []
    for et, pat in _PATRONES:
        for m in pat.finditer(texto):
            if et == "TELEFONO" and not _tel_valido(m.group(0)):
                continue
            if et == "IBAN" and not re.search(r"\d", m.group(0)[4:8]):
                continue
            spans.append((m.start(), m.end(), et))
    for ini, fin in _ipv6_validas(texto):
        spans.append((ini, fin, "IP"))
    for m in _DIRECCION.finditer(texto):
        spans.append((m.start(), m.end(), "DIRECCION"))
    return _aplicar(texto, spans, conteo)


# ---------------------------------------------------------------- conocidos
def _plano(s):
    """Minúsculas y sin tildes, conservando la longitud (offset a offset)."""
    return "".join(unicodedata.normalize("NFD", c)[0].lower() for c in s)


_CONECTORES = {"de", "del", "la", "las", "los", "el", "i", "y", "e", "d", "da", "van", "von", "den"}


def _conocidos(texto, nombres, conteo):
    plano = _plano(texto)
    spans = []
    for nombre in nombres:
        n = _plano(" ".join(str(nombre).split()))
        if len(n) < 3:
            continue
        variantes = [n] + [t for t in re.split(r"[\s,]+", n) if len(t) >= 3 and t not in _CONECTORES]
        for v in variantes:
            patron = r"(?<![^\W\d_])" + r"\s+".join(re.escape(p) for p in v.split()) + r"(?![^\W\d_])"
            for m in re.finditer(patron, plano):
                if v != n:  # un apellido o nombre suelto no tapa el nombre de un negocio («Moda Bernat»)
                    previa = _PALABRA_ANTES.search(plano[:m.start()])
                    if previa and previa.group(1) in _NEGOCIO_PLANO:
                        continue
                spans.append((m.start(), m.end(), "PERSONA"))
    return _aplicar(texto, spans, conteo)


# ---------------------------------------------------------------- NER
_NEGOCIO = {
    "bar", "restaurante", "cafeteria", "cafetería", "peluqueria", "peluquería", "perruqueria", "perruquería", "taller",
    "ferreteria", "ferretería", "panaderia", "panadería", "pasteleria", "pastelería", "carniceria", "carnicería",
    "fruteria", "frutería", "clinica", "clínica", "gestoria", "gestoría", "asesoria", "asesoría", "estudio",
    "academia", "autoescuela", "floristeria", "floristería", "tienda", "hotel", "hostal", "bodega", "fusteria",
    "fusteria", "fusteria", "carpinteria", "carpintería", "forn", "cal", "can", "ca", "casa", "hermanos", "hnos",
    "pizzeria", "pizzería", "taberna", "mesón", "meson", "pescaderia", "pescadería", "lavanderia", "lavandería",
    "optica", "óptica", "farmacia", "inmobiliaria", "electricidad", "fontaneria", "fontanería", "reformas",
    "construcciones", "talleres", "grupo", "centro", "gimnasio", "estetica", "estética", "barberia", "barbería",
    "zapateria", "zapatería", "libreria", "librería", "joyeria", "joyería", "dentista", "veterinaria", "cerrajeria",
    "cerrajería", "herreria", "herrería", "pinturas", "muebles", "jardineria", "jardinería", "cal'", "ca'n",
}
_NEGOCIO.update({"papelería", "papeleria", "modas", "droguería", "mercería", "heladería", "churrería", "perfumería", "tintorería", "estanco", "supermercado", "colmado", "cervecería", "marisquería", "ultramarinos", "moda", "kebab", "hermanos", "hnos"})
_NEGOCIO_PLANO = {_plano(x) for x in _NEGOCIO}
_TRAS_NEGOCIO = re.compile(r"^\s*(?:e\s+hijos|y\s+hijos|i\s+fills|s\.?l\.?u?\b|s\.?a\.?\b|s\.?c\.?\b|c\.?b\.?\b)", re.IGNORECASE)
_PALABRA_ANTES = re.compile(r"([\w'’]+)\W*$")
_RE_RECORTE_DIR = re.compile(r"^(.*?\d{1,4}\s?[A-Za-z]?(?![\w])(?:" + _PISO + r"))", re.IGNORECASE)


def _cargar_modelo():
    global _modelo
    with _lock_modelo:
        if _modelo is None:
            import torch
            from gliner import GLiNER
            torch.set_num_threads(int(os.environ.get("LIMPIADOR_HILOS", "3")))
            _modelo = GLiNER.from_pretrained(MODELO, revision=REVISION)
    return _modelo


def _trozos(texto):
    """Trozos de ≤ VENTANA caracteres cortando en saltos de línea / frases / espacios. Devuelve [(offset, trozo)]."""
    res, ini, n = [], 0, len(texto)
    while ini < n:
        fin = min(ini + VENTANA, n)
        if fin < n:
            corte = max(texto.rfind("\n", ini, fin), texto.rfind(". ", ini, fin), texto.rfind("! ", ini, fin), texto.rfind("? ", ini, fin))
            if corte <= ini + VENTANA // 3:
                corte = texto.rfind(" ", ini, fin)
            if corte > ini:
                fin = corte + 1
        res.append((ini, texto[ini:fin]))
        ini = fin
    return res


def _ner_spans(texto):
    if not texto.strip():
        return []
    modelo = _cargar_modelo()
    trozos = _trozos(texto)
    with _lock_modelo:
        previstos = modelo.inference([t for _, t in trozos], ["person", "address"],
                                     threshold=UMBRAL_NER, flat_ner=True, batch_size=4)
    spans = []
    for (off, trozo), ents in zip(trozos, previstos):
        for e in ents:
            ini, fin = off + e["start"], off + e["end"]
            et = "PERSONA" if e["label"] == "person" else "DIRECCION"
            spans.append((ini, fin, et))
    return spans


_COMUNES = {
    "marido", "mujer", "esposa", "esposo", "hijo", "hija", "hijos", "hermano", "hermana", "padre", "madre", "socio",
    "socia", "cliente", "clienta", "clientes", "jefe", "jefa", "dueño", "dueña", "alguien", "nadie", "vecino", "vecina",
    "amigo", "amiga", "yo", "tú", "usted", "ustedes", "él", "ella", "novio", "novia", "pareja", "abuelo", "abuela",
    "empleado", "empleada", "gerente", "director", "directora", "propietario", "propietaria", "titular", "persona",
}
_ARTICULOS = {"el", "la", "los", "las", "un", "una", "mi", "mis", "tu", "su", "sus", "nuestro", "nuestra", "del", "al", "de"}
_TITULO = re.compile(
    r"(?<![\w])(?i:sr\.?|sra\.?|srta\.?|señor|señora|don|doña|dña\.?|dr\.?|dra\.?|matrimonio|familia)[ \t]+"
    r"((?:[A-ZÁÉÍÓÚÑÀÈÒÇ][\w'’\-]*)(?:[ \t]+(?:(?:de|del|de[ \t]+la|i)[ \t]+)?[A-ZÁÉÍÓÚÑÀÈÒÇ][\w'’\-]*){0,3})")


def _es_comun(s):
    palabras = [w.lower() for w in re.findall(r"[\w'’]+", s)]
    resto = [w for w in palabras if w not in _ARTICULOS]
    return bool(resto) and all(w in _COMUNES for w in resto)


def _por_titulo(texto):
    """«Sr. Villalba», «matrimonio Alonso»: el NER suele dejar pasar el apellido suelto."""
    spans = []
    for m in _TITULO.finditer(texto):
        # el título va con mayúscula o al inicio de frase; el nombre, capitalizado de verdad
        if not m.group(1)[0].isupper() or "[" in m.group(1):
            continue
        spans.append((m.start(1), m.end(1), "PERSONA"))
    return spans


def _propagar(texto, spans):
    """Si «Pau Ventura» es persona, un «Pau» suelto más abajo (firma) también. Solo el nombre de pila
    (los apellidos suelen ser también el nombre del negocio) y nunca si va pegado a una palabra de negocio."""
    nuevos, plano = [], _plano(texto)
    tokens = set()
    for ini, fin, et in spans:
        if et == "PERSONA":
            primero = re.match(r"[^\W\d_][\w'’\-]*", texto[ini:fin])
            if primero and len(primero.group(0)) >= 3 and _plano(primero.group(0)) not in _CONECTORES:
                tokens.add(_plano(primero.group(0)))
    for t in tokens:
        for m in re.finditer(r"(?<![^\W\d_])" + re.escape(t) + r"(?![^\W\d_])", plano):
            previa = _PALABRA_ANTES.search(plano[:m.start()])
            if previa and previa.group(1) in _NEGOCIO_PLANO:
                continue
            if _TRAS_NEGOCIO.match(texto[m.end():]):
                continue
            nuevos.append((m.start(), m.end(), "PERSONA"))
    return nuevos


def _por_lineas(texto, spans):
    """Un span de persona no cruza saltos de línea («Paqui\\nPeluquería Paqui» son dos cosas)."""
    for ini, fin, et in spans:
        if et != "PERSONA" or "\n" not in texto[ini:fin]:
            yield ini, fin, et
            continue
        pos = ini
        for trozo in texto[ini:fin].split("\n"):
            yield pos, pos + len(trozo), et
            pos += len(trozo) + 1


def _filtrar_ner(texto, spans):
    out = []
    for ini, fin, et in _por_lineas(texto, spans):
        # recorta puntuación y espacios de los bordes
        while ini < fin and not texto[ini].isalnum() and texto[ini] not in "[":
            ini += 1
        while fin > ini and not texto[fin - 1].isalnum() and texto[fin - 1] != "]":
            fin -= 1
        s = texto[ini:fin]
        if not s or "[" in s or "]" in s:
            continue  # ya es un marcador o lo contiene
        if et == "PERSONA":
            # «el cliente Juan Pérez» → «Juan Pérez»; «El cliente de Alicante» → nada
            quitar = _COMUNES | (_ARTICULOS - {"de", "del"})
            while True:
                m = re.match(r"([\w'’]+)\W+(?=\S)", s)
                if not m or m.group(1).lower() not in quitar:
                    break
                ini += m.end()
                s = s[m.end():]
            if s.split(" ", 1)[0].lower() in {"de", "del"} or s.lower() in quitar:
                continue
            primera = re.match(r"[\w'’]+", s)
            if primera and primera.group(0).lower() in _NEGOCIO:
                continue
            previa = _PALABRA_ANTES.search(texto[:ini])
            if previa and previa.group(1).lower() in _NEGOCIO and not texto[:ini].rstrip().endswith((".", "\n")):
                continue
            if _TRAS_NEGOCIO.match(texto[fin:]):
                continue
            if len(s) < 3 or not re.search(r"[^\W\d_]", s) or _es_comun(s):
                continue
        else:
            # dirección: solo calle y número; el municipio se queda
            if _PALABRAS_CALLE.match(s) or re.search(r"\d", s):
                m = _RE_RECORTE_DIR.match(s)
                if m:
                    fin = ini + len(m.group(1))
                elif "," in s:
                    fin = ini + s.index(",")
            else:
                continue  # sin calle ni número: municipio / provincia
        out.append((ini, fin, et))
    return out


def limpiar(texto, conocidos=None, ner=True):
    """Devuelve (texto_limpio, sustituciones). Lanza excepción si algo falla (nunca devuelve sin limpiar)."""
    if not isinstance(texto, str):
        raise TypeError("texto debe ser str")
    conteo = {}
    t = _regex(texto, conteo)
    t = _conocidos(t, [c for c in (conocidos or []) if isinstance(c, str)], conteo)
    if ner:
        spans = _filtrar_ner(t, _ner_spans(t))
        t = _aplicar(t, spans + _por_titulo(t) + _propagar(t, spans), conteo)
    # «JOSE MANUEL» suelto en dos tokens deja dos marcadores seguidos: se funden en uno
    t, n = re.subn(r"\[PERSONA\](?:[ \t]+\[PERSONA\])+", "[PERSONA]", t)
    if n:
        conteo["PERSONA"] = t.count("[PERSONA]") - texto.count("[PERSONA]")
    return t, conteo


# ---------------------------------------------------------------- servidor
class Manejador(BaseHTTPRequestHandler):
    server_version = "limpiador/1"

    def _json(self, codigo, obj):
        cuerpo = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        if self.path == "/salud":
            if _modelo is not None:
                self._json(200, {"ok": True, "modelo": MODELO})
            else:
                self._json(503, {"ok": False, "error": "modelo no cargado"})
        else:
            self._json(404, {"error": "no existe"})

    def do_POST(self):
        if self.path != "/limpiar":
            return self._json(404, {"error": "no existe"})
        try:
            largo = int(self.headers.get("Content-Length", "0"))
            if largo > MAX_BODY:
                return self._json(413, {"error": "cuerpo demasiado grande"})
            datos = json.loads(self.rfile.read(largo).decode("utf-8"))
            texto = datos["texto"]
            conocidos = datos.get("conocidos") or []
            if not isinstance(texto, str) or not isinstance(conocidos, list):
                raise ValueError
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            return self._json(400, {"error": "JSON inválido: se espera {\"texto\": str, \"conocidos\": [str]}"})
        if len(texto) > MAX_CARACTERES:
            return self._json(413, {"error": f"texto de más de {MAX_CARACTERES} caracteres"})
        try:
            limpio, conteo = limpiar(texto, conocidos)
        except Exception as e:  # fallo cerrado: nunca se devuelve el texto original
            print(f"error limpiando: {type(e).__name__}", file=sys.stderr, flush=True)
            return self._json(500, {"error": "error interno"})
        self._json(200, {"texto": limpio, "sustituciones": conteo})

    def log_message(self, fmt, *args):  # sin texto de clientes en los logs
        print(f"{self.command} {self.path} -> {args[1] if len(args) > 1 else ''}", file=sys.stderr, flush=True)


def crear_servidor(puerto=PUERTO):
    _cargar_modelo()
    srv = ThreadingHTTPServer((HOST, puerto), Manejador)
    srv.daemon_threads = True
    return srv


if __name__ == "__main__":
    servidor = crear_servidor()
    print(f"limpiador escuchando en {HOST}:{PUERTO} con {MODELO}", file=sys.stderr, flush=True)
    servidor.serve_forever()
