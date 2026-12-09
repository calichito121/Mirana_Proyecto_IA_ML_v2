# Cómo presentar y vender Mirana + miraIA

> Las cifras de «ejemplo» son **supuestos hipotéticos** para ilustrar el cálculo; valídalas con el consultorio real antes de prometer resultados.

## Propuesta en una frase
**miraIA es la recepcionista con IA del consultorio obstétrico: reserva, cobra con Yape o tarjeta, reprograma y cancela por chat las 24 horas, y protege la agenda de las inasistencias.**

## Problema → solución
| Problema del consultorio | Qué hace miraIA |
|---|---|
| Se responde tarde por WhatsApp y se pierden citas | Atiende 24 h, agenda sola, pide confirmación |
| Pacientes que reservan y no llegan | **Depósito dinámico**: pide adelanto según el riesgo estimado por ML |
| Cobrar es manual (transferencias, capturas) | Cobra con **Yape, crédito y débito**, adelanto o completo, con comprobante |
| Cancelaciones de último minuto | Política clara y automática: reembolso con ≥ 24 h, adelanto retenido con menos |
| Miedo a que una IA diga cosas de salud | **No diagnostica ni receta**; signos de alarma con prioridad absoluta; deriva a la obstetra |

## Lo innovador (para el curso)
1. **Depósito dinámico por riesgo de inasistencia** (ML supervisado, interpretable, sin datos de salud ni edad, con explicación al usuario).
2. **Protección activa de datos de pago**: la tarjeta va a un formulario seguro; si se escribe en el chat, miraIA la detecta (Luhn) y la descarta.
3. **IA híbrida segura**: reglas + ML de intención (14 clases) con evaluación honesta (conjunto de desarrollo y conjunto final aparte).
4. **Pasarela intercambiable**: se vende con simulador y se conecta una pasarela real cambiando un solo módulo.

## Demo de 5 minutos
1. Portada pública → «miraIA» (30 s).
2. Inicia sesión como paciente → chat: «quiero una cita» → elegir servicio/día/hora → «sí» (1 min).
3. Elegir adelanto → Yape o tarjeta → formulario seguro → pago aprobado → cita **confirmada** + comprobante (1 min).
4. Pegar un número de tarjeta en el chat → miraIA lo bloquea y avisa (30 s).
5. Cancelar con más de 24 h → reembolso automático (30 s).
6. Panel de la obstetra → «Pagos e ingresos» y «Riesgo de inasistencia (ML)» (1 min 30 s).

## Cálculo de valor (ejemplo hipotético)
Ingreso en riesgo por inasistencias = citas al mes × tasa de inasistencia × precio promedio.
Ejemplo: 200 citas × 14 % × S/ 80 = **S/ 2 240 al mes** en horarios que podrían perderse. El adelanto no elimina esa pérdida, pero la reduce y compensa parte de ella.
Mide la tasa real del consultorio antes de presentar este número como resultado.

## Modelo de negocio sugerido (a validar)
- Suscripción mensual por consultorio + costo de implementación; o comisión pequeña por pago procesado (según el contrato con la pasarela).
- Niveles: básico (agenda + miraIA), con cobros, con cobros + depósito dinámico + reportes.

## Preguntas difíciles (respuestas honestas)
- **«¿Es un ChatGPT?»** No: es IA clásica híbrida (reglas + ML pequeño), más predecible y segura para salud; ver limitaciones.
- **«¿Los cobros son reales?»** En la demo no; la pasarela es simulada y se conecta una real (Culqi, Niubiz, Izipay u otra) con un módulo.
- **«¿Qué tan bueno es el modelo de inasistencia?»** Con datos sintéticos separa los niveles de riesgo (AUC ≈ 0.70); con datos reales debe reentrenarse y medirse.
- **«¿Y la boleta electrónica?»** Pendiente: requiere integrarse con un proveedor autorizado por SUNAT.
- **«¿Los datos están seguros?»** Hash scrypt, permisos por rol, no se guardan tarjetas ni CVV, consentimiento; falta una revisión legal (Ley 29733) antes de operar.

## Hoja de ruta
WhatsApp Business como canal de miraIA · Plin · recordatorios automáticos 24 h antes · lista de espera que reasigna horarios cancelados · boleta electrónica · PostgreSQL ·
reentrenamiento mensual con datos reales · voz.
