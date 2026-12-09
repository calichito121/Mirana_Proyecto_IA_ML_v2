"""Pruebas de miraIA: identidad, conversación de pago de punta a punta, protección de tarjetas y reembolsos dentro del chat."""
from datetime import datetime
from unittest import mock

from modules import alertas, citas, pagos, riesgo
from modules.asistente import motor
from tests.test_asistente import BaseAsistente
from tests.base import AHORA

VISA = {"titular": "ANA PRUEBA", "numero": "4111 1111 1111 1111", "vence": "12/30", "cvv": "123"}


class BaseMiraIA(BaseAsistente):
    def setUp(self):
        super().setUp()
        self.dia = self.proximo_dia_habil(5)

    def reservar_por_chat(self):
        f = self.dia
        for m in ["quiero una cita", "1", f"{f.day}/{f.month}", "1"]:
            self.di(m)
        return self.di("sí")


class TestIdentidad(BaseMiraIA):
    def test_se_presenta_como_miraIA(self):
        self.assertEqual(motor.NOMBRE, "miraIA")
        r = self.di("hola")
        self.assertIn("miraIA", r["texto"])
        self.assertIn("Ana", r["texto"])
        self.assertIn("Yape", r["texto"])

    def test_responde_precios_y_medios_de_pago(self):
        r = self.di("¿qué métodos de pago aceptan?")
        self.assertIn("Yape", r["texto"])
        self.assertIn("débito", r["texto"])
        self.assertIn("S/", r["texto"])
        self.assertIn("24 horas", r["texto"])  # política de cancelación

    def test_un_visitante_no_puede_pagar(self):
        bot = motor.Asistente(self.conn, None, ahora_fn=lambda: AHORA)
        r, _ = bot.responder("quiero pagar mi cita", motor.estado_inicial())
        self.assertIn("inicies sesión", r["texto"].lower())


class TestConversacionDePago(BaseMiraIA):
    def test_reserva_y_pago_del_adelanto_con_tarjeta(self):
        with mock.patch.object(riesgo, "probabilidad", return_value=0.05):
            r = self.reservar_por_chat()
        self.assertEqual(r["estado"], "PAGO")
        self.assertIn("retenido", r["texto"])
        self.assertIn("Adelanto", r["texto"])
        self.assertIn("Pagar en el consultorio", r["texto"])  # riesgo bajo: se permite
        r = self.di("1")  # adelanto
        self.assertIn("¿Con qué método?", r["texto"])
        r = self.di("2")  # tarjeta de crédito
        self.assertEqual(r["tipo"], "pago")
        pend = self.estado["pago_pendiente"]
        self.assertEqual((pend["modalidad"], pend["metodo"]), ("adelanto", "tarjeta_credito"))
        self.assertIn("No escribas tu tarjeta", r["texto"])
        res = pagos.pagar(self.conn, self.ana, pend["cita_id"], pend["modalidad"], pend["metodo"], VISA, AHORA)
        resp, self.estado = self.bot_ana.pago_completado(self.estado, res)
        self.assertIn("Pago aprobado", resp["texto"])
        self.assertIn(res["comprobante"], resp["texto"])
        self.assertIsNone(self.estado.get("pago_pendiente"))
        self.assertIsNone(self.estado["flujo"])
        self.assertEqual(self.conn.execute("SELECT estado FROM citas WHERE id=?", (pend["cita_id"],)).fetchone()[0], "confirmada")

    def test_pago_rechazado_ofrece_otro_metodo(self):
        self.reservar_por_chat()
        self.di("2")  # pago completo (riesgo por defecto: sin consultorio u opciones según el modelo)
        r = self.di("1")  # yape
        pend = self.estado["pago_pendiente"]
        res = pagos.pagar(self.conn, self.ana, pend["cita_id"], pend["modalidad"], pend["metodo"], {"celular": "912345678", "codigo": "000000"}, AHORA)
        self.assertFalse(res["aprobado"])
        resp, self.estado = self.bot_ana.pago_completado(self.estado, res)
        self.assertIn("No pude procesar el pago", resp["texto"])
        self.assertIn("¿Con qué método?", resp["texto"])
        self.assertNotIn("pago_pendiente", self.estado)

    def test_pagar_en_el_consultorio_solo_con_riesgo_bajo(self):
        with mock.patch.object(riesgo, "probabilidad", return_value=0.05):
            self.reservar_por_chat()
        r = self.di("3")
        self.assertIn("pagarás en el consultorio", r["texto"])
        cid = self.conn.execute("SELECT id FROM citas").fetchone()[0]
        self.assertIsNone(self.conn.execute("SELECT retencion_hasta FROM citas WHERE id=?", (cid,)).fetchone()[0])

    def test_con_riesgo_alto_el_adelanto_es_obligatorio_y_se_explica(self):
        with mock.patch.object(riesgo, "probabilidad", return_value=0.65):
            r = self.reservar_por_chat()
        self.assertIn("adelanto de al menos 50 %", r["texto"])
        self.assertNotIn("Pagar en el consultorio", r["texto"])

    def test_quiero_pagar_retoma_el_saldo_pendiente(self):
        self.reservar_por_chat()
        cid = self.conn.execute("SELECT id FROM citas").fetchone()[0]
        pagos.pagar(self.conn, self.ana, cid, "adelanto", "tarjeta_debito", VISA, AHORA)
        self.estado = motor.estado_inicial()
        r = self.di("quiero pagar el saldo con yape")
        # una sola cita y una sola modalidad (saldo): pasa directo al formulario seguro
        self.assertEqual(r["tipo"], "pago")
        self.assertEqual(self.estado["pago_pendiente"]["modalidad"], "saldo")
        self.assertEqual(self.estado["pago_pendiente"]["metodo"], "yape")

    def test_salir_cancela_el_pago_y_limpia_el_estado(self):
        self.reservar_por_chat()
        self.di("2")
        self.di("1")
        self.assertIn("pago_pendiente", self.estado)
        self.di("salir")
        self.assertNotIn("pago_pendiente", self.estado)
        self.assertIsNone(self.estado["flujo"])

    def test_mis_citas_y_mis_pagos_muestran_el_estado_del_dinero(self):
        self.reservar_por_chat()
        cid = self.conn.execute("SELECT id FROM citas").fetchone()[0]
        self.estado = motor.estado_inicial()
        self.assertIn("pendiente de pago", self.di("mis citas")["texto"])
        pagos.pagar(self.conn, self.ana, cid, "adelanto", "yape", {"celular": "912345678", "codigo": "123456"}, AHORA)
        self.assertIn("adelanto", self.di("mis citas")["texto"])
        r = self.di("mis pagos")
        self.assertIn("Yape", r["texto"])
        self.assertIn("MIR-", r["texto"])
        self.assertIn("pago pendiente", r["texto"])

    def test_cancelar_por_chat_explica_y_aplica_el_reembolso(self):
        self.reservar_por_chat()
        cid = self.conn.execute("SELECT id FROM citas").fetchone()[0]
        pagos.pagar(self.conn, self.ana, cid, "completo", "tarjeta_credito", VISA, AHORA)
        self.estado = motor.estado_inicial()
        r = self.di("quiero cancelar mi cita")
        self.assertIn("te devuelvo", r["texto"])
        r = self.di("sí")
        self.assertIn("Te devolveré", r["texto"])
        self.assertEqual(pagos.totales(self.conn, cid)["neto"], 0)

    def test_reprogramar_por_chat_mantiene_el_pago(self):
        self.reservar_por_chat()
        cid = self.conn.execute("SELECT id FROM citas").fetchone()[0]
        pagos.pagar(self.conn, self.ana, cid, "adelanto", "tarjeta_credito", VISA, AHORA)
        self.estado = motor.estado_inicial()
        f = self.proximo_dia_habil(6)
        self.di("quiero reprogramar mi cita")
        self.di(f"{f.day}/{f.month}")
        self.di("1")
        r = self.di("sí")
        self.assertIn("Tu pago se mantiene", r["texto"])


class TestProteccionDeTarjetas(BaseMiraIA):
    def test_si_escribe_su_tarjeta_en_el_chat_no_se_guarda_ni_se_procesa(self):
        r = self.di("mi tarjeta es 4111 1111 1111 1111, cóbrame ahí")
        self.assertEqual(r["tipo"], "seguridad")
        self.assertIn("no lo guardo", r["texto"])
        self.assertEqual(alertas.listar(self.conn, self.admin), [])
        fabrica, self.conn.row_factory = self.conn.row_factory, None
        try:
            self.assertNotIn("4111", "\n".join(self.conn.iterdump()))
        finally:
            self.conn.row_factory = fabrica

    def test_la_proteccion_actua_incluso_dentro_de_un_flujo_de_pago(self):
        self.reservar_por_chat()
        self.di("2")
        self.di("2")
        r = self.di("4111111111111111")
        self.assertEqual(r["tipo"], "seguridad")
        self.assertIn("pago_pendiente", self.estado)  # el formulario seguro sigue disponible

    def test_un_celular_o_dni_no_se_confunden_con_tarjeta(self):
        r = self.di("mi celular es 987654321 y mi dni 12345678, quiero una cita")
        self.assertNotEqual(r["tipo"], "seguridad")
