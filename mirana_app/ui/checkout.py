"""Caja de pago (checkout) de Streamlit: formulario seguro para Yape y tarjetas de crédito/débito.

Los datos de la tarjeta se escriben AQUÍ (nunca en el chat), viajan una sola vez a `pagos.pagar` y no se guardan:
solo queda la marca, los últimos 4 dígitos y la referencia de la pasarela. En producción esta caja se reemplaza por los
campos seguros (hosted fields) de la pasarela real, que tokenizan la tarjeta en el navegador.
"""
from __future__ import annotations

import streamlit as st

from modules import pagos, riesgo
from modules.pasarela import TARJETAS_DE_PRUEBA
from modules.permisos import AccesoDenegado
from modules.seguridad import ErrorValidacion

ETIQUETA_METODO = {"yape": "💜 Yape", "tarjeta_credito": "💳 Tarjeta de crédito", "tarjeta_debito": "💳 Tarjeta de débito"}


def formulario_seguro(conn, actor, cita_id: int, modalidad: str, metodo: str, monto: int, clave: str) -> dict | None:
    """Dibuja el formulario y, al enviarlo, cobra. Devuelve el resultado de `pagos.pagar` o None si aún no se envió o hubo un error de datos."""
    with st.container(border=True):
        st.markdown(f"🔒 **Pago seguro con {pagos.METODOS[metodo]}** · {pagos.fmt(monto)}")
        st.warning("🧪 **SIMULACIÓN: no se cobra dinero real.** No escribas tu tarjeta ni tu Yape reales: usa los datos de prueba de abajo. Por seguridad, los campos se borran al enviar.")
        with st.form(f"form_pago_{clave}", clear_on_submit=True):
            if metodo == "yape":
                celular = st.text_input("Celular de tu Yape", max_chars=11, placeholder="9XXXXXXXX")
                codigo = st.text_input("Código de aprobación de Yape (6 dígitos)", max_chars=6, type="password")
                datos = {"celular": celular, "codigo": codigo}
            else:
                titular = st.text_input("Nombre en la tarjeta", max_chars=60)
                numero = st.text_input("Número de tarjeta", max_chars=23, placeholder="0000 0000 0000 0000")
                c1, c2 = st.columns(2)
                vence = c1.text_input("Vence (MM/AA)", max_chars=7, placeholder="12/30")
                cvv = c2.text_input("CVV", max_chars=4, type="password")
                datos = {"titular": titular, "numero": numero, "vence": vence, "cvv": cvv}
            enviar = st.form_submit_button(f"Pagar {pagos.fmt(monto)}")
        with st.expander("🧪 Datos de prueba (demostración)"):
            if metodo == "yape":
                st.write("Celular: `912345678` · Código: cualquier número de 6 dígitos (`000000` simula un rechazo).")
            else:
                for nombre, num in TARJETAS_DE_PRUEBA.items():
                    st.write(f"{nombre}: `{num}` · vence `12/30` · CVV `123`")
    if not enviar:
        return None
    try:
        return pagos.pagar(conn, actor, cita_id, modalidad, metodo, datos)
    except (ErrorValidacion, AccesoDenegado) as exc:
        st.error(str(exc))
        return None


def mostrar_resultado(conn, actor, res: dict) -> None:
    if res["aprobado"]:
        st.success(f"✅ Pago aprobado: {pagos.fmt(res['monto'])} con {res['detalle']}. Tu cita quedó confirmada. Comprobante {res['comprobante']}.")
        st.download_button("⬇️ Descargar comprobante", pagos.comprobante_texto(conn, actor, res["pago_id"]),
                           file_name=f"{res['comprobante']}.txt", key=f"desc_{res['pago_id']}")
    else:
        st.error(f"❌ Pago rechazado: {res['motivo']} Puedes intentar con otro método.")


def pagar_cita(conn, actor, cita_id: int, clave: str) -> None:
    """Pantalla completa para pagar una cita: modalidad -> método -> formulario seguro."""
    ya = st.session_state.get(f"pago_ok_{clave}")
    if ya:
        mostrar_resultado(conn, actor, ya)
        return
    op = pagos.opciones(conn, actor, cita_id)
    if not op["modalidades"]:
        st.info("Esta cita no tiene pagos pendientes. ✅")
        return
    st.markdown(f"**Total de la cita:** {pagos.fmt(op['total'])}" + (f" · ya pagaste {pagos.fmt(op['neto'])}" if op["neto"] else ""))
    if op["obligatorio"]:
        c = conn.execute("SELECT * FROM citas WHERE id=?", (cita_id,)).fetchone()
        from datetime import datetime
        r = riesgo.evaluar(conn, c["paciente_id"], datetime.strptime(c["inicio"], "%Y-%m-%d %H:%M:%S"), c["canal"], c["reprogramaciones"],
                           excluir_cita_id=cita_id)
        motivo = f" (influye: {', '.join(r['factores'])})" if r["factores"] else ""
        st.warning(f"Para confirmar esta cita se requiere un **adelanto de al menos {op['deposito_pct']} %**{motivo}.")
    nombres = {"adelanto": "Adelanto", "completo": "Pago completo", "saldo": "Saldo pendiente"}
    opciones = list(op["modalidades"])
    mod = st.radio("¿Cómo quieres pagar?", opciones, format_func=lambda k: f"{nombres[k]} · {pagos.fmt(op['modalidades'][k])}",
                   key=f"mod_{clave}", horizontal=True)
    metodo = st.radio("Método de pago", list(ETIQUETA_METODO), format_func=ETIQUETA_METODO.get, key=f"met_{clave}", horizontal=True)
    res = formulario_seguro(conn, actor, cita_id, mod, metodo, op["modalidades"][mod], clave)
    if res is not None:
        if res["aprobado"]:
            st.session_state[f"pago_ok_{clave}"] = res
        mostrar_resultado(conn, actor, res)
    if op["en_consultorio"]:
        if st.button("Prefiero pagar en el consultorio", key=f"consu_{clave}"):
            try:
                pagos.elegir_pago_en_consultorio(conn, actor, cita_id)
            except (ErrorValidacion, AccesoDenegado) as exc:
                st.error(str(exc))
            else:
                st.success("Listo. Tu cita queda pendiente de confirmación y pagarás en el consultorio.")
