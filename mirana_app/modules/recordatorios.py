"""Recordatorios sin costo: enlaces de WhatsApp «con un clic» para la obstetra y archivo de calendario (.ics) para la paciente.

No se envía nada automáticamente ni se usa ninguna API de pago: el sistema solo prepara el mensaje y el enlace (wa.me); la obstetra
decide enviarlo. Por privacidad, el mensaje NO menciona el servicio (podría revelar un tema de salud sensible) ni datos clínicos.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from urllib.parse import quote

from config import marca, settings
from modules.agenda import DIAS
from modules.permisos import exigir_admin
from modules import citas as citas_mod

_FMT = "%Y-%m-%d %H:%M:%S"


def normalizar_celular(telefono: str | None) -> str | None:
    """Celular peruano en formato internacional sin «+» (51999888777) o None si no es válido."""
    d = re.sub(r"\D", "", telefono or "")
    if re.fullmatch(r"9\d{8}", d):
        return "51" + d
    if re.fullmatch(r"519\d{8}", d):
        return d
    return None


def mensaje_recordatorio(nombre: str, inicio: datetime) -> str:
    primer = (nombre or "").split(" ")[0] or "paciente"
    return (f"Hola {primer}, te recordamos tu cita con {marca.NOMBRE_MARCA} el {DIAS[inicio.weekday()]} {inicio.strftime('%d/%m')} "
            f"a las {inicio.strftime('%H:%M')}. Si no puedes asistir, avísanos para reprogramarla. ¡Te esperamos!")


def enlace_whatsapp(telefono: str | None, mensaje: str) -> str | None:
    n = normalizar_celular(telefono)
    return f"https://wa.me/{n}?text={quote(mensaje)}" if n else None


def citas_para_recordar(conn, actor, desde: date, hasta: date) -> list[dict]:
    """Citas activas del rango con su enlace de recordatorio (None si la paciente no tiene un celular válido)."""
    exigir_admin(actor)
    filas = conn.execute(
        """SELECT c.id, c.inicio, c.estado, p.nombre AS paciente, p.telefono
           FROM citas c JOIN pacientes p ON p.id = c.paciente_id
           WHERE date(c.inicio) BETWEEN ? AND ? AND c.estado IN ('pendiente', 'confirmada') ORDER BY c.inicio""",
        (desde.isoformat(), hasta.isoformat())).fetchall()
    salida = []
    for f in filas:
        inicio = datetime.strptime(f["inicio"], _FMT)
        salida.append({"id": f["id"], "inicio": inicio, "estado": f["estado"], "paciente": f["paciente"],
                       "enlace": enlace_whatsapp(f["telefono"], mensaje_recordatorio(f["paciente"], inicio))})
    return salida


def _esc(t: str) -> str:
    return t.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def generar_ics(conn, actor, cita_id: int, ahora: datetime | None = None) -> str:
    """Evento de calendario (.ics) de UNA cita. Solo la dueña de la cita o la obstetra pueden pedirlo."""
    c = citas_mod.obtener(conn, actor, cita_id)
    ahora = ahora or settings.ahora_lima()
    utc = lambda s: (datetime.strptime(s, _FMT) - settings.ZONA_LIMA.utcoffset(None)).strftime("%Y%m%dT%H%M%SZ")  # noqa: E731
    lineas = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Mirana Consultores//miraIA//ES", "CALSCALE:GREGORIAN", "BEGIN:VEVENT",
              f"UID:cita-{c['id']}@mirana.local", f"DTSTAMP:{(ahora - settings.ZONA_LIMA.utcoffset(None)).strftime('%Y%m%dT%H%M%SZ')}",
              f"DTSTART:{utc(c['inicio'])}", f"DTEND:{utc(c['fin'])}", f"SUMMARY:{_esc('Cita con ' + marca.NOMBRE_MARCA)}",
              f"DESCRIPTION:{_esc(c['servicio'] + '. Llega 10 minutos antes y lleva tu DNI.')}", f"LOCATION:{_esc(marca.UBICACION)}",
              "BEGIN:VALARM", "TRIGGER:-PT24H", "ACTION:DISPLAY", "DESCRIPTION:Recordatorio de tu cita", "END:VALARM", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(lineas) + "\r\n"
