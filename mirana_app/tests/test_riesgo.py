"""Pruebas del modelo de riesgo de inasistencia (ML n.º 2) y de la política de depósito dinámico."""
import unittest
from datetime import datetime, timedelta
from unittest import mock

from config import settings
from modules import citas, riesgo
from tests.base import AHORA, BaseDB

BASE = {"dias_anticipacion": 7, "hora": 10.0, "dia_semana": 1, "citas_previas": 3, "inasistencias_previas": 0,
        "cancelaciones_tardias_previas": 0, "es_primera_cita": 0, "canal_asistente": 0, "reprogramaciones": 0}


class TestModeloRiesgo(unittest.TestCase):
    def test_modelo_entrenado_carga_y_da_probabilidad_valida(self):
        self.assertTrue(riesgo.disponible())
        p = riesgo.probabilidad(BASE)
        self.assertTrue(0 < p < 1)

    def test_mas_inasistencias_previas_suben_el_riesgo(self):
        bajo = riesgo.probabilidad(BASE)
        medio = riesgo.probabilidad({**BASE, "inasistencias_previas": 1})
        alto = riesgo.probabilidad({**BASE, "inasistencias_previas": 3})
        self.assertLess(bajo, medio)
        self.assertLess(medio, alto)

    def test_mas_anticipacion_y_reprogramaciones_suben_el_riesgo(self):
        self.assertLess(riesgo.probabilidad(BASE), riesgo.probabilidad({**BASE, "dias_anticipacion": 40}))
        self.assertLess(riesgo.probabilidad(BASE), riesgo.probabilidad({**BASE, "reprogramaciones": 3}))

    def test_politica_de_deposito_por_nivel(self):
        self.assertEqual(riesgo.politica(0.05), {"nivel": "bajo", "porcentaje": 0, "permite_pagar_en_consultorio": True})
        self.assertEqual(riesgo.politica(settings.UMBRAL_RIESGO_MEDIO)["porcentaje"], settings.DEPOSITO_RIESGO_MEDIO)
        self.assertEqual(riesgo.politica(settings.UMBRAL_RIESGO_ALTO)["porcentaje"], settings.DEPOSITO_RIESGO_ALTO)
        self.assertFalse(riesgo.politica(0.9)["permite_pagar_en_consultorio"])

    def test_no_usa_datos_sensibles_como_variables(self):
        prohibidas = {"edad", "servicio", "servicio_id", "embarazo", "nombre", "telefono", "correo", "salud", "diagnostico"}
        self.assertFalse(prohibidas & set(riesgo.FEATURES))

    def test_explica_los_factores_que_suben_el_riesgo(self):
        factores = riesgo.explicar({**BASE, "inasistencias_previas": 3, "es_primera_cita": 0})
        self.assertIn("hay inasistencias en tu historial", factores)
        self.assertLessEqual(len(factores), 3)
        self.assertEqual(riesgo.explicar({**BASE, "citas_previas": 8}), [])  # paciente cumplida: nada que explicar

    def test_sin_modelo_se_usa_la_formula_de_respaldo(self):
        try:
            with mock.patch.object(settings, "MODELO_INASISTENCIA_PATH", settings.BASE_DIR / "models" / "no_existe.joblib"):
                riesgo.recargar()
                self.assertFalse(riesgo.disponible())
                p = riesgo.probabilidad(BASE)
                self.assertTrue(0 < p < 1)
                self.assertLess(p, riesgo.probabilidad({**BASE, "inasistencias_previas": 2}))
                self.assertIsInstance(riesgo.explicar({**BASE, "inasistencias_previas": 2}), list)
        finally:
            riesgo.recargar()
        self.assertTrue(riesgo.disponible())

    def test_metricas_guardadas_son_coherentes_y_honestas(self):
        m = riesgo.metricas()
        self.assertIn("SINTÉTICO", m["datos"]["origen"])
        self.assertTrue(0.5 < m["prueba"]["roc_auc"] < 1)
        self.assertLess(m["prueba"]["brier"], m["prueba"]["brier_sin_modelo"])  # mejor que no tener modelo
        self.assertIn("edad", m["datos"]["variables_excluidas_a_proposito"])

    def test_generador_sintetico_es_reproducible_y_desbalanceado(self):
        from ml import inasistencia
        a, b = inasistencia.generar(1500, 7), inasistencia.generar(1500, 7)
        self.assertTrue(a.equals(b))
        self.assertTrue(0.08 < a["no_asistio"].mean() < 0.22)
        self.assertEqual(set(riesgo.FEATURES) - set(a.columns), set())


class TestRiesgoConBaseDeDatos(BaseDB):
    def reservar_y_cerrar(self, inicio, como):
        cid = citas.reservar(self.conn, self.ana, self.ana["paciente_id"], self.serv, inicio, ahora=AHORA)
        if como == "atendida":
            citas.confirmar(self.conn, self.admin, cid)
            citas.marcar_atendida(self.conn, self.admin, cid, "", datetime.strptime(inicio + ":00", "%Y-%m-%d %H:%M:%S") + timedelta(hours=1))
        elif como == "no_asistio":
            citas.marcar_no_asistio(self.conn, self.admin, cid, datetime.strptime(inicio + ":00", "%Y-%m-%d %H:%M:%S") + timedelta(hours=1))
        elif como == "cancelo_tarde":
            citas.cancelar(self.conn, self.ana, cid, datetime.strptime(inicio + ":00", "%Y-%m-%d %H:%M:%S") - timedelta(hours=2))
        return cid

    def test_las_variables_salen_del_historial_real(self):
        d = self.proximo_dia_habil(2)
        self.reservar_y_cerrar(f"{d} 09:00", "atendida")
        self.reservar_y_cerrar(f"{d} 10:00", "no_asistio")
        self.reservar_y_cerrar(f"{d} 11:00", "cancelo_tarde")
        f = riesgo.extraer_features(self.conn, self.ana["paciente_id"], datetime.strptime(f"{d} 15:00:00", "%Y-%m-%d %H:%M:%S"), "asistente", 1, AHORA)
        self.assertEqual((f["citas_previas"], f["inasistencias_previas"], f["cancelaciones_tardias_previas"]), (3, 1, 1))
        self.assertEqual((f["es_primera_cita"], f["canal_asistente"], f["reprogramaciones"]), (0, 1, 1))
        # una paciente sin historial es «primera cita»
        g = riesgo.extraer_features(self.conn, self.bea["paciente_id"], datetime.strptime(f"{d} 15:00:00", "%Y-%m-%d %H:%M:%S"), ahora=AHORA)
        self.assertEqual((g["citas_previas"], g["es_primera_cita"]), (0, 1))

    def test_el_horario_retenido_sin_pagar_no_cuenta_como_historial(self):
        d = self.proximo_dia_habil(2)
        cid = citas.reservar(self.conn, self.ana, self.ana["paciente_id"], self.serv, f"{d} 09:00", ahora=AHORA, con_retencion=True)
        from modules import agenda
        agenda.liberar_retenciones_vencidas(self.conn, AHORA + timedelta(minutes=30))
        f = riesgo.extraer_features(self.conn, self.ana["paciente_id"], datetime.strptime(f"{d} 15:00:00", "%Y-%m-%d %H:%M:%S"), ahora=AHORA)
        self.assertEqual(f["citas_previas"], 0)
        self.assertEqual(self.conn.execute("SELECT estado FROM citas WHERE id=?", (cid,)).fetchone()[0], "cancelada")

    def test_reservar_guarda_riesgo_y_deposito_en_la_cita(self):
        d = self.proximo_dia_habil(2)
        self.reservar_y_cerrar(f"{d} 09:00", "no_asistio")
        self.reservar_y_cerrar(f"{d} 10:00", "no_asistio")
        cid = citas.reservar(self.conn, self.ana, self.ana["paciente_id"], self.serv, f"{d} 11:00", ahora=AHORA)
        c = self.conn.execute("SELECT riesgo_inasistencia, deposito_pct FROM citas WHERE id=?", (cid,)).fetchone()
        self.assertGreaterEqual(c["riesgo_inasistencia"], settings.UMBRAL_RIESGO_MEDIO)
        self.assertGreaterEqual(c["deposito_pct"], settings.DEPOSITO_RIESGO_MEDIO)
        # la obstetra agenda sin exigir adelanto
        cid2 = citas.reservar(self.conn, self.admin, self.ana["paciente_id"], self.serv, f"{d} 12:00", ahora=AHORA)
        self.assertEqual(self.conn.execute("SELECT deposito_pct FROM citas WHERE id=?", (cid2,)).fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
