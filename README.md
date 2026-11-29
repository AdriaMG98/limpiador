# limpiador — quita los datos personales antes de que el texto llegue a una IA

**Castellano** · [English](README.en.md)

## El problema

Le pasas a un agente o a una API de IA el correo de un cliente, una nota de una llamada
o un ticket de soporte, y con él se van el nombre, el móvil, el DNI, la dirección de casa
y el IBAN de alguien que no ha dado permiso para eso. Tapar los datos a mano no escala, y
pedirle a la propia IA que los quite es justo lo que querías evitar: el texto ya ha salido.

## La solución

`limpiador` es un servicio pequeño que corre **en tu máquina** y seudonimiza texto libre
en español antes de que lo mande tu agente:

```text
Hola, soy Marta Puig de Fusteria Can Roca. Mi móvil es el 612 34 56 78.
Hola, soy [PERSONA] de Fusteria Can Roca. Mi móvil es el [TELEFONO].
```

- Tapa personas, teléfonos, correos, direcciones (calle y número), IP, DNI/NIE e IBAN
  con marcadores: `[PERSONA] [TELEFONO] [CORREO] [DIRECCION] [IP] [DNI] [IBAN]`.
- **Deja lo que la IA necesita para ayudarte:** nombres de negocio, sector,
  municipio y provincia, fechas e importes.
- Escucha solo en `127.0.0.1`. **Falla cerrado:** si algo va mal responde 500 y nunca
  devuelve el texto sin limpiar.
- Sin red una vez descargado el modelo, y sin GPU.

## Cómo funciona

Tres capas, en este orden:

1. **Expresiones regulares** para lo que tiene forma fija: correos (también
   `juan arroba gmail punto com`), teléfonos españoles e internacionales con prefijo,
   IPv4/IPv6, DNI/NIE, IBAN y direcciones con palabra de vía y número
   (`Carrer Major 14, 2º 1ª`).
2. **`conocidos`**: una lista opcional de nombres que quieres tapar siempre (por ejemplo,
   los de tu CRM), sin distinguir mayúsculas ni tildes.
3. **NER** con el modelo GLiNER
   [`urchade/gliner_multi_pii-v1`](https://huggingface.co/urchade/gliner_multi_pii-v1)
   en CPU, en trozos de 1.000 caracteres, para personas y direcciones que las reglas no
   ven. Unas heurísticas evitan tapar negocios con nombre de persona («Peluquería Paqui»,
   «Construcciones Hernández»).

Es un único fichero de Python (`limpiador.py`) con un servidor HTTP de la biblioteca
estándar; las dependencias son las del modelo (`gliner`, `torch` en CPU,
`transformers`).

### El modelo y su licencia

El modelo **no va en este repo**: se descarga aparte, desde Hugging Face, la primera vez
(unos 1,1 GB en `~/.cache/huggingface`). Se usa la revisión
`1fcf13e85f4eef5394e1fcd406cf2ca9ea82351d`, la que se ha probado (cámbiala con
`LIMPIADOR_REVISION`).

| Componente | Licencia |
|---|---|
| [`urchade/gliner_multi_pii-v1`](https://huggingface.co/urchade/gliner_multi_pii-v1) (ajustado desde `urchade/gliner_multi-v2.1` con el conjunto sintético `urchade/synthetic-pii-ner-mistral-v1`) | Apache 2.0 |
| Tokenizador de [`microsoft/mdeberta-v3-base`](https://huggingface.co/microsoft/mdeberta-v3-base), que GLiNER descarga junto al modelo | MIT |
| Biblioteca [`gliner`](https://github.com/urchade/GLiNER) | Apache 2.0 |

Al descargarlos aceptas sus licencias; la MIT de este repo cubre solo el código de aquí.

## Instalación

Necesitas Linux (o WSL), unos 3 GB de RAM libres y 2 GB de disco. El código se ha probado
con Python 3.13, que rara vez viene de serie (Ubuntu 24.04 trae 3.12 y `torch` 2.6 no tiene
ruedas para 3.14). Por eso la vía recomendada es [uv](https://docs.astral.sh/uv/), que
descarga ese Python por ti (si no lo tienes, mira su
[instalación](https://docs.astral.sh/uv/getting-started/installation/)). Las versiones de
`requirements.txt` son las probadas; `torch` se baja del índice CPU de PyTorch (sin CUDA).

```bash
mkdir -p ~/.local/share/limpiador
git clone https://github.com/AdriaMG98/limpiador.git ~/.local/share/limpiador/app
uv venv --python 3.13 ~/.local/share/limpiador/venv
uv pip install --index-strategy unsafe-best-match --python ~/.local/share/limpiador/venv/bin/python \
  -r ~/.local/share/limpiador/app/requirements.txt
# primera vez, con red: descarga el modelo (~1,1 GB)
cd ~/.local/share/limpiador/app
../venv/bin/python -c "import limpiador; limpiador._cargar_modelo(); print('modelo listo')"
```

Si ya tienes Python 3.13 y prefieres `pip`, cambia las líneas de `uv` por estas:

```bash
python3.13 -m venv ~/.local/share/limpiador/venv
~/.local/share/limpiador/venv/bin/pip install -r ~/.local/share/limpiador/app/requirements.txt
```

Si la descarga del modelo falla con «No CA certificates were loaded from the system»
(pasa en entornos sin variables de certificados), repítela con
`SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt` delante.

Para tenerlo siempre en marcha como servicio de usuario de systemd:

```bash
mkdir -p ~/.config/systemd/user
cp ~/.local/share/limpiador/app/limpiador.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now limpiador
curl -s 127.0.0.1:8790/salud      # tarda ~15 s en responder tras arrancar
```

Si quieres que arranque sin sesión abierta: `loginctl enable-linger "$USER"`. Sin
systemd, arráncalo a mano: `cd ~/.local/share/limpiador/app && ../venv/bin/python limpiador.py`.

## Uso

```bash
curl -s 127.0.0.1:8790/limpiar -H 'Content-Type: application/json' \
  -d '{"texto": "Llama a Joan Serra al 612 34 56 78", "conocidos": ["Joan Serra"]}'
# {"texto": "Llama a [PERSONA] al [TELEFONO]", "sustituciones": {"TELEFONO": 1, "PERSONA": 1}}
```

Desde Python, sin servidor:

```python
import limpiador
texto, conteo = limpiador.limpiar("Soy Marta Puig, DNI 12345678Z", conocidos=[])
```

### Con tu agente

Funciona con cualquier arnés (Claude Code, Codex, OpenCode u otro): lo que importa es
que el texto pase por `127.0.0.1:8790/limpiar` **antes** de llegar al modelo. Dos formas:

- **En tus scripts:** si un script tuyo manda correos o notas a una API de IA, que llame
  antes a `/limpiar` y mande `texto`. Si `/limpiar` no responde 200, no mandes nada.
- **En las instrucciones del agente** (`CLAUDE.md`, `AGENTS.md`…), para lo que el agente
  lee de fuentes con datos de terceros:

```markdown
Antes de pegar en la conversación correos, notas o tickets de clientes, pásalos por el
limpiador y trabaja solo con la salida:
curl -s 127.0.0.1:8790/limpiar -H 'Content-Type: application/json' -d '{"texto": "..."}'
Si no responde 200, para y avísame: no uses el texto original.
```

La segunda forma depende de que el agente obedezca; si el dato no debe salir nunca, la
primera es la segura.

## Demostración

Salida real de [`demo/demo.sh`](demo/demo.sh), que arranca el servicio en el puerto 8799,
le pasa dos textos y lo para (puedes ejecutarlo tú con
`PYTHON=~/.local/share/limpiador/venv/bin/python demo/demo.sh`). Si el puerto está ocupado o
el servicio no arranca, la demo te enseña su registro y sale con error en vez de seguir:

```text
$ curl -s http://127.0.0.1:8799/salud
{"ok": true, "modelo": "urchade/gliner_multi_pii-v1"}

$ curl -s http://127.0.0.1:8799/limpiar -d '{"texto": "Hola, soy Marta Puig de Fusteria Can Roca, de Olot. Mi móvil es el 612 34 56 78 y mi correo marta@puig.cat. El taller está en Carrer Major 14, Banyoles. DNI 12345678Z."}'
{
  "texto": "Hola, soy [PERSONA] de Fusteria Can Roca, de Olot. Mi móvil es el [TELEFONO] y mi correo [CORREO]. El taller está en [DIRECCION], Banyoles. DNI [DNI].",
  "sustituciones": {
    "TELEFONO": 1,
    "CORREO": 1,
    "DIRECCION": 1,
    "DNI": 1,
    "PERSONA": 1
  }
}

$ curl -s http://127.0.0.1:8799/limpiar -d '{"texto": "Ha llamado Joan Serra por la factura de 1.200 €; dice que le paguemos al IBAN ES91 2100 0418 4502 0005 1332.", "conocidos": ["Joan Serra"]}'
{
  "texto": "Ha llamado [PERSONA] por la factura de 1.200 €; dice que le paguemos al IBAN [IBAN].",
  "sustituciones": {
    "IBAN": 1,
    "PERSONA": 1
  }
}

$ curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8799/limpiar -d '{"texto": 1}'
400
```

El negocio («Fusteria Can Roca»), los municipios y el importe se quedan.

## Contrato HTTP

| Petición | Respuesta |
|---|---|
| `POST /limpiar` con `{"texto": str, "conocidos": [str]?}` | `200 {"texto": str, "sustituciones": {"PERSONA": n, ...}}` |
| `GET /salud` | `200 {"ok": true, "modelo": "..."}`; `503` si el modelo no está cargado |
| Texto de más de 20.000 caracteres | `413` |
| JSON inválido o campos de otro tipo | `400` |
| Cualquier error interno | `500 {"error": ...}`, nunca el texto original |

Atiende una petición a la vez (las demás esperan). El servidor no abre el puerto hasta
tener el modelo cargado. Los registros no guardan el texto de las peticiones.

## Variables de entorno

| Variable | Por defecto | Para qué |
|---|---|---|
| `LIMPIADOR_PUERTO` | `8790` | Puerto en `127.0.0.1`. |
| `LIMPIADOR_HILOS` | `3` | Hilos de CPU para el modelo. |
| `LIMPIADOR_UMBRAL` | `0.5` | Confianza mínima del NER. Más bajo tapa más (y más falsos positivos). |
| `LIMPIADOR_MODELO` | `urchade/gliner_multi_pii-v1` | Modelo GLiNER de Hugging Face. |
| `LIMPIADOR_REVISION` | `1fcf13e8…` | Revisión del modelo; vacía = la última. |
| `HF_HUB_OFFLINE` | — | Con `1`, carga el modelo de la caché sin tocar la red (el `.service` ya lo pone). |

## Rendimiento

Medido en 3 núcleos (`taskset -c 0-2`): un texto de ~450 palabras tarda ≈ 1,8 s y uno de
20.000 caracteres ≈ 16 s. Memoria residente ≈ 1,7 GB en reposo y ≈ 2,8 GB de pico.

## Pruebas

```bash
cd ~/.local/share/limpiador/app
../venv/bin/python -m pytest -q test_limpiador.py   # 55 pruebas: regex, conocidos, NER y contrato HTTP
../venv/bin/python evaluar.py                       # corpus de 70 casos sintéticos; sale con 1 si no cumple
../venv/bin/python evaluar.py --sin-ner             # solo regex y conocidos
```

`evaluar.py` exige recall de personas ≥ 95 %, 100 % en teléfono, correo, IP, DNI e IBAN, y
como mucho un 10 % de negocios tapados. Hoy da 100 % en todas las categorías y 0 negocios
tapados.

Con `--sin-ner` no hay modelo, así que las personas que no están en `conocidos` se escapan
por diseño (hoy, 64 de las 72 del corpus, y 2 de las 16 direcciones): verás esos fallos en la
lista, pero el recall de personas no cuenta. Ese modo solo exige el 100 % en las categorías de regex y como mucho un 10 % de
negocios tapados, y sale con 0 si lo cumple.

## Limitaciones

- El corpus es **sintético y pequeño**, y los primeros 51 casos se usaron para afinar el
  motor (los últimos sirven de control). Con correos y notas reales el recall será menor:
  revisa a mano una muestra antes de fiarte.
- Un nombre suelto sin contexto, o un apellido que además es negocio, puede escaparse.
- Los negocios con nombre de persona se conservan por heurística (palabra de negocio
  delante: «Bar», «Peluquería», «Can»…); un tipo de negocio no listado puede acabar tapado.
- Con `conocidos`, un nombre de pila suelto se tapa en todo el texto: nombres que son
  palabras comunes («Sol», «Pau») dan falsos positivos.
- Direcciones sin número («calle Mayor») o sin palabra de vía («Mayor 5») solo se tapan si
  las ve el NER.
- Teléfonos: los españoles de 9 dígitos y los internacionales con `+` o `00`; un teléfono
  extranjero sin prefijo no se detecta. No se tapan CIF de empresa ni matrículas.
- Solo se ha evaluado con español y catalán, aunque el modelo es multilingüe.

## Comprobar la instalación

Con el servicio en marcha:

```bash
curl -s 127.0.0.1:8790/salud
# {"ok": true, "modelo": "urchade/gliner_multi_pii-v1"}
curl -s 127.0.0.1:8790/limpiar -H 'Content-Type: application/json' \
  -d '{"texto": "Soy Marta Puig, mi móvil es el 612 34 56 78"}'
# {"texto": "Soy [PERSONA], mi móvil es el [TELEFONO]", "sustituciones": {"TELEFONO": 1, "PERSONA": 1}}
curl -s -o /dev/null -w '%{http_code}\n' 127.0.0.1:8790/limpiar -d '{"texto": 1}'
# 400
```

¿Prefieres que lo instale tu agente? En [adriamartinez.es](https://adriamartinez.es) hay una guía paso a paso para Claude Code, Codex y otros agentes (próximamente).

## Desinstalar

```bash
systemctl --user disable --now limpiador 2>/dev/null
rm -f ~/.config/systemd/user/limpiador.service
rm -rf ~/.local/share/limpiador
rm -rf ~/.cache/huggingface/hub/models--urchade--gliner_multi_pii-v1 \
       ~/.cache/huggingface/hub/models--microsoft--mdeberta-v3-base
```

## Licencia

MIT. Ver [LICENSE](LICENSE). Hecho por Adrià Martínez. El modelo GLiNER y el tokenizador
tienen sus propias licencias (ver «El modelo y su licencia»).
