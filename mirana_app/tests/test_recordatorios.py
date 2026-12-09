import unittest
from datetime import datetime

from modules import citas, recordatorios, servicios
from modules.permisos import AccesoDenegado
from tests.base import AHORA, BaseDB


class TestRecordatorios(BaseDB):
    def setUp(self):
        super().setUp()
        self.dia = self.proximo_dia_habil()
        self.cita = citas.reservar(self.conn, self.ana, self.ana["paciente_id"], self.serv, f"{self.dia} 09:00", ahora=AHORA)

    def test_normalizar_celular(self):
        n = recordatorios.normalizar_celular
        self.assertEqual(n("987 654 321"), "51987654321")
        self.assertEqual(n("+51 987654321"), "51987654321")
        self.assertEqual(n("51987654321"), "51987654321")
        for malo in ("", None, "12345", "887654321", "9876543210"):
            self.assertIsNone(n(malo), malo)

    def test_mensaje_no_revela_el_servicio(self):
        nombre_servicio = servicios.obtener(self.conn, self.serv)["nombre"]
        m = recordatorios.mensaje_recordatorio("Ana Prueba", datetime(2026, 12, 2, 9, 0))
        self.assertIn("Ana", m)
        self.assertIn("09:00", m)
        self.assertIn("miércoles 02/12", m)
        self.assertNotIn(nombre_servicio, m)

    def test_enlace_whatsapp(self):
        url = recordatorios.enlace_whatsapp("987654321", "Hola, ¿qué tal?")
        self.assertTrue(url.startswith("https://wa.me/51987654321?text="))
        self.assertNotIn(" ", url)
        self.assertIsNone(recordatorios.enlace_whatsapp("123", "x"))

    def test_lista_para_la_obstetra_y_permisos(self):
        lista = recordatorios.citas_para_recordar(self.conn, self.admin, self.dia, self.dia)
        self.assertEqual(len(lista), 1)
        self.assertIn("51987654321", lista[0]["enlace"])
        with self.assertRaises(AccesoDenegado):
            recordatorios.citas_para_recordar(self.conn, self.ana, self.dia, self.dia)

    def test_cita_cancelada_no_se_recuerda(self):
        citas.cancelar(self.conn, self.ana, self.cita, AHORA)
        self.assertEqual(recordatorios.citas_para_recordar(self.conn, self.admin, self.dia, self.dia), [])

    def test_ics_valido_y_en_utc(self):
        ics = recordatorios.generar_ics(self.conn, self.ana, self.cita, AHORA)
        self.assertTrue(ics.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertTrue(ics.endswith("END:VCALENDAR\r\n"))
        self.assertIn("DTSTART:" + self.dia.strftime("%Y%m%d") + "T140000Z", ics)  # 09:00 Lima = 14:00 UTC
        self.assertIn("UID:cita-%d@mirana.local" % self.cita, ics)
        self.assertIn("BEGIN:VALARM", ics)

    def test_ics_solo_para_la_duena_o_la_obstetra(self):
        with self.assertRaises(AccesoDenegado):
            recordatorios.generar_ics(self.conn, self.bea, self.cita, AHORA)
        self.assertIn("BEGIN:VEVENT", recordatorios.generar_ics(self.conn, self.admin, self.cita, AHORA))


if __name__ == "__main__":
    unittest.main()
