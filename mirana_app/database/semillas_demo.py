"""Carga datos SINTÉTICOS de demostración (pacientes y citas inventadas, claramente marcados como prueba).

Uso:  python -m database.semillas_demo        (requiere haber creado la cuenta de administradora)
Crea además una cuenta de paciente de demostración con una contraseña ALEATORIA que se muestra una sola vez.
"""
import random
import secrets
from datetime import timedelta

from config import settings
from database import db
from modules import agenda, auth, citas, pacientes, pagos, servicios

NOMBRES = ["Lucía Demo Ramos", "Carmen Demo Quispe", "Rosa Demo Flores", "Elena Demo Vargas", "Sofía Demo Castillo",
           "Marta Demo Rojas", "Julia Demo Mendoza", "Paola Demo Salazar"]


def main() -> None:
    conn = db.conectar()
    db.inicializar(conn)
    fila = conn.execute("SELECT * FROM usuarios WHERE rol='administrador' ORDER BY id LIMIT 1").fetchone()
    if not fila:
        print("Primero crea la administradora: python -m database.crear_admin")
        return
    admin = {"id": fila["id"], "rol": "administrador", "nombre": fila["nombre"], "paciente_id": None}
    if conn.execute("SELECT COUNT(*) FROM pacientes WHERE es_sintetico=1").fetchone()[0]:
        print("Ya hay datos de demostración. No se cargó nada nuevo.")
        return
    rng = random.Random(2026)
    ahora = settings.ahora_lima()
    servs = servicios.listar(conn)
    ids = []
    for i, nombre in enumerate(NOMBRES):
        ids.append(pacientes.crear(conn, admin, nombre, f"9{rng.randrange(10**7, 10**8)}", "", True))
    n = 0
    for dia in range(1, 15):
        fecha = ahora.date() + timedelta(days=dia)
        libres = agenda.horarios_libres(conn, fecha, 30, ahora)
        for hora in rng.sample(libres, min(len(libres), rng.randint(0, 3))):
            try:
                cid = citas.reservar(conn, admin, rng.choice(ids), rng.choice(servs)["id"], f"{fecha} {hora}", "Cita de demostración", "administracion", ahora)
                if rng.random() < 0.5:
                    conn.execute("UPDATE citas SET estado='pendiente' WHERE id=?", (cid,))
                n += 1
            except Exception:  # noqa: BLE001 - es solo carga de demostración
                pass
    # Historial pasado SINTÉTICO (atendidas e inasistencias) y pagos de demostración: así el panel de ingresos y el modelo de riesgo no aparecen vacíos.
    hist = 0
    for k, (dias_atras, pac) in enumerate((d, ids[i % len(ids)]) for i, d in enumerate(range(3, 40, 3))):
        fecha = ahora.date() - timedelta(days=dias_atras)
        if fecha.weekday() > 4:
            continue
        hora = f"{9 + (k % 4)}:{'00' if k % 2 == 0 else '30'}".rjust(5, "0")
        try:
            cid = citas.reservar(conn, admin, pac, rng.choice(servs)["id"], f"{fecha} {hora}", "Historial de demostración", "administracion",
                                 ahora=ahora - timedelta(days=dias_atras + 5))
            fin_cita = ahora - timedelta(days=dias_atras) + timedelta(hours=3)
            if k % 4 == 1:  # algunas inasistencias, para que el modelo de riesgo tenga qué mostrar
                citas.marcar_no_asistio(conn, admin, cid, fin_cita)
            else:
                citas.marcar_atendida(conn, admin, cid, "", fin_cita)
            hist += 1
        except Exception:  # noqa: BLE001 - es solo carga de demostración
            pass
    for f in conn.execute("SELECT id FROM citas WHERE estado='confirmada' AND inicio>?", (ahora.strftime("%Y-%m-%d %H:%M:%S"),)).fetchall():
        if rng.random() < 0.6:
            t = pagos.totales(conn, f["id"])
            monto = t["total"] if rng.random() < 0.4 else round(t["total"] * 0.3)
            if monto > 0:
                pagos.registrar_en_consultorio(conn, admin, f["id"], monto, rng.choice(["yape", "tarjeta_credito", "tarjeta_debito", "efectivo_consultorio"]), ahora)
    clave = secrets.token_urlsafe(9) + "a1"
    auth.registrar_paciente(conn, "Paciente Demo Sintética", "paciente.demo@ejemplo.test", "900000000", clave, True, ahora)
    conn.execute("UPDATE pacientes SET es_sintetico=1 WHERE usuario_id=(SELECT id FROM usuarios WHERE correo='paciente.demo@ejemplo.test')")
    print(f"Se cargaron {len(ids) + 1} pacientes, {n} citas futuras, {hist} citas pasadas y pagos de demostración (todo sintético).")
    print("Cuenta de paciente de demostración (anótala ahora, no se vuelve a mostrar):")
    print("  correo: paciente.demo@ejemplo.test")
    print(f"  clave : {clave}")


if __name__ == "__main__":
    main()
