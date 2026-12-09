"""Motor conversacional del asistente: máquina de estados + reglas + (apoyo) modelo de ML.

Estados: INICIO -> IDENTIFICACION_INTENCION -> RECOLECCION -> DISPONIBILIDAD -> CONFIRMACION
         -> REGISTRO -> CIERRE.

Orden de decisión por cada mensaje:
  1. Validación y limpieza del texto.
  2. Signos de alarma (reglas de seguridad)  -> máxima prioridad, interrumpe cualquier flujo.
  3. Flujo activo (reservar / reprogramar / cancelar) si lo hay.
  4. Intención por reglas editables; si las reglas no reconocen el mensaje, sugerencia del modelo ML.
  5. Si nada se entiende: mensaje de ayuda y, tras repetirse, derivación a la obstetra.
El asistente no diagnostica, no receta y no recomienda tratamientos.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import date, datetime

from config import marca, settings
from modules import alertas, citas, conocimiento, pagos, riesgo, servicios
from modules import agenda
from modules.asistente import intenciones, ml_intent, parseo, seguridad_sanitaria
from modules.asistente.texto import normalizar
from modules.pasarela import parece_numero_de_tarjeta
from modules.seguridad import ErrorValidacion, limpiar_texto
from modules.permisos import AccesoDenegado

NOMBRE = marca.NOMBRE_IA
FLUJOS = {
    "reservar_cita": ("reservar", ["servicio", "fecha", "hora", "confirmar"]),
    "pagar_cita": ("pagar", ["cita", "modalidad", "metodo", "datos"]),
    "reprogramar_cita": ("reprogramar", ["cita", "fecha", "hora", "confirmar"]),
    "cancelar_cita": ("cancelar", ["cita", "confirmar"]),
}
ESTADO_POR_PASO = {"servicio": "RECOLECCION", "cita": "RECOLECCION", "fecha": "RECOLECCION",
                   "hora": "DISPONIBILIDAD", "confirmar": "CONFIRMACION"}
MENU = ("Puedo ayudarte a: **reservar**, **reprogramar** o **cancelar** una cita, **pagarla** (Yape, tarjeta de crédito o débito, "
        "adelanto o pago completo), ver tus citas y pagos, informarte sobre **servicios, precios y horarios**, "
        "cómo prepararte para tu consulta y resolver preguntas frecuentes.")
METODOS_ORDEN = ["yape", "tarjeta_credito", "tarjeta_debito"]


def estado_inicial() -> dict:
    return {"estado": "INICIO", "flujo": None, "paso": None, "datos": {}, "no_entendidos": 0,
            "sesion": secrets.token_hex(8)}


def _fecha_texto(f: date) -> str:
    from modules.agenda import DIAS
    return f"{DIAS[f.weekday()]} {f.strftime('%d/%m/%Y')}"


def _fh(inicio: str) -> str:
    d = datetime.strptime(inicio, "%Y-%m-%d %H:%M:%S")
    return f"{_fecha_texto(d.date())} a las {d.strftime('%H:%M')}"


def _fmt_cita(c) -> str:
    inicio = datetime.strptime(c["inicio"], "%Y-%m-%d %H:%M:%S")
    return f"{c['servicio']} — {_fecha_texto(inicio.date())} a las {inicio.strftime('%H:%M')} ({c['estado']})"


class Asistente:
    def __init__(self, conn, actor: dict | None, ahora_fn=None, usar_ml: bool = True):
        self.conn, self.actor = conn, actor
        self.paciente_id = (actor or {}).get("paciente_id")
        self._ahora = ahora_fn or settings.ahora_lima
        self.usar_ml = usar_ml

    # ------------------------------------------------------------------ API pública
    def responder(self, mensaje: str, estado: dict | None) -> tuple[dict, dict]:
        estado = dict(estado or estado_inicial())
        estado["datos"] = dict(estado.get("datos", {}))
        traza = [estado["estado"]]
        crudo = mensaje or ""
        texto = limpiar_texto(crudo, 3000)
        info = {"intencion_regla": None, "intencion_ml": None, "confianza": None, "decision": "no_entendido",
                "alarma": 0, "derivada": 0}

        if not texto:
            return self._salida("Escribe tu mensaje y con gusto te ayudo.", estado, traza, info, "normal")

        # 1b) PROTECCIÓN: si la persona escribió un número de tarjeta, no se analiza, no se guarda y se le avisa
        if parece_numero_de_tarjeta(crudo):
            info.update(longitud=0)
            return self._salida("🔒 Parece que escribiste el número de una tarjeta. Por tu seguridad **no lo guardo ni lo uso desde el chat**. "
                                "Cuando llegue el momento de pagar te mostraré un **formulario seguro**. Te recomiendo no volver a compartir "
                                "ese número por mensajes.", estado, traza, info, "seguridad")

        # 2) signos de alarma: prioridad máxima, antes de cualquier regla o modelo
        terminos = [t["termino"] for t in conocimiento.listar_terminos_alarma(self.conn, solo_activos=True)]
        hallados = seguridad_sanitaria.detectar_signos_alarma(texto, terminos)
        if hallados:
            alertas.crear(self.conn, "alarma", self.paciente_id, texto, "; ".join(hallados), self._ahora())
            estado.update(flujo=None, paso=None, datos={}, estado="CIERRE", no_entendidos=0)
            estado.pop("pago_pendiente", None)
            traza += ["IDENTIFICACION_INTENCION", "CIERRE"]
            info.update(decision="alarma", alarma=1, derivada=1)
            return self._salida(seguridad_sanitaria.AVISO_URGENCIA, estado, traza, info, "alarma")

        if len(texto) > settings.MAX_LONGITUD_MENSAJE:
            return self._salida("Tu mensaje es muy largo. ¿Puedes resumirlo en una o dos frases?", estado, traza, info, "normal")

        if estado["estado"] == "CIERRE":
            estado.update(estado="INICIO", flujo=None, paso=None, datos={})
            traza.append("INICIO")

        # 3) flujo activo
        if estado.get("flujo"):
            info["decision"] = "flujo"
            return self._continuar_flujo(texto, estado, traza, info)

        # 4) intención: reglas primero, modelo como apoyo
        traza.append("IDENTIFICACION_INTENCION")
        reglas = conocimiento.reglas_como_diccionario(self.conn)
        intencion, puntaje, _ = intenciones.reconocer_por_reglas(texto, reglas)
        info["intencion_regla"] = intencion
        ml_i, ml_p = ml_intent.predecir(texto) if self.usar_ml else (None, None)
        info["intencion_ml"], info["confianza"] = ml_i, ml_p
        info["longitud"] = len(texto)
        if intencion:
            info["decision"] = "regla"
        elif (faq := intenciones.buscar_faq(texto, conocimiento.listar_faq(self.conn, True))):
            # Una pregunta frecuente creada por la obstetra se responde antes de consultar al modelo.
            info["decision"] = "regla"
            estado["no_entendidos"] = 0
            return self._salida(faq["respuesta"], estado, traza, info, "normal")
        elif ml_i and ml_p is not None and ml_p >= ml_intent.umbral():
            intencion, info["decision"] = ml_i, "ml"

        if intencion is None or intencion == "fuera_de_alcance":
            return self._no_entendido(texto, estado, traza, info, fuera_de_alcance=(intencion == "fuera_de_alcance"))
        estado["no_entendidos"] = 0
        return self._despachar(intencion, texto, estado, traza, info)

    # ------------------------------------------------------------------ despacho
    def _despachar(self, intencion, texto, estado, traza, info):
        if intencion in FLUJOS:
            if not self.paciente_id:
                return self._salida(self._necesita_cuenta("gestionar citas"), estado, traza, info, "normal")
            flujo, _ = FLUJOS[intencion]
            estado.update(flujo=flujo, paso=None, datos={})
            if flujo == "pagar":
                self._extraer_datos_pago(texto, estado)
            else:
                self._extraer_datos_iniciales(texto, estado)
            return self._avanzar(estado, traza, info)
        manejadores = {
            "saludo_despedida": self._saludo, "consultar_servicios": self._servicios,
            "consultar_horarios": self._horarios, "preparacion_consulta": self._preparacion,
            "consultar_mis_citas": self._mis_citas, "pregunta_frecuente": self._faq,
            "consultar_precios": self._precios, "consultar_pagos": self._mis_pagos,
            "derivar_revision": self._derivar,
        }
        return manejadores[intencion](texto, estado, traza, info)

    def _necesita_cuenta(self, accion: str) -> str:
        """Mensaje cuando la operación requiere una paciente con sesión (administradora o visitante)."""
        if self.actor:  # administradora u otro rol sin ficha de paciente
            return f"Para {accion} necesitas iniciar sesión como paciente."
        from config import marca

        wa = f" También puedes escribirme al WhatsApp {marca.whatsapp_visible()}." if marca.whatsapp_link() else ""
        return (f"Para {accion} necesito que inicies sesión o crees tu cuenta de paciente (pestañas «Ingresar» y «Crear cuenta», arriba).{wa} "
                "Mientras tanto puedo contarte sobre servicios, horarios y preguntas frecuentes.")

    # ------------------------------------------------------------------ respuestas informativas
    def _saludo(self, texto, estado, traza, info):
        n = normalizar(texto)
        if any(p in n for p in ("gracias", "chau", "adios", "hasta luego")):
            estado["estado"] = "CIERRE"
            traza.append("CIERRE")
            return self._salida("¡Con gusto! Que tengas un excelente día. Aquí estaré si necesitas algo más. 💗", estado, traza, info, "normal")
        nombre = (self.actor or {}).get("nombre", "").split(" ")[0]
        return self._salida(f"¡Hola{', ' + nombre if nombre else ''}! 👋 Soy **{NOMBRE}**, la asistente virtual con IA de {marca.NOMBRE_MARCA}. {MENU}", estado, traza, info, "normal")

    def _servicios(self, texto, estado, traza, info):
        lista = servicios.listar(self.conn)
        if not lista:
            return self._salida("Por ahora no hay servicios disponibles para reservar.", estado, traza, info, "normal")
        lineas = [f"- **{s['nombre']}** ({s['duracion_min']} min" + (f", {pagos.fmt(s['precio_centimos'])}" if s["precio_centimos"] else "") + f"): {s['descripcion']}" for s in lista]
        return self._salida("Estos son nuestros servicios:\n\n" + "\n".join(lineas) + "\n\n¿Quieres reservar alguno?", estado, traza, info, "normal")

    def _horarios(self, texto, estado, traza, info):
        hoy = self._ahora().date()
        f = parseo.parsear_fecha(texto, hoy)
        if f:
            libres = agenda.horarios_libres(self.conn, f, None, self._ahora())
            if libres:
                return self._salida(f"Para el **{_fecha_texto(f)}** hay estos horarios libres: {', '.join(libres)}. ¿Quieres reservar uno?", estado, traza, info, "normal")
            return self._salida(f"Para el {_fecha_texto(f)} no hay horarios libres. Prueba con otra fecha.", estado, traza, info, "normal")
        resumen = agenda.resumen_semanal(self.conn)
        if not resumen:
            return self._salida("Aún no hay horarios de atención publicados.", estado, traza, info, "normal")
        lineas = [f"- {d.capitalize()}: {' y '.join(r)}" for d, r in resumen]
        return self._salida("Nuestros horarios de atención son:\n\n" + "\n".join(lineas) + "\n\nSi me dices una fecha, te muestro los horarios libres.", estado, traza, info, "normal")

    def _preparacion(self, texto, estado, traza, info):
        lista = servicios.listar(self.conn)
        sid = intenciones.buscar_servicio(texto, lista)
        if sid:
            s = servicios.obtener(self.conn, sid)
            return self._salida(f"Para **{s['nombre']}**: {s['preparacion'] or 'La obstetra te dará las indicaciones al confirmar tu cita.'}", estado, traza, info, "normal")
        nombres = ", ".join(s["nombre"] for s in lista)
        return self._salida("En general, lleva tu DNI, tus controles o exámenes anteriores si los tienes y llega unos 10 minutos antes. "
                            f"Si me dices el servicio ({nombres}) te doy la indicación específica. "
                            "Para cualquier indicación médica, la obstetra es quien decide.", estado, traza, info, "normal")

    def _mis_citas(self, texto, estado, traza, info):
        if not self.paciente_id:
            return self._salida(self._necesita_cuenta("ver tus citas"), estado, traza, info, "normal")
        lista = citas.listar_de_paciente(self.conn, self.actor, self.paciente_id, True, self._ahora())
        if not lista:
            return self._salida("No tienes citas próximas. ¿Quieres reservar una?", estado, traza, info, "normal")
        lineas = [f"- N.° {c['id']} · {_fmt_cita(c)}{self._estado_pago_texto(c)}" for c in lista]
        return self._salida("Tus próximas citas:\n\n" + "\n".join(lineas) + "\n\nSi alguna tiene saldo o está sin pagar, escribe «quiero pagar».", estado, traza, info, "normal")

    def _faq(self, texto, estado, traza, info):
        faq = intenciones.buscar_faq(texto, conocimiento.listar_faq(self.conn, True))
        if faq:
            return self._salida(faq["respuesta"], estado, traza, info, "normal")
        return self._derivar(texto, estado, traza, info, motivo="No tengo una respuesta registrada para esa pregunta.")

    def _derivar(self, texto, estado, traza, info, motivo: str | None = None):
        alertas.crear(self.conn, "revision", self.paciente_id, texto, "", self._ahora())
        info.update(decision="derivacion", derivada=1)
        pre = (motivo + " ") if motivo else ""
        if self.actor and self.paciente_id:
            cierre = "**Ya dejé tu consulta registrada** para su revisión y la obstetra te responderá. "
        else:
            from config import marca

            wa = f" al WhatsApp {marca.whatsapp_visible()}" if marca.whatsapp_link() else ""
            cierre = f"Para que la obstetra pueda responderte, crea tu cuenta de paciente o escríbele{wa}. "
        return self._salida(pre + "Esta consulta debe ser revisada por la obstetra: yo no puedo diagnosticar, recetar ni recomendar tratamientos. "
                            + cierre + "Si sientes que es urgente, acude a un establecimiento de salud.", estado, traza, info, "derivacion")

    def _no_entendido(self, texto, estado, traza, info, fuera_de_alcance=False):
        estado["no_entendidos"] = estado.get("no_entendidos", 0) + 1
        if fuera_de_alcance:
            return self._salida("Solo puedo ayudarte con citas, horarios, servicios y preguntas del consultorio. " + MENU, estado, traza, info, "normal")
        if estado["no_entendidos"] >= 2:
            estado["no_entendidos"] = 0
            return self._derivar(texto, estado, traza, info, motivo="No logré entender tu mensaje.")
        return self._salida("No logré entender tu mensaje. ¿Puedes escribirlo de otra forma? " + MENU, estado, traza, info, "normal")

    # ------------------------------------------------------------------ flujos con pasos
    def _extraer_datos_iniciales(self, texto, estado):
        """Si el primer mensaje ya trae servicio, fecha u hora, se aprovechan (reduce interacciones)."""
        d, hoy = estado["datos"], self._ahora().date()
        if estado["flujo"] in ("reservar",):
            d["servicio_id"] = intenciones.buscar_servicio(texto, servicios.listar(self.conn))
        f = parseo.parsear_fecha(texto, hoy)
        if f and hoy <= f <= hoy + __import__("datetime").timedelta(days=settings.DIAS_MAXIMOS_RESERVA):
            d["fecha"] = f.isoformat()
        h = parseo.parsear_hora(texto)
        if h:
            d["hora_pedida"] = h

    def _faltante(self, estado) -> str:
        _, pasos = FLUJOS[{"reservar": "reservar_cita", "reprogramar": "reprogramar_cita", "cancelar": "cancelar_cita"}[estado["flujo"]]]
        d = estado["datos"]
        llaves = {"servicio": "servicio_id", "cita": "cita_id", "fecha": "fecha", "hora": "hora", "confirmar": "confirmado"}
        for p in pasos:
            if p == "confirmar" or not d.get(llaves[p]):
                return p
        return "confirmar"

    def _avanzar(self, estado, traza, info):
        """Decide el siguiente paso del flujo y formula la pregunta correspondiente."""
        if estado["flujo"] == "pagar":
            return self._avanzar_pago(estado, traza, info)
        d, hoy = estado["datos"], self._ahora().date()
        estado["no_entendidos"] = 0
        paso = self._faltante(estado)
        # El paso 'cita' puede autocompletarse si solo hay una cita candidata
        if paso == "cita":
            candidatas = citas.listar_de_paciente(self.conn, self.actor, self.paciente_id, True, self._ahora())
            if not candidatas:
                return self._cerrar_flujo(estado, traza, info, "No tienes citas próximas pendientes o confirmadas para modificar.")
            d["opciones_citas"] = [c["id"] for c in candidatas]
            if len(candidatas) == 1:
                d["cita_id"] = candidatas[0]["id"]
                return self._avanzar(estado, traza, info)
            estado["paso"], estado["estado"] = "cita", "RECOLECCION"
            traza.append("RECOLECCION")
            lineas = [f"{i}. {_fmt_cita(c)}" for i, c in enumerate(candidatas, 1)]
            return self._salida("¿Cuál de tus citas?\n\n" + "\n".join(lineas) + "\n\nResponde con el número.", estado, traza, info, "normal")
        if paso == "servicio":
            lista = servicios.listar(self.conn)
            d["opciones_servicios"] = [s["id"] for s in lista]
            estado["paso"], estado["estado"] = "servicio", "RECOLECCION"
            traza.append("RECOLECCION")
            lineas = [f"{i}. {s['nombre']} ({s['duracion_min']} min)" for i, s in enumerate(lista, 1)]
            return self._salida("¿Qué tipo de atención necesitas?\n\n" + "\n".join(lineas) + "\n\nResponde con el número o el nombre.", estado, traza, info, "normal")
        if paso == "fecha":
            estado["paso"], estado["estado"] = "fecha", "RECOLECCION"
            traza.append("RECOLECCION")
            return self._salida("¿Para qué día? Puedes escribir «mañana», «el lunes» o una fecha como 15/12.", estado, traza, info, "normal")
        if paso == "hora":
            fecha = date.fromisoformat(d["fecha"])
            libres = agenda.horarios_libres(self.conn, fecha, self._duracion(estado), self._ahora(),
                                            excluir_cita_id=d.get("cita_id"))
            traza.append("DISPONIBILIDAD")
            if not libres:
                d.pop("fecha", None)
                d.pop("hora_pedida", None)
                estado["paso"], estado["estado"] = "fecha", "RECOLECCION"
                return self._salida(f"El {_fecha_texto(fecha)} no tiene horarios libres. ¿Te sirve otro día?", estado, traza, info, "normal")
            pedida = d.pop("hora_pedida", None)
            if pedida in libres:
                d["hora"] = pedida
                return self._avanzar(estado, traza, info)
            d["opciones_horas"] = libres[:8]
            estado["paso"], estado["estado"] = "hora", "DISPONIBILIDAD"
            lineas = [f"{i}. {h}" for i, h in enumerate(d["opciones_horas"], 1)]
            extra = f" (hay más horarios; escribe una hora como 10:30)" if len(libres) > 8 else ""
            return self._salida(f"Horarios libres para el **{_fecha_texto(fecha)}**:\n\n" + "\n".join(lineas) + f"\n\nElige uno con el número o escribe la hora{extra}.", estado, traza, info, "normal")
        # paso == 'confirmar'
        estado["paso"], estado["estado"] = "confirmar", "CONFIRMACION"
        traza.append("CONFIRMACION")
        return self._salida(self._resumen_confirmacion(estado) + "\n\n¿Confirmas? Responde **sí** o **no**.", estado, traza, info, "normal")

    def _duracion(self, estado):
        d = estado["datos"]
        if d.get("servicio_id"):
            s = servicios.obtener(self.conn, d["servicio_id"])
            return s["duracion_min"] if s else None
        if d.get("cita_id"):
            return citas.obtener(self.conn, self.actor, d["cita_id"])["duracion_min"]
        return None

    def _resumen_confirmacion(self, estado) -> str:
        d, flujo = estado["datos"], estado["flujo"]
        if flujo == "cancelar":
            c = citas.obtener(self.conn, self.actor, d["cita_id"])
            return f"Vas a **cancelar** esta cita: {c['servicio']}, {_fh(c['inicio'])}." + self._aviso_reembolso(c)
        f = date.fromisoformat(d["fecha"])
        if flujo == "reservar":
            s = servicios.obtener(self.conn, d["servicio_id"])
            return f"Voy a **reservar**: {s['nombre']} el {_fecha_texto(f)} a las {d['hora']}."
        c = citas.obtener(self.conn, self.actor, d["cita_id"])
        return f"Voy a **reprogramar** tu cita de {c['servicio']} ({_fh(c['inicio'])}) para el {_fecha_texto(f)} a las {d['hora']}."

    def _cerrar_flujo(self, estado, traza, info, texto):
        estado.update(flujo=None, paso=None, datos={}, estado="CIERRE")
        estado.pop("pago_pendiente", None)
        traza.append("CIERRE")
        return self._salida(texto, estado, traza, info, "normal")

    def _continuar_flujo(self, texto, estado, traza, info):
        d, hoy, paso = estado["datos"], self._ahora().date(), estado.get("paso")
        if parseo.quiere_salir(texto):
            return self._cerrar_flujo(estado, traza, info, "Listo, no registré ningún cambio. ¿En qué más puedo ayudarte?")
        if estado["flujo"] == "pagar":
            return self._continuar_pago(texto, estado, traza, info)
        traza.append("IDENTIFICACION_INTENCION")
        ok = False
        if paso == "servicio":
            ops = d.get("opciones_servicios", [])
            i = parseo.elegir_numero(texto, len(ops))
            sid = ops[i] if i is not None else intenciones.buscar_servicio(texto, servicios.listar(self.conn))
            if sid:
                d["servicio_id"], ok = sid, True
        elif paso == "cita":
            ops = d.get("opciones_citas", [])
            i = parseo.elegir_numero(texto, len(ops))
            if i is not None:
                d["cita_id"], ok = ops[i], True
        elif paso == "fecha":
            f = parseo.parsear_fecha(texto, hoy)
            if f is not None:
                if f < hoy:
                    return self._reintentar(estado, traza, info, "Esa fecha ya pasó. Indica una fecha de hoy en adelante.")
                if f > hoy + __import__("datetime").timedelta(days=settings.DIAS_MAXIMOS_RESERVA):
                    return self._reintentar(estado, traza, info, f"Solo puedo agendar hasta {settings.DIAS_MAXIMOS_RESERVA} días adelante.")
                d["fecha"], ok = f.isoformat(), True
                h = parseo.parsear_hora(texto)
                if h:
                    d["hora_pedida"] = h
        elif paso == "hora":
            ops = d.get("opciones_horas", [])
            i = parseo.elegir_numero(texto, len(ops))
            h = ops[i] if i is not None else parseo.parsear_hora(texto)
            if h:
                libres = agenda.horarios_libres(self.conn, date.fromisoformat(d["fecha"]), self._duracion(estado),
                                                self._ahora(), excluir_cita_id=d.get("cita_id"))
                if h in libres:
                    d["hora"], ok = h, True
                else:
                    return self._reintentar(estado, traza, info, f"El horario {h} no está libre.")
            else:  # ¿cambió de fecha?
                f = parseo.parsear_fecha(texto, hoy)
                if f is not None and f >= hoy:
                    d["fecha"] = f.isoformat()
                    d.pop("hora", None)
                    ok = True
        elif paso == "confirmar":
            r = parseo.es_afirmacion(texto)
            if r is None:
                return self._reintentar(estado, traza, info, "No te entendí.")
            if r is False:
                return self._cerrar_flujo(estado, traza, info, "Entendido, no registré nada. Si quieres, podemos intentarlo con otro horario.")
            return self._ejecutar(estado, traza, info)
        if not ok:
            return self._reintentar(estado, traza, info, "No logré entender esa respuesta.")
        return self._avanzar(estado, traza, info)

    def _reintentar(self, estado, traza, info, aviso):
        estado["no_entendidos"] = estado.get("no_entendidos", 0) + 1
        if estado["no_entendidos"] >= 3:
            return self._cerrar_flujo(estado, traza, info, "No logré completar la operación. Puedes intentarlo de nuevo escribiendo «quiero una cita», o usar la sección «Citas» de la página.")
        respuesta, _ = self._avanzar_sin_contar(estado, traza, info)
        respuesta["texto"] = aviso + "\n\n" + respuesta["texto"]
        return respuesta, estado

    def _avanzar_sin_contar(self, estado, traza, info):
        previo = estado["no_entendidos"]
        r = self._avanzar(estado, traza, info)
        estado["no_entendidos"] = previo
        return r

    def _ejecutar(self, estado, traza, info):
        d, flujo = estado["datos"], estado["flujo"]
        traza.append("REGISTRO")
        try:
            if flujo == "reservar":
                cid = citas.reservar(self.conn, self.actor, self.paciente_id, d["servicio_id"], f"{d['fecha']} {d['hora']}",
                                     canal="asistente", ahora=self._ahora(), con_retencion=True)
                if pagos.totales(self.conn, cid)["total"] > 0:  # hay precio: se pasa directo al pago
                    estado.update(flujo="pagar", paso=None, datos={"cita_id": cid})
                    resp, nuevo = self._avanzar(estado, traza, info)
                    resp["texto"] = (f"✅ Reservé tu cita N.° {cid}. Tu horario queda **retenido {settings.MINUTOS_RETENCION_HORARIO} minutos** "
                                     "para que la pagues.\n\n" + resp["texto"])
                    return resp, nuevo
                msg = (f"✅ ¡Listo! Tu cita quedó registrada (N.° {cid}) y está **pendiente de confirmación** por la obstetra. "
                       "Puedes ver su estado en «Mis citas».")
            elif flujo == "reprogramar":
                citas.reprogramar(self.conn, self.actor, d["cita_id"], f"{d['fecha']} {d['hora']}", self._ahora())
                pagada = pagos.totales(self.conn, d["cita_id"])["neto"] > 0
                msg = ("✅ Tu cita fue reprogramada. **Tu pago se mantiene** y la cita sigue confirmada." if pagada else
                       "✅ Tu cita fue reprogramada y quedó **pendiente de confirmación** por la obstetra.")
            else:
                dinero = citas.cancelar(self.conn, self.actor, d["cita_id"], self._ahora())
                msg = "✅ Tu cita fue cancelada."
                if dinero["reembolsado"]:
                    msg += f" 💸 Te devolveré **{pagos.fmt(dinero['reembolsado'])}** por el mismo medio de pago."
                elif dinero["retenido"]:
                    msg += f" Como faltaban menos de {settings.HORAS_REEMBOLSO} horas, el adelanto de {pagos.fmt(dinero['retenido'])} queda retenido según la política de cancelación."
        except (ErrorValidacion, AccesoDenegado) as exc:
            if flujo != "cancelar" and "horario" in str(exc).lower():
                d.pop("hora", None)
                estado["paso"] = None
                resp, nuevo = self._avanzar(estado, traza, info)
                resp["texto"] = f"⚠️ {exc}\n\n" + resp["texto"]
                return resp, nuevo
            return self._cerrar_flujo(estado, traza, info, f"No pude completar la operación: {exc}")
        return self._cerrar_flujo(estado, traza, info, msg)


    # ------------------------------------------------------------------ pagos
    def _estado_pago_texto(self, c) -> str:
        if not c["precio_centimos"]:
            return ""
        t = pagos.totales(self.conn, c["id"])
        e = pagos.estado_pago(t)
        if e == "pagado":
            return f" · 💚 pagada ({pagos.fmt(t['neto'])})"
        if e == "adelanto":
            return f" · 💛 adelanto {pagos.fmt(t['neto'])}, saldo {pagos.fmt(t['saldo'])}"
        if c["retencion_hasta"]:
            return f" · ⏳ pendiente de pago (horario retenido hasta las {c['retencion_hasta'][11:16]})"
        return f" · 🧾 por pagar {pagos.fmt(t['total'])}"

    def _aviso_reembolso(self, c) -> str:
        t = pagos.totales(self.conn, c["id"])
        if t["neto"] <= 0:
            return ""
        horas = (datetime.strptime(c["inicio"], "%Y-%m-%d %H:%M:%S") - self._ahora()).total_seconds() / 3600
        if horas >= settings.HORAS_REEMBOLSO:
            return f"\n\n💸 Como cancelas con {settings.HORAS_REEMBOLSO} horas o más de anticipación, **te devuelvo {pagos.fmt(t['neto'])}**."
        return (f"\n\n⚠️ Faltan menos de {settings.HORAS_REEMBOLSO} horas: según la política de cancelación, "
                f"**el adelanto de {pagos.fmt(t['neto'])} no se devuelve**.")

    def _precios(self, texto, estado, traza, info):
        lista = servicios.listar(self.conn)
        precios = [f"- {s['nombre']}: **{pagos.fmt(s['precio_centimos'])}**" for s in lista if s["precio_centimos"]]
        base = settings.PORCENTAJE_ADELANTO_BASE
        cuerpo = ("💳 **Precios**\n\n" + "\n".join(precios) + "\n\n" if precios else "Aún no hay precios publicados.\n\n")
        cuerpo += ("**Cómo puedes pagar:** Yape, tarjeta de crédito o tarjeta de débito, ya sea el **pago completo** o un **adelanto**.\n"
                   f"**Adelanto:** puedes dejar {base} % para asegurar tu horario. Según tu historial de asistencia, a veces pido un adelanto "
                   f"obligatorio de {settings.DEPOSITO_RIESGO_MEDIO} % o {settings.DEPOSITO_RIESGO_ALTO} %.\n"
                   f"**Cancelación:** si cancelas con {settings.HORAS_REEMBOLSO} horas o más, te devuelvo lo pagado; con menos, el adelanto queda retenido.")
        return self._salida(cuerpo, estado, traza, info, "normal")

    def _mis_pagos(self, texto, estado, traza, info):
        if not self.paciente_id:
            return self._salida(self._necesita_cuenta("ver tus pagos"), estado, traza, info, "normal")
        lista = pagos.historial(self.conn, self.actor, self.paciente_id)
        if not lista:
            return self._salida("Todavía no tienes pagos registrados. Cuando reserves una cita puedo cobrarla aquí mismo con Yape o tarjeta. 💳", estado, traza, info, "normal")
        lineas = [f"- {g['creado_en'][:10]} · {pagos.CONCEPTOS[g['concepto']]} {pagos.fmt(g['monto_centimos'])} · "
                  f"{g['detalle'] or pagos.METODOS[g['metodo']]} · {'✅' if g['estado'] == 'aprobado' else '❌ rechazado'} · {g['comprobante']}" for g in lista[:6]]
        por_pagar = [c for c in citas.listar_de_paciente(self.conn, self.actor, self.paciente_id, True, self._ahora())
                     if pagos.opciones(self.conn, self.actor, c["id"])["modalidades"]]
        extra = f"\n\nTienes **{len(por_pagar)}** cita(s) con pago pendiente. Escribe «quiero pagar» y te ayudo." if por_pagar else ""
        return self._salida("🧾 Tus últimos pagos:\n\n" + "\n".join(lineas) + extra, estado, traza, info, "normal")

    def _extraer_datos_pago(self, texto, estado):
        n = normalizar(texto)
        d = estado["datos"]
        if "yape" in n or "yapear" in n:
            d["metodo"] = "yape"
        elif "credito" in n:
            d["metodo"] = "tarjeta_credito"
        elif "debito" in n:
            d["metodo"] = "tarjeta_debito"
        if "adelanto" in n:
            d["modalidad"] = "adelanto"
        elif "completo" in n or "todo" in n.split():
            d["modalidad"] = "completo"
        elif "saldo" in n:
            d["modalidad"] = "saldo"

    def _citas_por_pagar(self):
        lista = citas.listar_de_paciente(self.conn, self.actor, self.paciente_id, True, self._ahora())
        return [c for c in lista if pagos.opciones(self.conn, self.actor, c["id"])["modalidades"]]

    def _avanzar_pago(self, estado, traza, info):
        d = estado["datos"]
        estado["no_entendidos"] = 0
        if not d.get("cita_id"):
            candidatas = self._citas_por_pagar()
            if not candidatas:
                return self._cerrar_flujo(estado, traza, info, "No tienes citas con pagos pendientes. ✅ ¿Quieres reservar una nueva?")
            d["opciones_citas"] = [c["id"] for c in candidatas]
            if len(candidatas) == 1:
                d["cita_id"] = candidatas[0]["id"]
            else:
                estado["paso"], estado["estado"] = "cita", "RECOLECCION"
                traza.append("RECOLECCION")
                lineas = [f"{i}. {_fmt_cita(c)}{self._estado_pago_texto(c)}" for i, c in enumerate(candidatas, 1)]
                return self._salida("¿Cuál cita quieres pagar?\n\n" + "\n".join(lineas) + "\n\nResponde con el número.", estado, traza, info, "normal")
        op = pagos.opciones(self.conn, self.actor, d["cita_id"])
        if not op["modalidades"]:
            return self._cerrar_flujo(estado, traza, info, "Esa cita no tiene pagos pendientes. ✅")
        traza.append("PAGO")
        estado["estado"] = "PAGO"
        if d.get("modalidad") and d["modalidad"] not in list(op["modalidades"]) + ["consultorio"]:
            d.pop("modalidad")
        if not d.get("modalidad"):
            claves = list(op["modalidades"]) + (["consultorio"] if op["en_consultorio"] else [])
            d["opciones_modalidad"] = claves
            if len(claves) == 1:
                d["modalidad"] = claves[0]
            else:
                estado["paso"] = "modalidad"
                return self._salida(self._texto_modalidades(d["cita_id"], op, claves), estado, traza, info, "normal")
        if d["modalidad"] == "consultorio":
            pagos.elegir_pago_en_consultorio(self.conn, self.actor, d["cita_id"], self._ahora())
            return self._cerrar_flujo(estado, traza, info, "Listo 💗 Tu cita queda **pendiente de confirmación** por la obstetra y pagarás en el consultorio. "
                                                          "Recuerda que si cancelas o reprogramas, puedes hacerlo conmigo cuando quieras.")
        monto = op["modalidades"][d["modalidad"]]
        if not d.get("metodo"):
            estado["paso"] = "metodo"
            return self._salida(f"Perfecto, vas a pagar **{pagos.fmt(monto)}**. ¿Con qué método?\n\n1. 💜 Yape\n2. 💳 Tarjeta de crédito\n3. 💳 Tarjeta de débito\n\n"
                                "Responde con el número o el nombre.", estado, traza, info, "normal")
        estado["paso"] = "datos"
        estado["pago_pendiente"] = {"cita_id": d["cita_id"], "modalidad": d["modalidad"], "metodo": d["metodo"], "monto": monto}
        return self._salida(f"Listo: **{pagos.fmt(monto)}** con **{pagos.METODOS[d['metodo']]}**. 🔒 Por tu seguridad, completa los datos en el "
                            "**formulario seguro** que aparece aquí abajo. **No escribas tu tarjeta ni tu código de Yape en el chat.**",
                            estado, traza, info, "pago")

    def _texto_modalidades(self, cita_id, op, claves) -> str:
        c = citas.obtener(self.conn, self.actor, cita_id)
        lineas = [f"💳 **{c['servicio']}** · {_fh(c['inicio'])}", f"Total: **{pagos.fmt(op['total'])}**"
                  + (f" · ya pagaste {pagos.fmt(op['neto'])}" if op["neto"] else "")]
        if op["obligatorio"]:
            r = riesgo.evaluar(self.conn, c["paciente_id"], datetime.strptime(c["inicio"], "%Y-%m-%d %H:%M:%S"), c["canal"],
                               c["reprogramaciones"], self._ahora(), excluir_cita_id=cita_id)
            motivo = f" (influye: {', '.join(r['factores'])})" if r["factores"] else ""
            lineas.append(f"Para confirmar esta cita necesito un **adelanto de al menos {op['deposito_pct']} %**{motivo}. "
                          "Es para asegurar tu horario y se descuenta del total.")
        lineas.append("\n¿Cómo prefieres pagar?\n")
        nombres = {"adelanto": f"Adelanto de **{pagos.fmt(op['modalidades'].get('adelanto', 0))}** (el resto lo pagas en el consultorio)",
                   "completo": f"Pago completo de **{pagos.fmt(op['modalidades'].get('completo', 0))}**",
                   "saldo": f"Pagar el saldo de **{pagos.fmt(op['modalidades'].get('saldo', 0))}**",
                   "consultorio": "Pagar en el consultorio (queda pendiente de confirmación)"}
        lineas += [f"{i}. {nombres[k]}" for i, k in enumerate(claves, 1)]
        return "\n".join(lineas) + "\n\nResponde con el número."

    def _continuar_pago(self, texto, estado, traza, info):
        d, paso, n = estado["datos"], estado.get("paso"), normalizar(texto)
        traza.append("PAGO")
        ok = False
        if paso == "cita":
            i = parseo.elegir_numero(texto, len(d.get("opciones_citas", [])))
            if i is not None:
                d["cita_id"], ok = d["opciones_citas"][i], True
        elif paso == "modalidad":
            claves = d.get("opciones_modalidad", [])
            i = parseo.elegir_numero(texto, len(claves))
            k = claves[i] if i is not None else next((c for c, pal in (("adelanto", "adelanto"), ("completo", "complet"), ("saldo", "saldo"),
                                                                         ("consultorio", "consultorio")) if pal in n and c in claves), None)
            if k:
                d["modalidad"], ok = k, True
        elif paso == "metodo":
            i = parseo.elegir_numero(texto, len(METODOS_ORDEN))
            k = METODOS_ORDEN[i] if i is not None else ("yape" if "yape" in n else "tarjeta_credito" if "credito" in n else
                                                         "tarjeta_debito" if "debito" in n else None)
            if k:
                d["metodo"], ok = k, True
        elif paso == "datos":
            if "cambiar" in n:
                d.pop("metodo", None)
                estado.pop("pago_pendiente", None)
                return self._avanzar(estado, traza, info)
            return self._salida("Sigo esperando que completes el **formulario seguro** de abajo 🔒. Si prefieres otro método escribe «cambiar método»; "
                                "para dejarlo, escribe «salir».", estado, traza, info, "pago")
        if not ok:
            return self._reintentar(estado, traza, info, "No logré entender esa respuesta.")
        return self._avanzar(estado, traza, info)

    def pago_completado(self, estado: dict | None, resultado: dict) -> tuple[dict, dict]:
        """La interfaz llama esto cuando el formulario seguro termina de cobrar. Devuelve (respuesta, estado nuevo)."""
        estado = dict(estado or estado_inicial())
        estado["datos"] = dict(estado.get("datos", {}))
        traza = [estado["estado"]]
        info = {"intencion_regla": None, "intencion_ml": None, "confianza": None, "decision": "flujo", "alarma": 0, "derivada": 0}
        if resultado.get("aprobado"):
            saldo = resultado.get("saldo", 0)
            texto = (f"✅ **¡Pago aprobado!** Recibí **{pagos.fmt(resultado['monto'])}** con {resultado['detalle']}. "
                     f"Tu cita quedó **confirmada** 🎉\n\n🧾 Comprobante: **{resultado['comprobante']}**")
            if saldo:
                texto += f"\n\nTe queda un saldo de **{pagos.fmt(saldo)}** que puedes pagar en el consultorio o aquí cuando quieras (escribe «quiero pagar»)."
            return self._cerrar_flujo(estado, traza, info, texto)
        estado["datos"].pop("metodo", None)
        estado.pop("pago_pendiente", None)
        resp, nuevo = self._avanzar(estado, traza, info)
        resp["texto"] = f"⚠️ No pude procesar el pago: {resultado.get('motivo') or 'la operación fue rechazada'}. Puedes intentarlo con otro método.\n\n" + resp["texto"]
        return resp, nuevo

    # ------------------------------------------------------------------ salida y registro de uso
    def _salida(self, texto, estado, traza, info, tipo):
        if traza[-1] != estado["estado"]:
            traza.append(estado["estado"])
        sesion = hashlib.sha256(estado["sesion"].encode()).hexdigest()[:12]
        self.conn.execute(
            """INSERT INTO consultas_asistente(fecha, sesion_anonima, intencion_regla, intencion_ml, confianza_ml,
                                               decision, alarma, derivada, longitud) VALUES (?,?,?,?,?,?,?,?,?)""",
            (self._ahora().isoformat(sep=" "), sesion, info["intencion_regla"], info["intencion_ml"], info["confianza"],
             info["decision"], info["alarma"], info["derivada"], info.get("longitud", 0)))
        resp = {"texto": texto, "tipo": tipo, "estado": estado["estado"], "traza": traza,
                "decision": info["decision"], "intencion_regla": info["intencion_regla"],
                "intencion_ml": info["intencion_ml"], "confianza_ml": info["confianza"]}
        return resp, estado
