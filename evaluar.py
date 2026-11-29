#!/usr/bin/env python3
"""Corre el corpus contra limpiar() y saca recall/precisión por categoría, negocios tapados y fallos.

Uso: python evaluar.py [--sin-ner] [--verbose]
Criterio: recall PERSONA ≥ 95 %, 100 % en regex (TELEFONO, CORREO, IP, DNI, IBAN) y negocios tapados ≤ 10 %.
Con --sin-ner no se exige el recall de PERSONA (sin el modelo, las personas que no están en
«conocidos» se escapan por diseño): solo el 100 % en regex y los negocios tapados ≤ 10 %.
Sale con 0 si cumple el criterio y con 1 si no.
"""
import glob
import json
import os
import re
import sys

import limpiador

AQUI = os.path.dirname(os.path.abspath(__file__))
CATEGORIAS = ["PERSONA", "TELEFONO", "CORREO", "DIRECCION", "IP", "DNI", "IBAN"]
REGEX = ["TELEFONO", "CORREO", "IP", "DNI", "IBAN"]


def evaluar(ner=True, verbose=False):
    casos = [json.load(open(f, encoding="utf-8")) for f in sorted(glob.glob(os.path.join(AQUI, "corpus", "caso-*.json")))]
    esperados = dict.fromkeys(CATEGORIAS, 0)
    tapados = dict.fromkeys(CATEGORIAS, 0)
    predichos = dict.fromkeys(CATEGORIAS, 0)
    verdaderos = dict.fromkeys(CATEGORIAS, 0)
    neg_total = neg_tapados = 0
    otros_total = otros_tapados = 0
    fallos = []
    for i, caso in enumerate(casos, 1):
        salida, _ = limpiador.limpiar(caso["texto"], caso["conocidos"], ner=ner)
        for cat in CATEGORIAS:
            exp = caso["esperado"][cat]
            n_marc = len(re.findall(rf"\[{cat}\]", salida))
            # una cadena esperada está tapada si aparece menos veces que en el original (el negocio puede repetirla)
            ok = 0
            for x in exp:
                esperados[cat] += 1
                if salida.count(x) < caso['texto'].count(x):
                    tapados[cat] += 1
                    ok += 1
                else:
                    fallos.append(f"caso-{i:02d} {cat} SIN TAPAR: {x!r}")
            predichos[cat] += n_marc
            verdaderos[cat] += min(n_marc, len(exp))
            if n_marc > len(exp):
                fallos.append(f"caso-{i:02d} {cat} marcadores de más: {n_marc} vs {len(exp)} esperados")
        for x in caso["conservar"]["negocios"]:
            neg_total += 1
            if x not in salida:
                neg_tapados += 1
                fallos.append(f"caso-{i:02d} NEGOCIO TAPADO: {x!r}")
        for x in caso["conservar"]["otros"]:
            otros_total += 1
            if x not in salida:
                otros_tapados += 1
                fallos.append(f"caso-{i:02d} CONSERVAR TAPADO (municipio/fecha/importe): {x!r}")
        if verbose:
            print(f"--- caso-{i:02d}\n{salida}")
    print(f"{len(casos)} casos (ner={'sí' if ner else 'no'})\n")
    print(f"{'categoría':<10} {'esperados':>9} {'tapados':>8} {'recall':>8} {'marcadores':>10} {'precisión':>10}")
    res = {}
    for cat in CATEGORIAS:
        rec = tapados[cat] / esperados[cat] if esperados[cat] else 1.0
        pre = verdaderos[cat] / predichos[cat] if predichos[cat] else 1.0
        res[cat] = rec
        print(f"{cat:<10} {esperados[cat]:>9} {tapados[cat]:>8} {rec:>8.1%} {predichos[cat]:>10} {pre:>10.1%}")
    pn = neg_tapados / neg_total if neg_total else 0.0
    print(f"\nNegocios tapados: {neg_tapados}/{neg_total} = {pn:.1%} (máx. 10 %)")
    print(f"Municipios/fechas/importes tapados: {otros_tapados}/{otros_total}")
    print("\nFallos:" if fallos else "\nSin fallos.")
    for f in fallos:
        print("  " + f)
    cumple = all(res[c] == 1.0 for c in REGEX) and pn <= 0.10
    if ner:
        cumple = cumple and res["PERSONA"] >= 0.95
        print(f"\nCriterio: {'CUMPLE' if cumple else 'NO CUMPLE'}")
    else:
        print("\nSin NER, las personas que no están en «conocidos» se escapan por diseño:"
              " su recall no cuenta.")
        print(f"Criterio sin NER (regex al 100 % y negocios ≤ 10 %): {'CUMPLE' if cumple else 'NO CUMPLE'}")
    return cumple


if __name__ == "__main__":
    sys.exit(0 if evaluar(ner="--sin-ner" not in sys.argv, verbose="--verbose" in sys.argv) else 1)
