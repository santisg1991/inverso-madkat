import re

_FORBIDDEN_KEYWORDS = (
    "INSERT",
    "UPDATE",
    "DELETE",
    "MERGE",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
    "GRANT",
    "REVOKE",
    "DENY",
    "EXEC",
    "EXECUTE",
    "INTO",
    "SET",
    "USE",
    "DECLARE",
    "OPENROWSET",
    "OPENQUERY",
    "OPENDATASOURCE",
    "BULK",
    "BACKUP",
    "RESTORE",
    "SHUTDOWN",
    "RECONFIGURE",
    "KILL",
    "DBCC",
    "WAITFOR",
    "COMMIT",
    "ROLLBACK",
    "SAVE",
    "BEGIN",
)
_FORBIDDEN_RE = re.compile(
    r"\b(" + "|".join(_FORBIDDEN_KEYWORDS) + r")\b|\b(?:xp|sp)_\w+", re.IGNORECASE
)

# Comentarios, literales de texto y identificadores entre [] o "" se eliminan
# antes de inspeccionar palabras clave, para no dar falsos positivos con datos.
_STRIP_RE = re.compile(
    r"--[^\n]*"
    r"|/\*.*?\*/"
    r"|'(?:[^']|'')*'"
    r"|\[(?:[^\]]|\]\])*\]"
    r'|"(?:[^"]|"")*"',
    re.DOTALL,
)


class UnsafeQueryError(ValueError):
    pass


def ensure_read_only(sql: str) -> str:
    """Valida que la consulta T-SQL sea de solo lectura.

    Devuelve el SQL original (sin ';' final). Lanza UnsafeQueryError si no es seguro.
    """
    cleaned = sql.strip()
    if not cleaned:
        raise UnsafeQueryError("La consulta está vacía.")

    skeleton = _STRIP_RE.sub(" ", cleaned).strip().rstrip(";").strip()
    if not skeleton:
        raise UnsafeQueryError("La consulta está vacía.")

    if ";" in skeleton:
        raise UnsafeQueryError(
            "No se permite más de una sentencia por consulta (detecté un ';' en medio del SQL)."
        )

    first_word_match = re.match(r"^(\w+)", skeleton)
    first_word = first_word_match.group(1).upper() if first_word_match else ""
    if first_word not in ("SELECT", "WITH"):
        raise UnsafeQueryError(
            "Solo se permiten consultas SELECT (opcionalmente con WITH). "
            f"La consulta empieza con '{first_word}'."
        )

    forbidden_match = _FORBIDDEN_RE.search(skeleton)
    if forbidden_match:
        found = (forbidden_match.group(1) or forbidden_match.group(0)).upper()
        raise UnsafeQueryError(
            f"'{found}' no está permitido en este servidor de solo lectura."
        )

    return cleaned.rstrip().rstrip(";").rstrip()
