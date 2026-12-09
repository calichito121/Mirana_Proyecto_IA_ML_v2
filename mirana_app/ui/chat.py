"""Interfaz de chat del asistente virtual: para pacientes con sesión y versión informativa para visitantes."""
from __future__ import annotations

import streamlit as st

from config import marca, settings
from modules.asistente.motor import Asistente, estado_inicial
from modules.pasarela import ocultar_tarjetas
from ui import checkout, tema

NOMBRE = marca.NOMBRE_IA
BIENVENIDA = (f"¡Hola! 👋 Soy **{NOMBRE}**, la asistente virtual con inteligencia artificial de {marca.NOMBRE_MARCA}. Puedo **reservar, reprogramar "
              "o cancelar** tus citas, **cobrarlas con Yape o tarjeta** (adelanto o pago completo), mostrarte tus citas y pagos, contarte sobre "
              "servicios, precios y horarios, y resolver preguntas frecuentes. ¿En qué te ayudo?")
BIENVENIDA_PUBLICA = (f"¡Hola! 👋 Soy **{NOMBRE}**, la asistente virtual con inteligencia artificial. Sin iniciar sesión puedo contarte sobre **servicios, precios, horarios y "
                      "preguntas frecuentes**. Para reservar o cambiar una cita, inicia sesión o crea tu cuenta. Prueba escribiendo: «¿qué servicios ofrecen?»")
MAX_MENSAJES_VISITANTE = 40


def _conversar(conn, actor, pref: str, bienvenida: str, limite: int | None = None) -> None:
    k_msgs, k_est = f"{pref}_mensajes", f"{pref}_estado"
    if k_msgs not in st.session_state:
        st.session_state[k_msgs] = [{"rol": "assistant", "texto": bienvenida, "tipo": "normal"}]
        st.session_state[k_est] = estado_inicial()
    for m in st.session_state[k_msgs]:
        with st.chat_message(m["rol"]):
            if m.get("tipo") == "alarma":
                st.error(m["texto"])
            elif m.get("tipo") == "seguridad":
                st.warning(m["texto"])
            else:
                st.markdown(m["texto"])
    pendiente = st.session_state[k_est].get("pago_pendiente")
    if pendiente and actor is not None:  # formulario seguro de pago dentro de la conversación
        res = checkout.formulario_seguro(conn, actor, pendiente["cita_id"], pendiente["modalidad"], pendiente["metodo"],
                                         pendiente["monto"], f"chat_{pendiente['cita_id']}")
        if res is not None:
            resp, nuevo = Asistente(conn, actor).pago_completado(st.session_state[k_est], res)
            st.session_state[k_est] = nuevo
            st.session_state[k_msgs].append({"rol": "assistant", "texto": resp["texto"], "tipo": "normal"})
            st.rerun()
        if st.button("Cancelar este pago", key=f"cancelar_pago_{pref}"):
            _, nuevo = Asistente(conn, actor).responder("salir", st.session_state[k_est])
            st.session_state[k_est] = nuevo
            st.session_state[k_msgs].append({"rol": "assistant", "texto": "Listo, cancelé el pago. Tu horario sigue retenido unos minutos; "
                                                                           "escribe «quiero pagar» cuando quieras retomarlo.", "tipo": "normal"})
            st.rerun()
    enviados = sum(1 for m in st.session_state[k_msgs] if m["rol"] == "user")
    if limite is not None and enviados >= limite:
        wa = f" Escríbenos al WhatsApp {marca.whatsapp_visible()}." if marca.whatsapp_link() else ""
        st.info("Llegaste al límite de mensajes de esta demostración. Crea tu cuenta para seguir conversando." + wa)
        return
    entrada = st.chat_input("Escribe tu mensaje…", max_chars=settings.MAX_LONGITUD_MENSAJE * 3, key=f"entrada_{pref}")
    if entrada:
        st.session_state[k_msgs].append({"rol": "user", "texto": ocultar_tarjetas(entrada), "tipo": "normal"})  # nunca se muestra un n.º de tarjeta
        respuesta, nuevo = Asistente(conn, actor).responder(entrada, st.session_state[k_est])
        st.session_state[k_est] = nuevo
        st.session_state[k_msgs].append({"rol": "assistant", "texto": respuesta["texto"], "tipo": respuesta["tipo"]})
        st.rerun()
    if st.button("🔄 Empezar una conversación nueva", key=f"nuevo_{pref}"):
        st.session_state.pop(k_msgs, None)
        st.session_state.pop(k_est, None)
        st.rerun()


def mostrar_chat(conn, actor: dict) -> None:
    tema.encabezado(f"{NOMBRE} · asistente con IA", "Reserva, paga y consulta conversando")
    tema.aviso_asistente_automatico()
    _conversar(conn, actor, "chat", BIENVENIDA)


def mostrar_chat_publico(conn) -> None:
    """Chat para visitantes sin sesión: solo información general (no puede crear ni modificar citas)."""
    tema.aviso_asistente_automatico()
    _conversar(conn, None, "chat_pub", BIENVENIDA_PUBLICA, MAX_MENSAJES_VISITANTE)
