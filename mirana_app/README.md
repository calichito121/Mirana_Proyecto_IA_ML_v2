# Mirana Consultores · Plataforma web con **miraIA**, asistente de IA que reserva, cobra y atiende citas obstétricas

Proyecto final del curso **Inteligencia Artificial y Machine Learning** (UAP). Sistema de gestión de citas con dos roles
(**obstetra/administradora** y **paciente**), asistente virtual de **IA clásica** (reglas + conocimiento experto) y un
dos módulos de **machine learning** (clasificación de intención y **riesgo de inasistencia con depósito dinámico**), y **cobros** con Yape y tarjetas de crédito/débito (pasarela simulada). Todo es **gratuito y de código abierto**
(Python, Streamlit, SQLite, pandas, scikit-learn, joblib).

> ⚠️ **Prototipo académico.** Todos los datos de demostración y de entrenamiento son **sintéticos**. El asistente **no
> diagnostica, no receta y no recomienda tratamientos**; las consultas sensibles se derivan a la obstetra. Los signos de
> alarma, los textos de preparación y los horarios incluidos son **ejemplos** que la obstetra debe validar antes de un uso real.

## Qué incluye
| Parte | Descripción |
|---|---|
| Aplicación web | Streamlit: login, registro con consentimiento, panel de la obstetra y área de la paciente |
| Base de datos | SQLite con 15 tablas, claves foráneas, restricciones y un **índice único que impide citas duplicadas** |
| Seguridad | Hash `scrypt`, bloqueo tras 5 intentos, permisos por rol en la capa de datos, consultas parametrizadas, secretos fuera del código |
| Asistente | Máquina de estados (reserva / reprogramación / cancelación), signos de alarma con prioridad absoluta, FAQ y reglas editables |
| Machine learning | `ml/`: dataset sintético, EDA, comparación de 4 modelos, validación cruzada, evaluación, guardado con joblib |
| Portada | Portada pública femenina con el asistente virtual con IA como protagonista, servicios, contenido educativo y WhatsApp |
| Pagos | Yape, tarjeta de crédito y débito · adelanto, pago completo y saldo · reembolsos · comprobantes · panel de ingresos (pasarela **simulada**) |
| miraIA | Asistente con nombre propio que reserva, cobra, reprograma y cancela; protege los datos de tarjeta |
| Innovación | Depósito dinámico: modelo de ML que estima el riesgo de inasistencia y ajusta el adelanto (`python -m ml.inasistencia`) |
| Pruebas | 185 pruebas automatizadas (`python -m unittest discover -s tests -t .`) |
| Manuales | `docs/MANUAL_*.md` · **nuevo:** `docs/MANUAL_PAGOS_Y_MIRAIA.md` y `docs/PITCH_VENTA.md` |

## Instalación rápida (desde cero)
```bash
# 1) Python 3.10 o superior instalado. Abre una terminal en esta carpeta.
python -m venv .venv
# Windows:  .venv\Scripts\activate        macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt

# 2) Crea la cuenta de la administradora (la contraseña NO se guarda en el código)
python -m database.crear_admin

# 3) (Opcional) Carga datos sintéticos de demostración
python -m database.semillas_demo

# 4) Ejecuta la aplicación
streamlit run app.py
```
Se abrirá `http://localhost:8501`. Más detalle en `docs/MANUAL_INSTALACION_Y_EJECUCION.md`.

## Estructura de carpetas
```
app.py                    Punto de entrada y enrutador por rol
config/settings.py        Parámetros y lectura de secretos (entorno / st.secrets)
config/marca.py           Nombre, textos de la portada y WhatsApp (editable)
database/                 schema.sql, db.py (conexión, transacciones, respaldo), catálogo inicial, crear_admin, semillas_demo
modules/                  Lógica de negocio: pagos, pasarela (simulada), riesgo, auth, permisos, seguridad, pacientes, servicios, agenda, citas, alertas, conocimiento, reportes, actividad
modules/asistente/        motor (estados), texto, parseo, intenciones, seguridad_sanitaria, ml_intent
ml/                       plantillas, generar_dataset, entrenar (intenciones) · inasistencia (riesgo de inasistencia)
models/                   modelo_intenciones.joblib, metricas_modelo.json, modelo_inasistencia.joblib, metricas_inasistencia.json
data/                     dataset sintético y conjuntos de prueba (la base mirana.db NO se sube a Git)
assets/                   Logo (versiones 1024, 256 y 64 px)
ui/                       Pantallas Streamlit (portada, paciente, administradora, chat), tema, portada.py e ilustraciones.py
tests/                    185 pruebas automatizadas
docs/                     Manuales, diagramas, figuras de ML, registro de pruebas
.streamlit/               config.toml (tema) y secrets.toml.example
```

## Pagos de demostración
La pasarela es un **simulador**: usa las tarjetas y códigos de `docs/MANUAL_PAGOS_Y_MIRAIA.md` (p. ej. Visa `4111 1111 1111 1111`, vence `12/30`, CVV `123`). Nunca se mueve dinero real.

## Entrenar de nuevo el modelo
```bash
python -m ml.generar_dataset     # regenera datos sintéticos y conjuntos de prueba
python -m ml.entrenar            # compara modelos, evalúa y guarda models/*.joblib y metricas_modelo.json
```
Si Python o scikit-learn muestran una advertencia al cargar el `.joblib`, vuelve a entrenar (tarda ~1 minuto).
Versiones con las que se desarrolló y probó: Python 3.12, scikit-learn 1.9.1, pandas 3.0.6, numpy 2.5.4, matplotlib 3.11.2, joblib 1.6.0.

## Persistencia y despliegue gratuito
* **Local:** los datos se guardan en `data/mirana.db` y se conservan.
* **Nube gratuita (p. ej. Streamlit Community Cloud):** el disco puede reiniciarse y **perder la base**. Por eso el panel incluye
  «Reportes y respaldo» (descargar/restaurar la base). Los secretos se configuran en el panel de la plataforma, no en GitHub.
  Ver `docs/MANUAL_DESPLIEGUE.md`.

## Límites conocidos (resumen; el detalle está en el informe)
* Interfaz Streamlit **no ejecutada con Streamlit real** en el entorno donde se desarrolló (sin acceso a internet para instalarlo);
  se verificó con una prueba de humo con un doble de `streamlit`. Debe probarse manualmente (ver manual de pruebas).
* Un solo profesional: el índice único evita dos citas en el mismo horario de inicio.
* El modelo de ML se entrenó con datos sintéticos; su rendimiento con usuarios reales no está medido.

## Portada, WhatsApp y contenido
* El número de WhatsApp (+51 955 247 457) está en `config/marca.py`; se puede cambiar sin tocar código con el secreto `MIRANA_WHATSAPP` (solo dígitos, con código de país).
* Los servicios proceden del perfil público de Instagram de @obstetra_sandy. Horarios, duraciones y textos de preparación son **ejemplos**.
* El contenido educativo y los anuncios se editan desde el panel: **Contenido y anuncios**.
* Los textos de la portada («Sobre mí», titular, etc.) están en `config/marca.py`. Para cambiar la foto o las ilustraciones: `ui/ilustraciones.py` y `assets/`.

## Novedades de esta versión
* **miraIA** es el nombre de la asistente virtual con IA (configurable en `config/marca.py`).
* **Foto de la obstetra** en la portada (tarjeta del encabezado y «Sobre mí») y en el inicio de la paciente: `assets/obstetra_*.png/.webp`.
* **Recordatorios con un clic:** en el Dashboard de la obstetra, enlaces de WhatsApp (gratis, `wa.me`) para avisar a las pacientes con cita mañana. El mensaje no menciona el servicio (privacidad).
* **Agregar a mi calendario:** la paciente descarga un evento `.ics` de su cita desde «Mis citas».
* **Pagos con Yape y tarjeta: SIMULADOS.** No se cobra dinero real ni se guardan datos de tarjeta (solo marca y últimos 4 dígitos). Para cobros reales se necesita una pasarela comercial (con comisiones), fuera del requisito de costo cero. Ver `docs/MANUAL_PAGOS_Y_MIRAIA.md`.
* **Instalación a prueba de errores:** `MANIFIESTO.txt` lista los archivos obligatorios; si falta alguno en el repositorio, la app dice cuál en pantalla. En tu computadora: `python verificar_instalacion.py`.

## Subir a GitHub sin perder archivos
El proyecto tiene más de 100 archivos y **la subida arrastrando en la web de GitHub se corta a los 100 por vez**. Usa **GitHub Desktop** (File → Add local repository → Commit → Push) o `git add . && git commit && git push`. Después, en Streamlit: «Manage app → Reboot app».
