"""Tests del limpiador: regex, conocidos, trozos largos y contrato HTTP.

Correr con el venv:  python -m pytest -q -s test_limpiador.py
Medir en 3 núcleos:  taskset -c 0-2 python -m pytest -q -s test_limpiador.py -k rendimiento
"""
import json
import resource
import threading
import time
import urllib.error
import urllib.request

import pytest

import limpiador


def sin_ner(texto, conocidos=None):
    return limpiador.limpiar(texto, conocidos, ner=False)


# ---------------------------------------------------------------- regex
@pytest.mark.parametrize("entrada,marcador", [
    ("mi móvil 612 34 56 78 gracias", "TELEFONO"),
    ("llama al 612345678", "TELEFONO"),
    ("+34 612.34.56.78", "TELEFONO"),
    ("0034-93-455-67-89", "TELEFONO"),
    ("tel +44 20 7946 0958", "TELEFONO"),
    ("fijo 977 12 34 56", "TELEFONO"),
    ("escribe a ana.lopez+web@correo.es ya", "CORREO"),
    ("IP 192.168.1.45 caída", "IP"),
    ("IPv6 2001:db8::ff00:42:8329 en logs", "IP"),
    ("DNI 12345678Z", "DNI"),
    ("DNI 12345678-z", "DNI"),
    ("NIE X1234567L", "DNI"),
    ("IBAN ES91 2100 0418 4502 0005 1332", "IBAN"),
    ("IBAN ES9121000418450200051332", "IBAN"),
    ("DNI 12.345.678-Z", "DNI"),
    ("DNI 12 345 678 Z", "DNI"),
    ("NIE X-1234567-L", "DNI"),
    ("NIF: 12345678Z", "DNI"),
    ("IBAN ES91.2100.0418.4502.0005.1332", "IBAN"),
    ("llama al (612) 345 678", "TELEFONO"),
    ("llama al 6 12 34 56 78", "TELEFONO"),
    ("llama al 6 1 2 3 4 5 6 7 8", "TELEFONO"),
    ("llama al 612.345.678", "TELEFONO"),
    ("llama al +34 (612) 34 56 78", "TELEFONO"),
    ("escribe a juan [at] gmail.com", "CORREO"),
    ("escribe a juan (arroba) gmail punto com", "CORREO"),
    ("escribe a lluis arroba gmail punto com", "CORREO"),
])
def test_regex_tapa(entrada, marcador):
    salida, conteo = sin_ner(entrada)
    assert f"[{marcador}]" in salida
    assert conteo.get(marcador) == 1
    assert sum(conteo.values()) == 1, (salida, conteo)


@pytest.mark.parametrize("entrada", [
    "Reunión 2026-11-08 10:30",
    "Factura 202411080001",
    "Pedido 1234567890",
    "Total 9.876,54 euros y 1.234.567,89",
    "CIF B12345678",
    "NIF: B-12345678",
    "Factura 2024/118 por 1.234,56 € del 14/02/2025",
    "El presupuesto ronda los 1.800 euros",
    "Son 12.500 unidades, pedido 98765432",
    "Reunión a las 10:30:15 en Girona",
    "versión 1.2.3 del 3 de marzo",
])
def test_regex_no_tapa_numeros_normales(entrada):
    salida, conteo = sin_ner(entrada)
    assert salida == entrada and conteo == {}


def test_direccion_solo_calle_y_numero():
    salida, conteo = sin_ner("Estoy en Calle Gran Vía 28, 5º izquierda, Madrid.")
    assert salida == "Estoy en [DIRECCION], Madrid."
    assert conteo == {"DIRECCION": 1}


# ---------------------------------------------------------------- conocidos
def test_conocidos_sin_mayusculas_ni_tildes():
    salida, conteo = sin_ner("hablé con JOSE MANUEL y con núria camps", ["José Manuel Arroyo", "Núria Camps"])
    assert "JOSE" not in salida and "núria" not in salida and "camps" not in salida
    assert conteo.get("PERSONA", 0) >= 2


def test_conocidos_no_toca_el_negocio_por_apellido_suelto():
    salida, _ = sin_ner("Llamó el Sr. Hernández de Construcciones Hernández", ["Hernández Barroso"])
    assert "Construcciones Hernández" in salida and salida.count("Hernández") == 1


def test_conocidos_vacios_o_raros():
    assert sin_ner("hola", [])[0] == "hola"
    assert sin_ner("hola", ["", "  ", "a"])[0] == "hola"


# ---------------------------------------------------------------- NER (modelo real)
@pytest.fixture(scope="module")
def modelo():
    limpiador._cargar_modelo()


def test_ner_persona_y_negocio(modelo):
    salida, conteo = limpiador.limpiar("Hola, soy Marta Puig de Fusteria Can Roca, de Olot.")
    assert "Marta" not in salida and "Puig" not in salida
    assert "Fusteria Can Roca" in salida and "Olot" in salida
    assert conteo == {"PERSONA": 1}


def test_texto_largo_se_trocea(modelo):
    relleno = "Necesitamos una web para el restaurante, con carta y reservas online. " * 220  # ~15.000 caracteres
    texto = "Soy Marta Puig. " + relleno + " Firmado: Xavier Casals Vilà."
    assert len(texto) < limpiador.MAX_CARACTERES
    salida, _ = limpiador.limpiar(texto)
    assert "Marta" not in salida and "Casals" not in salida


# ---------------------------------------------------------------- HTTP
@pytest.fixture(scope="module")
def url(modelo):
    srv = limpiador.crear_servidor(0)  # puerto libre
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def llamar(url, ruta, cuerpo=None):
    datos = None if cuerpo is None else (cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo).encode())
    req = urllib.request.Request(url + ruta, data=datos, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_salud(url):
    assert llamar(url, "/salud") == (200, {"ok": True, "modelo": limpiador.MODELO})


def test_limpiar_200(url):
    codigo, r = llamar(url, "/limpiar", {"texto": "Soy Marta Puig, mi móvil 612 34 56 78 y mi correo marta@puig.cat", "conocidos": []})
    assert codigo == 200
    assert r["texto"] == "Soy [PERSONA], mi móvil [TELEFONO] y mi correo [CORREO]"
    assert r["sustituciones"] == {"CORREO": 1, "TELEFONO": 1, "PERSONA": 1}


def test_limpiar_conocidos_opcional_y_activo(url):
    assert llamar(url, "/limpiar", {"texto": "hola"})[0] == 200
    codigo, r = llamar(url, "/limpiar", {"texto": "ha llamado zzqx", "conocidos": ["Zzqx Wwvk"]})
    assert codigo == 200 and "zzqx" not in r["texto"]


def test_limpiar_413(url):
    codigo, _ = llamar(url, "/limpiar", {"texto": "a" * 20001})
    assert codigo == 413
    assert llamar(url, "/limpiar", {"texto": "a" * 20000})[0] == 200


def test_limpiar_400_json_raro(url):
    assert llamar(url, "/limpiar", b"no es json")[0] == 400
    assert llamar(url, "/limpiar", {"otro": 1})[0] == 400
    assert llamar(url, "/limpiar", {"texto": 5})[0] == 400


def test_404(url):
    assert llamar(url, "/nada")[0] == 404


def test_500_sin_texto_original(url, monkeypatch):
    secreto = "Soy Marta Puig 612 34 56 78"

    def roto(*a, **k):
        raise RuntimeError("boom " + secreto)
    monkeypatch.setattr(limpiador, "limpiar", roto)
    codigo, r = llamar(url, "/limpiar", {"texto": secreto})
    assert codigo == 500
    assert "texto" not in r and "Marta" not in json.dumps(r) and "612" not in json.dumps(r)


def test_escucha_solo_en_loopback():
    assert limpiador.HOST == "127.0.0.1"


# ---------------------------------------------------------------- rendimiento (informativo)
def test_rendimiento_500_palabras(modelo):
    base = ("Hola, soy Marta Puig de Fusteria Can Roca, mi móvil 612 34 56 78. Necesito una web nueva para el taller "
            "de Olot con galería de trabajos y formulario de contacto. Vivo en Carrer Major 14, Banyoles. ")
    texto = (base * 12).strip()
    n_palabras = len(texto.split())
    limpiador.limpiar(texto)  # calentamiento
    tiempos = []
    for _ in range(3):
        t0 = time.perf_counter()
        limpiador.limpiar(texto)
        tiempos.append(time.perf_counter() - t0)
    rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(f"\n[rendimiento] {n_palabras} palabras: {min(tiempos):.2f}-{max(tiempos):.2f} s, RSS máx {rss_mb:.0f} MB")
    assert max(tiempos) < 60


# ---------------------------------------------------------------- título y firma (con NER)
def test_titulo_solo_captura_mayusculas():
    salida, _ = limpiador.limpiar("El señor Gutierrez quiere web", [])
    assert salida == "El señor [PERSONA] quiere web"


def test_firma_no_arrastra_linea_de_negocio():
    salida, _ = limpiador.limpiar("Saludos,\nPaqui\nPeluquería Paqui", [])
    assert "Peluquería Paqui" in salida
