"""Embeddings deterministas de 384 dimensiones (sin dependencias de red ni GPU).

Se usa *feature hashing* de palabras, bigramas de palabras y trigramas de caracteres sobre texto
normalizado (minúsculas, sin tildes, sin stopwords). Es reproducible bit a bit, lo que es deseable
para la trazabilidad de la bitácora, y comparte dimensión (384) con modelos como
``all-MiniLM-L6-v2`` para poder sustituirlo sin migrar el esquema.
"""
from __future__ import annotations

import hashlib
import math
import re
import unicodedata

DIMENSION = 384

STOPWORDS = {
    "a", "al", "ante", "con", "de", "del", "el", "en", "es", "la", "las", "lo", "los", "o", "para",
    "por", "que", "se", "sin", "su", "sus", "un", "una", "uno", "y", "e", "u", "como", "mas", "segun",
    "tipo", "sobre", "entre", "cada", "minimo", "minima", "requerido", "requerida",
}

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)?")


def normalizar_texto(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return texto.lower()


def tokenizar(texto: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(normalizar_texto(texto)) if t not in STOPWORDS]


def _indice_y_signo(caracteristica: str) -> tuple[int, float]:
    digest = hashlib.blake2b(caracteristica.encode("utf-8"), digest_size=8).digest()
    valor = int.from_bytes(digest, "big")
    return valor % DIMENSION, (1.0 if (valor >> 63) & 1 else -1.0)


def generar_embedding(texto: str) -> list[float]:
    vector = [0.0] * DIMENSION
    tokens = tokenizar(texto)
    caracteristicas: list[tuple[str, float]] = []
    for tok in tokens:
        caracteristicas.append((f"w:{tok}", 1.0))
        relleno = f"#{tok}#"
        for i in range(len(relleno) - 2):
            caracteristicas.append((f"c:{relleno[i:i + 3]}", 0.35))
    for a, b in zip(tokens, tokens[1:]):
        caracteristicas.append((f"b:{a}_{b}", 0.8))
    for caracteristica, peso in caracteristicas:
        idx, signo = _indice_y_signo(caracteristica)
        vector[idx] += signo * peso
    norma = math.sqrt(sum(v * v for v in vector))
    if norma == 0:
        return vector
    return [v / norma for v in vector]


def similitud_coseno(a: list[float], b: list[float]) -> float:
    if a is None or b is None:
        return 0.0
    num = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return num / (na * nb)


def similitud_lexica(consulta: str, documento: str) -> float:
    """Proporción de términos de la consulta presentes en el documento (cobertura léxica)."""
    q = set(tokenizar(consulta))
    if not q:
        return 0.0
    d = set(tokenizar(documento))
    return len(q & d) / len(q)
