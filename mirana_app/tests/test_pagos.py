"""Pruebas del módulo de pagos: pasarela simulada, adelanto / pago completo / saldo, reembolsos, retención de horario y seguridad."""
import sqlite3
import unittest
from datetime import datetime, timedelta
from unittest import mock

from database import db
from modules import agenda, citas, pagos, pasarela, riesgo
from modules.permisos import AccesoDenegado
from modules.seguridad import ErrorValidacion
from tests.base import AHORA, BaseDB

VISA = {"titular": "ANA PRUEBA", "numero": "4111 1111 1111 1111", "vence": "12/30", "cvv": "123"}
YAPE = {"celular": "912345678", "codigo": "123456"}


class TestPasarela(unittest.TestCase):
    def test_luhn_y_marcas(self):
        self.assertTrue(pasarela.luhn_valido("4111 1111 1111 1111"))
        self.assertTrue(pasarela.luhn_valido("5555-5555-5555-4444"))
        self.assertFalse(pasarela.luhn_valido("4111 1111 1111 1112"))
        self.assertFalse(pasarela.luhn_valido("1234"))
        self.assertEqual(pasarela.marca_tarjeta("4111111111111111"), "Visa")
        self.assertEqual(pasarela.marca_tarjeta("5555555555554444"), "Mastercard")
        self.assertEqual(pasarela.marca_tarjeta("378282246310005"), "American Express")

    def test_vencimiento(self):
        self.assertEqual(pasarela.validar_vencimiento("12/30", AHORA), (12, 2030))
        with self.assertRaises(ErrorValidacion):
            pasarela.validar_vencimiento("11/26", AHORA)  # venció el mes pasado
        with self.assertRaises(ErrorValidacion):
            pasarela.validar_vencimiento("13/30", AHORA)
        with self.assertRaises(ErrorValidacion):
            pasarela.validar_vencimiento("1230", AHORA)

    def test_detecta_y_oculta_tarjetas_en_texto(self):
        self.assertTrue(pasarela.parece_numero_de_tarjeta("mi tarjeta es 4111 1111 1111 1111 gracias"))
        self.assertTrue(pasarela.parece_numero_de_tarjeta("4111-1111-1111-1111"))
        self.assertFalse(pasarela.parece_numero_de_tarjeta("mi celular es 987654321"))
        self.assertFalse(pasarela.parece_numero_de_tarjeta("mi dni es 12345678"))
        self.assertNotIn("4111", pasarela.ocultar_tarjetas("paga con 4111 1111 1111 1111 por favor"))
        self.assertIn("[tarjeta oculta]", pasarela.ocultar_tarjetas("paga con 4111 1111 1111 1111 por favor"))

    def test_cobros_de_demostracion(self):
        g = pasarela.PasarelaSimulada()
        ok = g.cobrar_tarjeta("4111111111111111", "12/30", "123", "Ana", 2400, "credito", AHORA)
        self.assertTrue(ok.aprobado)
        self.assertEqual(ok.detalle, "Visa crédito ****1111")
        self.assertFalse(g.cobrar_tarjeta("4000000000000002", "12/30", "123", "Ana", 2400, "debito", AHORA).aprobado)
        self.assertTrue(g.cobrar_yape("912345678", "123456", 2400).aprobado)
        self.assertFalse(g.cobrar_yape("912345678", "000000", 2400).aprobado)
        with self.assertRaises(ErrorValidacion):
            g.cobrar_yape("812345678", "123456", 2400)  # no empieza con 9
        with self.assertRaises(ErrorValidacion):
            g.cobrar_tarjeta("4111111111111111", "12/30", "12", "Ana", 2400, "credito", AHORA)  # CVV corto


class BasePagos(BaseDB):
    def setUp(self):
        super().setUp()
        self.dia = self.proximo_dia_habil(5)  # con más de 24 h de anticipación
        self.inicio = f"{self.dia} 10:00"

    def reservar(self, actor=None, con_retencion=True, inicio=None):
        actor = actor or self.ana
        return citas.reservar(self.conn, actor, actor["paciente_id"], self.serv, inicio or self.inicio, canal="web", ahora=AHORA,
                              con_retencion=con_retencion)

    def pagar(self, cid, modalidad="adelanto", metodo="tarjeta_credito", datos=None, actor=None, ahora=AHORA):
        return pagos.pagar(self.conn, actor or self.ana, cid, modalidad, metodo, datos or (YAPE if metodo == "yape" else VISA), ahora)


class TestCobro(BasePagos):
    def test_la_cita_copia_el_precio_del_servicio(self):
        cid = self.reservar()
        precio = self.conn.execute("SELECT precio_centimos FROM servicios WHERE id=?", (self.serv,)).fetchone()[0]
        self.assertGreater(precio, 0)
        self.assertEqual(pagos.totales(self.conn, cid)["total"], precio)

    def test_adelanto_confirma_la_cita_y_deja_saldo(self):
        cid = self.reservar()
        with mock.patch.object(riesgo, "probabilidad", return_value=0.05):
            cid = self.reservar(inicio=f"{self.dia} 11:00")
        op = pagos.opciones(self.conn, self.ana, cid)
        total = op["total"]
        self.assertEqual(op["modalidades"]["adelanto"], round(total * 0.30))
        self.assertEqual(op["modalidades"]["completo"], total)
        r = self.pagar(cid, "adelanto")
        self.assertTrue(r["aprobado"])
        self.assertEqual(r["cita_estado"], "confirmada")
        self.assertEqual(r["saldo"], total - round(total * 0.30))
        self.assertEqual(pagos.estado_pago(pagos.totales(self.conn, cid)), "adelanto")
        self.assertIsNone(self.conn.execute("SELECT retencion_hasta FROM citas WHERE id=?", (cid,)).fetchone()[0])

    def test_adelanto_y_luego_saldo_con_yape(self):
        cid = self.reservar()
        self.pagar(cid, "adelanto", "tarjeta_debito")
        self.assertEqual(list(pagos.opciones(self.conn, self.ana, cid)["modalidades"]), ["saldo"])
        r = self.pagar(cid, "saldo", "yape")
        self.assertTrue(r["aprobado"])
        self.assertEqual(r["saldo"], 0)
        self.assertEqual(pagos.estado_pago(pagos.totales(self.conn, cid)), "pagado")
        self.assertEqual(pagos.opciones(self.conn, self.ana, cid)["modalidades"], {})

    def test_pago_completo_con_yape(self):
        cid = self.reservar()
        r = self.pagar(cid, "completo", "yape")
        self.assertEqual((r["aprobado"], r["concepto"], r["saldo"]), (True, "pago_completo", 0))
        self.assertEqual(self.conn.execute("SELECT estado FROM citas WHERE id=?", (cid,)).fetchone()[0], "confirmada")

    def test_no_se_puede_pagar_dos_veces_el_adelanto_ni_el_saldo_sin_adelanto(self):
        cid = self.reservar()
        with self.assertRaises(ErrorValidacion):
            self.pagar(cid, "saldo")  # no hay adelanto previo
        self.pagar(cid, "adelanto")
        with self.assertRaises(ErrorValidacion):
            self.pagar(cid, "adelanto")
        with self.assertRaises(ErrorValidacion):
            self.pagar(cid, "completo")

    def test_pago_rechazado_no_confirma_ni_cambia_el_saldo(self):
        cid = self.reservar()
        r = self.pagar(cid, "adelanto", datos={**VISA, "numero": "4000 0000 0000 0002"})
        self.assertFalse(r["aprobado"])
        self.assertIn("insuficientes", r["motivo"])
        self.assertEqual(pagos.totales(self.conn, cid)["pagado"], 0)
        self.assertEqual(self.conn.execute("SELECT estado FROM citas WHERE id=?", (cid,)).fetchone()[0], "pendiente")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM pagos WHERE estado='rechazado'").fetchone()[0], 1)

    def test_datos_invalidos_no_registran_nada(self):
        cid = self.reservar()
        for malos in ({**VISA, "numero": "4111 1111 1111 1112"}, {**VISA, "vence": "01/20"}, {**VISA, "cvv": "1"}, {**VISA, "titular": ""}):
            with self.assertRaises(ErrorValidacion):
                self.pagar(cid, "adelanto", datos=malos)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM pagos").fetchone()[0], 0)

    def test_tras_demasiados_rechazos_se_bloquea_el_cobro(self):
        cid = self.reservar()
        for _ in range(pagos.MAX_RECHAZOS_30_MIN):
            self.pagar(cid, "adelanto", datos={**VISA, "numero": "4000 0000 0000 0002"})
        with self.assertRaises(ErrorValidacion):
            self.pagar(cid, "adelanto")

    def test_no_se_guardan_datos_sensibles(self):
        cid = self.reservar()
        self.pagar(cid, "adelanto")
        cid2 = self.reservar(inicio=f"{self.dia} 12:00")
        self.pagar(cid2, "adelanto", "yape", {"celular": "933221100", "codigo": "246813"})
        fabrica, self.conn.row_factory = self.conn.row_factory, None
        try:
            volcado = "\n".join(self.conn.iterdump())
        finally:
            self.conn.row_factory = fabrica
        for secreto in ("4111111111111111", "4111 1111 1111 1111", "246813", "933221100"):
            self.assertNotIn(secreto, volcado)
        detalles = {r[0] for r in self.conn.execute("SELECT detalle FROM pagos")}
        self.assertEqual(detalles, {"Visa crédito ****1111", "Yape ******100"})

    def test_permisos(self):
        cid = self.reservar()
        with self.assertRaises(AccesoDenegado):
            self.pagar(cid, "adelanto", actor=self.bea)
        with self.assertRaises(AccesoDenegado):
            pagos.opciones(self.conn, self.bea, cid)
        with self.assertRaises(AccesoDenegado):
            pagos.registrar_en_consultorio(self.conn, self.ana, cid, 1000)
        with self.assertRaises(AccesoDenegado):
            pagos.indicadores(self.conn, self.ana, AHORA.date(), AHORA.date())
        self.pagar(cid, "adelanto")
        pid = self.conn.execute("SELECT id FROM pagos").fetchone()[0]
        with self.assertRaises(AccesoDenegado):
            pagos.comprobante_texto(self.conn, self.bea, pid)
        self.assertIn("MIR-", pagos.comprobante_texto(self.conn, self.ana, pid))

    def test_la_obstetra_registra_pago_en_el_consultorio(self):
        cid = self.reservar()
        self.pagar(cid, "adelanto")
        saldo = pagos.totales(self.conn, cid)["saldo"]
        with self.assertRaises(ErrorValidacion):
            pagos.registrar_en_consultorio(self.conn, self.admin, cid, saldo + 1)  # más que el saldo
        r = pagos.registrar_en_consultorio(self.conn, self.admin, cid, saldo, ahora=AHORA)
        self.assertEqual(r["saldo"], 0)


class TestRetencionYReembolso(BasePagos):
    def test_horario_retenido_se_libera_si_no_se_paga(self):
        cid = self.reservar()
        hora = "10:00"
        self.assertNotIn(hora, agenda.horarios_libres(self.conn, self.dia, ahora=AHORA))
        tarde = AHORA + timedelta(minutes=16)
        self.assertIn(hora, agenda.horarios_libres(self.conn, self.dia, ahora=tarde))
        self.assertEqual(self.conn.execute("SELECT estado FROM citas WHERE id=?", (cid,)).fetchone()[0], "cancelada")
        with self.assertRaises(ErrorValidacion):
            self.pagar(cid, "adelanto", ahora=tarde)

    def test_el_pago_a_tiempo_evita_que_se_libere(self):
        cid = self.reservar()
        self.pagar(cid, "adelanto", ahora=AHORA + timedelta(minutes=5))
        agenda.horarios_libres(self.conn, self.dia, ahora=AHORA + timedelta(hours=1))
        self.assertEqual(self.conn.execute("SELECT estado FROM citas WHERE id=?", (cid,)).fetchone()[0], "confirmada")

    def test_reembolso_total_si_cancela_con_24_horas_o_mas(self):
        cid = self.reservar()
        self.pagar(cid, "completo")
        total = pagos.totales(self.conn, cid)["total"]
        d = citas.cancelar(self.conn, self.ana, cid, AHORA)
        self.assertEqual((d["reembolsado"], d["retenido"]), (total, 0))
        self.assertEqual(pagos.totales(self.conn, cid)["neto"], 0)
        self.assertEqual(pagos.estado_pago(pagos.totales(self.conn, cid)), "reembolsado")

    def test_adelanto_retenido_si_cancela_con_menos_de_24_horas(self):
        cid = self.reservar()
        self.pagar(cid, "adelanto")
        adelanto = pagos.totales(self.conn, cid)["neto"]
        d = citas.cancelar(self.conn, self.ana, cid, datetime.strptime(self.inicio + ":00", "%Y-%m-%d %H:%M:%S") - timedelta(hours=3))
        self.assertEqual((d["reembolsado"], d["retenido"]), (0, adelanto))
        self.assertEqual(pagos.totales(self.conn, cid)["neto"], adelanto)

    def test_si_cancela_el_consultorio_siempre_hay_reembolso_total(self):
        cid = self.reservar()
        self.pagar(cid, "adelanto")
        adelanto = pagos.totales(self.conn, cid)["neto"]
        d = citas.cancelar(self.conn, self.admin, cid, datetime.strptime(self.inicio + ":00", "%Y-%m-%d %H:%M:%S") - timedelta(hours=1))
        self.assertEqual(d["reembolsado"], adelanto)

    def test_reprogramar_mantiene_el_pago_y_la_confirmacion(self):
        cid = self.reservar()
        self.pagar(cid, "adelanto")
        citas.reprogramar(self.conn, self.ana, cid, f"{self.dia} 11:30", AHORA)
        self.assertEqual(self.conn.execute("SELECT estado FROM citas WHERE id=?", (cid,)).fetchone()[0], "confirmada")
        self.assertGreater(pagos.totales(self.conn, cid)["neto"], 0)

    def test_pagar_en_consultorio_solo_con_riesgo_bajo(self):
        with mock.patch.object(riesgo, "probabilidad", return_value=0.60):
            cid = self.reservar()
        op = pagos.opciones(self.conn, self.ana, cid)
        self.assertEqual((op["deposito_pct"], op["en_consultorio"], op["obligatorio"]), (50, False, True))
        self.assertEqual(op["modalidades"]["adelanto"], round(op["total"] * 0.5))
        with self.assertRaises(ErrorValidacion):
            pagos.elegir_pago_en_consultorio(self.conn, self.ana, cid, AHORA)
        with mock.patch.object(riesgo, "probabilidad", return_value=0.05):
            cid2 = self.reservar(inicio=f"{self.dia} 12:00")
        self.assertTrue(pagos.opciones(self.conn, self.ana, cid2)["en_consultorio"])
        pagos.elegir_pago_en_consultorio(self.conn, self.ana, cid2, AHORA)
        agenda.horarios_libres(self.conn, self.dia, ahora=AHORA + timedelta(hours=1))
        self.assertEqual(self.conn.execute("SELECT estado FROM citas WHERE id=?", (cid2,)).fetchone()[0], "pendiente")


class TestInasistenciaEIndicadores(BasePagos):
    def test_no_asistio_retiene_el_adelanto_y_sube_el_riesgo_futuro(self):
        cid = self.reservar()
        self.pagar(cid, "adelanto")
        adelanto = pagos.totales(self.conn, cid)["neto"]
        despues = datetime.strptime(self.inicio + ":00", "%Y-%m-%d %H:%M:%S") + timedelta(hours=1)
        with self.assertRaises(ErrorValidacion):
            citas.marcar_no_asistio(self.conn, self.admin, cid, AHORA)  # todavía no ocurrió
        self.assertEqual(citas.marcar_no_asistio(self.conn, self.admin, cid, despues)["retenido"], adelanto)
        f = riesgo.extraer_features(self.conn, self.ana["paciente_id"], datetime.strptime(f"{self.dia} 15:00:00", "%Y-%m-%d %H:%M:%S"), ahora=AHORA)
        self.assertEqual(f["inasistencias_previas"], 1)
        self.assertEqual(f["es_primera_cita"], 0)
        with self.assertRaises(AccesoDenegado):
            citas.marcar_no_asistio(self.conn, self.ana, cid, despues)

    def test_indicadores_de_ingresos(self):
        a = self.reservar()
        self.pagar(a, "completo", "yape")
        b = self.reservar(inicio=f"{self.dia} 11:00")
        self.pagar(b, "adelanto", "tarjeta_credito")
        self.pagar(self.reservar(inicio=f"{self.dia} 12:00"), "adelanto", datos={**VISA, "numero": "4000 0000 0000 0002"})
        citas.cancelar(self.conn, self.ana, b, AHORA)
        ind = pagos.indicadores(self.conn, self.admin, AHORA.date(), AHORA.date(), AHORA)
        self.assertEqual(ind["pagos_aprobados"], 2)
        self.assertEqual(ind["pagos_rechazados"], 1)
        self.assertGreater(ind["reembolsado"], 0)
        self.assertEqual(ind["neto"], ind["cobrado"] - ind["reembolsado"])
        self.assertEqual(set(ind["por_metodo"]), {"yape", "tarjeta_credito"})


class TestMigracion(unittest.TestCase):
    def test_base_anterior_a_los_pagos_se_migra_sin_perder_datos(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript("""
            CREATE TABLE servicios (id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL UNIQUE, descripcion TEXT NOT NULL,
                duracion_min INTEGER NOT NULL, preparacion TEXT NOT NULL DEFAULT '', palabras_clave TEXT NOT NULL DEFAULT '',
                activo INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE citas (id INTEGER PRIMARY KEY AUTOINCREMENT, paciente_id INTEGER NOT NULL, servicio_id INTEGER NOT NULL,
                inicio TEXT NOT NULL, fin TEXT NOT NULL, estado TEXT NOT NULL, motivo TEXT NOT NULL DEFAULT '', canal TEXT NOT NULL DEFAULT 'web',
                nota_admin TEXT NOT NULL DEFAULT '', reprogramaciones INTEGER NOT NULL DEFAULT 0, creado_en TEXT NOT NULL, actualizado_en TEXT NOT NULL);
            INSERT INTO servicios(nombre, descripcion, duracion_min) VALUES ('Atención del embarazo (control prenatal)', 'x', 30);
            INSERT INTO citas(paciente_id, servicio_id, inicio, fin, estado, creado_en, actualizado_en)
                VALUES (1, 1, '2026-12-10 10:00:00', '2026-12-10 10:30:00', 'pendiente', 'a', 'a');
        """)
        db.inicializar(conn)
        db.inicializar(conn)  # idempotente
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(citas)")}
        self.assertTrue({"precio_centimos", "deposito_pct", "riesgo_inasistencia", "retencion_hasta", "asistencia"} <= cols)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM citas").fetchone()[0], 1)
        self.assertEqual(conn.execute("SELECT precio_centimos FROM servicios WHERE id=1").fetchone()[0], 8000)
        self.assertIsNotNone(conn.execute("SELECT 1 FROM reglas_intencion WHERE intencion='pagar_cita'").fetchone())


if __name__ == "__main__":
    unittest.main()
