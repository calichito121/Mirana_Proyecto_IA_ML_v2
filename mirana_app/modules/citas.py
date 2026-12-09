"""Citas: reserva, reprogramación, cancelación, confirmación y consultas con control de permisos."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

from config import settings
from database.db import transaccion
from modules import actividad, agenda, pagos, riesgo
from modules.permisos import AccesoDenegado, es_admin, exigir_admin, exigir_propietario_o_admin, exigir_sesion
from modules.seguridad import ErrorValidacion, limpiar_texto

_FMT = "%Y-%m-%d %H:%M:%S"
ESTADOS_ACTIVOS = ("pendiente", "confirmada")


def _parse_inicio(inicio) -> datetime:
    if isinstance(inicio, datetime):
        return inicio.replace(second=0, microsecond=0)
    try:
        return datetime.fromisoformat(str(inicio)).replace(second=0, microsecond=0)
    except ValueError as exc:
        raise ErrorValidacion("La fecha y hora de la cita no son válidas.") from exc


def _servicio_activo(conn, servicio_id):
    s = conn.execute("SELECT * FROM servicios WHERE id=?", (servicio_id,)).fetchone()
    if s is None or not s["activo"]:
        raise ErrorValidacion("El servicio seleccionado no está disponible.")
    return s


def _paciente_activa(conn, paciente_id):
    p = conn.execute("SELECT * FROM pacientes WHERE id=?", (paciente_id,)).fetchone()
    if p is None:
        raise ErrorValidacion("La paciente indicada no existe.")
    if not p["activo"]:
        raise ErrorValidacion("La paciente está desactivada; no se pueden registrar citas.")
    return p


def reservar(conn, actor, paciente_id: int, servicio_id: int, inicio, motivo: str = "",
             canal: str = "web", ahora: datetime | None = None, con_retencion: bool = False) -> int:
    """Registra una cita. Valida permisos, disponibilidad y evita duplicados de forma atómica.

    Copia el precio del servicio y fija el depósito exigido según el riesgo de inasistencia (modules/riesgo.py).
    con_retencion=True reserva el horario solo por unos minutos mientras la paciente paga; si no paga, se libera sola.
    """
    exigir_propietario_o_admin(actor, paciente_id)
    ahora = ahora or settings.ahora_lima()
    inicio = _parse_inicio(inicio)
    if canal not in ("web", "asistente", "administracion"):
        raise ErrorValidacion("Canal de reserva no válido.")
    with transaccion(conn):
        _paciente_activa(conn, paciente_id)
        serv = _servicio_activo(conn, servicio_id)
        libres = agenda.horarios_libres(conn, inicio.date(), serv["duracion_min"], ahora)
        if inicio.strftime("%H:%M") not in libres:
            raise ErrorValidacion("Ese horario ya no está disponible. Elige otro, por favor.")
        fin = inicio + timedelta(minutes=serv["duracion_min"])
        estado = "confirmada" if es_admin(actor) else "pendiente"
        precio = serv["precio_centimos"]
        r = riesgo.evaluar(conn, paciente_id, inicio, canal, 0, ahora)
        deposito = 0 if (es_admin(actor) or precio <= 0) else r["porcentaje"]  # la obstetra puede agendar sin exigir adelanto
        retencion = ((ahora + timedelta(minutes=settings.MINUTOS_RETENCION_HORARIO)).strftime(_FMT)
                     if con_retencion and not es_admin(actor) and precio > 0 else None)
        try:
            cur = conn.execute(
                """INSERT INTO citas(paciente_id, servicio_id, inicio, fin, estado, motivo, canal, creado_en, actualizado_en,
                                     precio_centimos, deposito_pct, riesgo_inasistencia, retencion_hasta)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (paciente_id, servicio_id, inicio.strftime(_FMT), fin.strftime(_FMT), estado,
                 limpiar_texto(motivo, 200), "administracion" if es_admin(actor) else canal,
                 ahora.strftime(_FMT), ahora.strftime(_FMT), precio, deposito, r["probabilidad"], retencion))
        except sqlite3.IntegrityError as exc:  # índice único: otra reserva ganó el horario
            raise ErrorValidacion("Ese horario acaba de ser reservado por otra persona. Elige otro.") from exc
        actividad.registrar(conn, actor["id"], "cita_reservada", f"cita_id={cur.lastrowid}", ahora)
    return cur.lastrowid


def obtener(conn, actor, cita_id: int):
    c = conn.execute(
        """SELECT c.*, s.nombre AS servicio, s.duracion_min, p.nombre AS paciente
           FROM citas c JOIN servicios s ON s.id=c.servicio_id JOIN pacientes p ON p.id=c.paciente_id
           WHERE c.id=?""", (cita_id,)).fetchone()
    if c is None:
        raise ErrorValidacion("La cita indicada no existe.")
    exigir_propietario_o_admin(actor, c["paciente_id"])
    return c


def reprogramar(conn, actor, cita_id: int, nuevo_inicio, ahora: datetime | None = None) -> None:
    ahora = ahora or settings.ahora_lima()
    nuevo_inicio = _parse_inicio(nuevo_inicio)
    with transaccion(conn):
        cita = obtener(conn, actor, cita_id)  # verifica propiedad
        if cita["estado"] not in ESTADOS_ACTIVOS:
            raise ErrorValidacion("Solo se pueden reprogramar citas pendientes o confirmadas.")
        if datetime.strptime(cita["inicio"], _FMT) <= ahora:
            raise ErrorValidacion("No se puede reprogramar una cita que ya pasó.")
        libres = agenda.horarios_libres(conn, nuevo_inicio.date(), cita["duracion_min"], ahora, excluir_cita_id=cita_id)
        if nuevo_inicio.strftime("%H:%M") not in libres:
            raise ErrorValidacion("Ese horario no está disponible. Elige otro, por favor.")
        fin = nuevo_inicio + timedelta(minutes=cita["duracion_min"])
        pagada = pagos.totales(conn, cita_id)["neto"] > 0
        estado = cita["estado"] if (es_admin(actor) or pagada) else "pendiente"  # sin pago, la paciente requiere nueva confirmación
        try:
            conn.execute(
                """UPDATE citas SET inicio=?, fin=?, estado=?, reprogramaciones=reprogramaciones+1, actualizado_en=?
                   WHERE id=?""",
                (nuevo_inicio.strftime(_FMT), fin.strftime(_FMT), estado, ahora.strftime(_FMT), cita_id))
        except sqlite3.IntegrityError as exc:
            raise ErrorValidacion("Ese horario acaba de ser reservado por otra persona. Elige otro.") from exc
        actividad.registrar(conn, actor["id"], "cita_reprogramada", f"cita_id={cita_id}", ahora)


def cancelar(conn, actor, cita_id: int, ahora: datetime | None = None) -> dict:
    """Cancela una cita y aplica la política de reembolso. Devuelve {'reembolsado': céntimos, 'retenido': céntimos}."""
    ahora = ahora or settings.ahora_lima()
    with transaccion(conn):
        cita = obtener(conn, actor, cita_id)
        if cita["estado"] not in ESTADOS_ACTIVOS:
            raise ErrorValidacion("Solo se pueden cancelar citas pendientes o confirmadas.")
        if datetime.strptime(cita["inicio"], _FMT) <= ahora and not es_admin(actor):
            raise ErrorValidacion("No se puede cancelar una cita que ya pasó.")
        conn.execute("UPDATE citas SET estado='cancelada', retencion_hasta=NULL, actualizado_en=? WHERE id=?", (ahora.strftime(_FMT), cita_id))
        dinero = pagos.reembolsar_por_cancelacion(conn, cita, ahora, por_consultorio=es_admin(actor))
        actividad.registrar(conn, actor["id"], "cita_cancelada", f"cita_id={cita_id}", ahora)
    return dinero


def confirmar(conn, actor, cita_id: int, ahora: datetime | None = None) -> None:
    exigir_admin(actor)
    ahora = ahora or settings.ahora_lima()
    cita = obtener(conn, actor, cita_id)
    if cita["estado"] != "pendiente":
        raise ErrorValidacion("Solo se pueden confirmar citas pendientes.")
    conn.execute("UPDATE citas SET estado='confirmada', actualizado_en=? WHERE id=?", (ahora.strftime(_FMT), cita_id))
    actividad.registrar(conn, actor["id"], "cita_confirmada", f"cita_id={cita_id}", ahora)


def marcar_atendida(conn, actor, cita_id: int, nota: str = "", ahora: datetime | None = None) -> None:
    exigir_admin(actor)
    ahora = ahora or settings.ahora_lima()
    cita = obtener(conn, actor, cita_id)
    if cita["estado"] != "confirmada":
        raise ErrorValidacion("Solo se puede marcar como atendida una cita confirmada.")
    conn.execute("UPDATE citas SET estado='atendida', asistencia='asistio', nota_admin=?, actualizado_en=? WHERE id=?",
                 (limpiar_texto(nota, 300), ahora.strftime(_FMT), cita_id))
    actividad.registrar(conn, actor["id"], "cita_atendida", f"cita_id={cita_id}", ahora)


def marcar_no_asistio(conn, actor, cita_id: int, ahora: datetime | None = None) -> dict:
    """La paciente no llegó: la cita se cierra como cancelada con asistencia 'no_asistio' y el adelanto queda retenido.
    Alimenta el historial que usa el modelo de riesgo. Devuelve {'retenido': céntimos}."""
    exigir_admin(actor)
    ahora = ahora or settings.ahora_lima()
    with transaccion(conn):
        cita = obtener(conn, actor, cita_id)
        if cita["estado"] not in ESTADOS_ACTIVOS:
            raise ErrorValidacion("Solo se puede marcar inasistencia en una cita pendiente o confirmada.")
        if datetime.strptime(cita["inicio"], _FMT) > ahora:
            raise ErrorValidacion("La cita todavía no ocurrió: no se puede marcar como inasistencia.")
        conn.execute("UPDATE citas SET estado='cancelada', asistencia='no_asistio', retencion_hasta=NULL, actualizado_en=? WHERE id=?",
                     (ahora.strftime(_FMT), cita_id))
        retenido = max(pagos.totales(conn, cita_id)["neto"], 0)
        actividad.registrar(conn, actor["id"], "cita_no_asistio", f"cita_id={cita_id}", ahora)
    return {"retenido": retenido}


_SELECT = """SELECT c.id, c.paciente_id, p.nombre AS paciente, s.nombre AS servicio, c.inicio, c.fin,
                    c.estado, c.motivo, c.canal, c.reprogramaciones, c.nota_admin,
                    c.precio_centimos, c.deposito_pct, c.riesgo_inasistencia, c.retencion_hasta, c.asistencia
             FROM citas c JOIN pacientes p ON p.id=c.paciente_id JOIN servicios s ON s.id=c.servicio_id"""


def listar_de_paciente(conn, actor, paciente_id: int, solo_futuras_activas: bool = False, ahora=None):
    """Citas de UNA paciente. Una paciente solo puede consultar las suyas."""
    exigir_propietario_o_admin(actor, paciente_id)
    sql, params = _SELECT + " WHERE c.paciente_id=?", [paciente_id]
    if solo_futuras_activas:
        ahora = ahora or settings.ahora_lima()
        sql += " AND c.estado IN ('pendiente','confirmada') AND c.inicio > ?"
        params.append(ahora.strftime(_FMT))
    return conn.execute(sql + " ORDER BY c.inicio", params).fetchall()


def listar_agenda(conn, actor, desde: date, hasta: date, estado: str | None = None):
    """Agenda para el administrador (vista diaria, semanal o mensual según el rango)."""
    exigir_admin(actor)
    sql = _SELECT + " WHERE date(c.inicio) BETWEEN ? AND ?"
    params: list = [desde.isoformat(), hasta.isoformat()]
    if estado:
        sql += " AND c.estado=?"
        params.append(estado)
    return conn.execute(sql + " ORDER BY c.inicio", params).fetchall()
