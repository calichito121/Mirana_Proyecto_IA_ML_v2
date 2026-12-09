import unittest

from PIL import Image

from config import settings
from ui import portada


class TestFotoObstetra(unittest.TestCase):
    def test_archivos_y_transparencia(self):
        base = settings.BASE_DIR / "assets"
        for nombre, lado in (("obstetra_800.png", 800), ("obstetra_400.webp", 400), ("obstetra_160.webp", 160)):
            with Image.open(base / nombre) as im:
                self.assertEqual(im.size, (lado, lado), nombre)
                self.assertEqual(im.convert("RGBA").getpixel((0, 0))[3], 0, "las esquinas deben ser transparentes")
                self.assertGreater(im.convert("RGBA").getpixel((lado // 2, lado // 2))[3], 200)

    def test_la_portada_incluye_la_foto_solo_si_existe(self):
        con = portada.cabecera_y_hero("LOGO", "FOTO") + portada.resto([], [], [], "LOGO", "FOTO")
        self.assertIn("data:image/webp;base64,FOTO", con)
        self.assertIn("fl-perfil", con)
        self.assertIn("fl-retrato", con)
        sin = portada.cabecera_y_hero("LOGO") + portada.resto([], [], [], "LOGO")
        self.assertNotIn("fl-retrato", sin)
        self.assertNotIn("\n", con.split("</style>")[-1])


if __name__ == "__main__":
    unittest.main()
