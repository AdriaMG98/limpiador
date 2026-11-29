# limpiador — strip personal data before text reaches an AI

[Castellano](README.md) · **English**

## The problem

You hand a customer email, a call note or a support ticket to an agent or an AI API, and
along with it go the name, mobile number, ID number, home address and IBAN of someone who
never agreed to that. Redacting by hand doesn't scale, and asking the AI itself to remove
them is exactly what you wanted to avoid: the text has already left.

## The solution

`limpiador` ("cleaner") is a small service that runs **on your machine** and
pseudonymises free text in Spanish before your agent sends it:

```text
Hola, soy Marta Puig de Fusteria Can Roca. Mi móvil es el 612 34 56 78.
Hola, soy [PERSONA] de Fusteria Can Roca. Mi móvil es el [TELEFONO].
```

- It masks people, phone numbers, emails, addresses (street and number), IPs, Spanish
  DNI/NIE and IBANs with placeholders:
  `[PERSONA] [TELEFONO] [CORREO] [DIRECCION] [IP] [DNI] [IBAN]`.
- **It keeps what the AI needs to help you:** business names, sector, town and province,
  dates and amounts.
- It listens on `127.0.0.1` only. **It fails closed:** if anything goes wrong it answers
  500 and never returns the uncleaned text.
- No network once the model is downloaded, and no GPU.

The code, placeholders and messages are in Spanish because the tool is tuned for Spanish
(and Catalan) text.

## How it works

Three layers, in this order:

1. **Regular expressions** for anything with a fixed shape: emails (including
   `juan arroba gmail punto com`), Spanish and prefixed international phone numbers,
   IPv4/IPv6, DNI/NIE, IBAN and addresses with a street word and number
   (`Carrer Major 14, 2º 1ª`).
2. **`conocidos`** ("known"): an optional list of names you always want masked (for
   example, the ones in your CRM), ignoring case and accents.
3. **NER** with the GLiNER model
   [`urchade/gliner_multi_pii-v1`](https://huggingface.co/urchade/gliner_multi_pii-v1)
   on CPU, in 1,000-character chunks, for people and addresses the rules miss. A few
   heuristics avoid masking businesses named after people ("Peluquería Paqui",
   "Construcciones Hernández").

It is a single Python file (`limpiador.py`) with an HTTP server from the standard
library; the dependencies are the model's (`gliner`, CPU `torch`, `transformers`).

### The model and its licence

The model is **not in this repo**: it is downloaded separately from Hugging Face the first
time (about 1.1 GB into `~/.cache/huggingface`). It uses revision
`1fcf13e85f4eef5394e1fcd406cf2ca9ea82351d`, the tested one (change it with
`LIMPIADOR_REVISION`).

| Component | Licence |
|---|---|
| [`urchade/gliner_multi_pii-v1`](https://huggingface.co/urchade/gliner_multi_pii-v1) (fine-tuned from `urchade/gliner_multi-v2.1` on the synthetic dataset `urchade/synthetic-pii-ner-mistral-v1`) | Apache 2.0 |
| Tokenizer from [`microsoft/mdeberta-v3-base`](https://huggingface.co/microsoft/mdeberta-v3-base), which GLiNER downloads with the model | MIT |
| [`gliner`](https://github.com/urchade/GLiNER) library | Apache 2.0 |

By downloading them you accept their licences; this repo's MIT licence covers only the
code here.

## Installation

You need Linux (or WSL), about 3 GB of free RAM and 2 GB of disk. The code has been tested
with Python 3.13, which rarely comes preinstalled (Ubuntu 24.04 ships 3.12 and `torch` 2.6 has
no wheels for 3.14). That's why the recommended route is [uv](https://docs.astral.sh/uv/),
which downloads that Python for you (if you don't have it, see its
[installation](https://docs.astral.sh/uv/getting-started/installation/)). The versions in
`requirements.txt` are the tested ones; `torch` comes from PyTorch's CPU index (no CUDA).

```bash
mkdir -p ~/.local/share/limpiador
git clone https://github.com/AdriaMG98/limpiador.git ~/.local/share/limpiador/app
uv venv --python 3.13 ~/.local/share/limpiador/venv
uv pip install --index-strategy unsafe-best-match --python ~/.local/share/limpiador/venv/bin/python \
  -r ~/.local/share/limpiador/app/requirements.txt
# first time, online: downloads the model (~1.1 GB)
cd ~/.local/share/limpiador/app
../venv/bin/python -c "import limpiador; limpiador._cargar_modelo(); print('modelo listo')"
```

If you already have Python 3.13 and prefer `pip`, replace the `uv` lines with these:

```bash
python3.13 -m venv ~/.local/share/limpiador/venv
~/.local/share/limpiador/venv/bin/pip install -r ~/.local/share/limpiador/app/requirements.txt
```

If the model download fails with "No CA certificates were loaded from the system"
(it happens in environments without certificate variables), run it again with
`SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt` in front.

To keep it running as a systemd user service:

```bash
mkdir -p ~/.config/systemd/user
cp ~/.local/share/limpiador/app/limpiador.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now limpiador
curl -s 127.0.0.1:8790/salud      # takes ~15 s to answer after starting
```

To start it without an open session: `loginctl enable-linger "$USER"`. Without systemd,
start it by hand: `cd ~/.local/share/limpiador/app && ../venv/bin/python limpiador.py`.

## Usage

```bash
curl -s 127.0.0.1:8790/limpiar -H 'Content-Type: application/json' \
  -d '{"texto": "Llama a Joan Serra al 612 34 56 78", "conocidos": ["Joan Serra"]}'
# {"texto": "Llama a [PERSONA] al [TELEFONO]", "sustituciones": {"TELEFONO": 1, "PERSONA": 1}}
```

From Python, without the server:

```python
import limpiador
texto, conteo = limpiador.limpiar("Soy Marta Puig, DNI 12345678Z", conocidos=[])
```

### With your agent

It works with any harness (Claude Code, Codex, OpenCode or another): what matters is that
the text goes through `127.0.0.1:8790/limpiar` **before** it reaches the model. Two ways:

- **In your scripts:** if a script of yours sends emails or notes to an AI API, have it
  call `/limpiar` first and send `texto`. If `/limpiar` doesn't answer 200, send nothing.
- **In the agent's instructions** (`CLAUDE.md`, `AGENTS.md`…), for what the agent reads
  from sources with third-party data:

```markdown
Before pasting customer emails, notes or tickets into the conversation, run them through
the cleaner and work only with its output:
curl -s 127.0.0.1:8790/limpiar -H 'Content-Type: application/json' -d '{"texto": "..."}'
If it doesn't answer 200, stop and tell me: do not use the original text.
```

The second way relies on the agent obeying; if the data must never leave, the first one
is the safe one.

## Demo

Real output of [`demo/demo.sh`](demo/demo.sh), which starts the service on port 8799,
sends it two texts and stops it (run it yourself with
`PYTHON=~/.local/share/limpiador/venv/bin/python demo/demo.sh`). If the port is taken or the
service doesn't start, the demo shows you its log and exits with an error instead of carrying on:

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

The business ("Fusteria Can Roca"), the towns and the amount stay.

## HTTP contract

| Request | Response |
|---|---|
| `POST /limpiar` with `{"texto": str, "conocidos": [str]?}` | `200 {"texto": str, "sustituciones": {"PERSONA": n, ...}}` |
| `GET /salud` | `200 {"ok": true, "modelo": "..."}`; `503` if the model is not loaded |
| Text over 20,000 characters | `413` |
| Invalid JSON or wrongly typed fields | `400` |
| Any internal error | `500 {"error": ...}`, never the original text |

It serves one request at a time (the rest wait). The server doesn't open the port until
the model is loaded. Logs never store request text.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `LIMPIADOR_PUERTO` | `8790` | Port on `127.0.0.1`. |
| `LIMPIADOR_HILOS` | `3` | CPU threads for the model. |
| `LIMPIADOR_UMBRAL` | `0.5` | Minimum NER confidence. Lower masks more (and more false positives). |
| `LIMPIADOR_MODELO` | `urchade/gliner_multi_pii-v1` | GLiNER model on Hugging Face. |
| `LIMPIADOR_REVISION` | `1fcf13e8…` | Model revision; empty = latest. |
| `HF_HUB_OFFLINE` | — | With `1`, loads the model from cache without touching the network (the `.service` sets it). |

## Performance

Measured on 3 cores (`taskset -c 0-2`): a ~450-word text takes ≈ 1.8 s and a
20,000-character one ≈ 16 s. Resident memory ≈ 1.7 GB idle and ≈ 2.8 GB peak.

## Tests

```bash
cd ~/.local/share/limpiador/app
../venv/bin/python -m pytest -q test_limpiador.py   # 55 tests: regex, known names, NER and HTTP contract
../venv/bin/python evaluar.py                       # 70 synthetic cases; exits 1 if it fails the bar
../venv/bin/python evaluar.py --sin-ner             # regex and known names only
```

`evaluar.py` requires person recall ≥ 95 %, 100 % on phone, email, IP, DNI and IBAN, and
at most 10 % of businesses masked. Today it scores 100 % in every category with 0
businesses masked.

With `--sin-ner` there is no model, so people who are not in `conocidos` slip through by
design (64 of the 72 in the corpus today, plus 2 of the 16 addresses): you will see those
misses in the list, but person recall doesn't count. That mode only requires 100 % on the regex categories and at most 10 % of
businesses masked, and exits 0 if it meets that.

## Limitations

- The corpus is **synthetic and small**, and the first 51 cases were used to tune the
  engine (the last ones are a control set). On real emails and notes recall will be lower:
  check a sample by hand before relying on it.
- A bare first name with no context, or a surname that is also a business, can slip
  through.
- Businesses named after people are kept by heuristic (a business word in front: "Bar",
  "Peluquería", "Can"…); an unlisted kind of business may end up masked.
- With `conocidos`, a bare first name is masked everywhere in the text: names that are
  common words ("Sol", "Pau") give false positives.
- Addresses without a number ("calle Mayor") or without a street word ("Mayor 5") are only
  masked if the NER catches them.
- Phones: 9-digit Spanish numbers and international ones with `+` or `00`; a foreign number
  without a prefix is not detected. Company tax IDs (CIF) and licence plates are not masked.
- Only evaluated on Spanish and Catalan, although the model is multilingual.

## Verify the install

With the service running:

```bash
curl -s 127.0.0.1:8790/salud
# {"ok": true, "modelo": "urchade/gliner_multi_pii-v1"}
curl -s 127.0.0.1:8790/limpiar -H 'Content-Type: application/json' \
  -d '{"texto": "Soy Marta Puig, mi móvil es el 612 34 56 78"}'
# {"texto": "Soy [PERSONA], mi móvil es el [TELEFONO]", "sustituciones": {"TELEFONO": 1, "PERSONA": 1}}
curl -s -o /dev/null -w '%{http_code}\n' 127.0.0.1:8790/limpiar -d '{"texto": 1}'
# 400
```

Rather have your agent install it? A step-by-step guide for Claude Code, Codex and other agents is coming soon at [adriamartinez.es](https://adriamartinez.es).

## Uninstall

```bash
systemctl --user disable --now limpiador 2>/dev/null
rm -f ~/.config/systemd/user/limpiador.service
rm -rf ~/.local/share/limpiador
rm -rf ~/.cache/huggingface/hub/models--urchade--gliner_multi_pii-v1 \
       ~/.cache/huggingface/hub/models--microsoft--mdeberta-v3-base
```

## Licence

MIT. See [LICENSE](LICENSE). Made by Adrià Martínez. The GLiNER model and the tokenizer
have their own licences (see "The model and its licence").
