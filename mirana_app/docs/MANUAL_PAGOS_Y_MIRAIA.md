# Manual · Pagos y miraIA (versión con cobros)

Esta versión agrega tres cosas al proyecto: **(1) cobros** con Yape, tarjeta de crédito y tarjeta de débito (adelanto, pago completo y saldo),
**(2) miraIA**, la asistente de IA con nombre propio que reserva, cobra, reprograma y cancela conversando, y
**(3) una innovación de ML: el depósito dinámico**, un modelo que estima el riesgo de que la paciente no asista y ajusta el adelanto.

> ⚠️ **La pasarela es un SIMULADOR.** No se mueve dinero real. Sirve para demostrar todo el flujo y se reemplaza por una pasarela
> real al vender (ver «Cómo pasar a producción»).

## 1. Cómo funciona el cobro

| Concepto | Regla |
|---|---|
| Precio | Cada servicio tiene un precio (editable en «🩺 Servicios»). Al reservar, el precio se **copia a la cita**. Los precios del catálogo inicial son **ejemplos**. |
| Modalidades | **Adelanto** (porcentaje del precio), **pago completo** y **saldo** (lo que falta tras un adelanto). |
| Métodos | 💜 Yape · 💳 tarjeta de crédito · 💳 tarjeta de débito. En el consultorio la obstetra registra efectivo/POS. |
| Confirmación | Una cita con un pago aprobado se **confirma sola**. |
| Retención del horario | Al reservar, el horario se retiene **15 minutos** para pagar. Si no se paga, se libera solo. |
| Cancelación | Con **24 h o más** de anticipación se devuelve lo pagado; con menos, el adelanto queda **retenido**. Si cancela el consultorio, la devolución es siempre total. |
| Reprogramar | El pago se mantiene y la cita sigue confirmada. |
| Inasistencia | La obstetra marca «La paciente no asistió»: el adelanto queda retenido y el hecho alimenta el modelo de riesgo. |

Todos los montos se calculan **en el servidor**: la pantalla nunca decide cuánto se cobra.

### Datos de prueba de la pasarela simulada
| Qué | Datos | Resultado |
|---|---|---|
| Visa | `4111 1111 1111 1111`, vence `12/30`, CVV `123` | Aprobada |
| Mastercard | `5555 5555 5555 4444`, `12/30`, `123` | Aprobada |
| Fondos insuficientes | `4000 0000 0000 0002` | Rechazada |
| Tarjeta bloqueada | termina en `0119` (número válido por Luhn) | Rechazada |
| Yape | celular `912345678` + cualquier código de 6 dígitos | Aprobado |
| Yape rechazado | código `000000` | Rechazado |

## 2. miraIA, la asistente con IA

miraIA conserva todo el motor anterior (reglas + ML de intención, signos de alarma con prioridad absoluta, derivación a la obstetra)
y suma **tres intenciones nuevas**: `pagar_cita`, `consultar_pagos` y `consultar_precios`. El clasificador ML pasó de 11 a **14 clases**.

Ejemplo de conversación:

```
Tú:       quiero una cita
miraIA:  ¿Qué tipo de atención necesitas? 1. ...   (elige, día, horario, «sí»)
miraIA:  ✅ Reservé tu cita N.° 12. Tu horario queda retenido 15 minutos para que la pagues.
          1. Adelanto de S/ 24.00   2. Pago completo de S/ 80.00   3. Pagar en el consultorio
Tú:       1
miraIA:  ¿Con qué método? 1. Yape  2. Tarjeta de crédito  3. Tarjeta de débito
Tú:       2
miraIA:  🔒 Completa los datos en el formulario seguro de abajo. No escribas tu tarjeta en el chat.
          [formulario seguro]
miraIA:  ✅ ¡Pago aprobado! Tu cita quedó confirmada. Comprobante MIR-20261201-27F079
```

### Seguridad de los pagos (decisiones de diseño)
1. **La tarjeta nunca se escribe en el chat.** miraIA abre un formulario aparte. Si la paciente pega su número en el chat, el sistema lo detecta
   (algoritmo de Luhn), **no lo procesa, no lo guarda, lo oculta en pantalla** y le recomienda no compartirlo.
2. **No se guarda** el número completo, el CVV ni el código de Yape. Solo la marca, los últimos 4 dígitos (o 3 del celular) y la referencia de la pasarela.
3. Cobro y registro ocurren en **una sola transacción**: un doble clic no cobra dos veces.
4. Tras **5 pagos rechazados** en 30 minutos se bloquean nuevos intentos (frena el «card testing»).
5. Permisos por rol en la capa de datos: una paciente solo ve y paga **sus** citas; solo la obstetra registra pagos presenciales y ve los ingresos.
6. En producción la tarjeta se captura con los **campos seguros de la pasarela** (tokenización), de modo que el servidor propio nunca la ve.

## 3. Innovación: depósito dinámico por riesgo de inasistencia (ML n.º 2)

**Problema:** una cita a la que la paciente no llega es un horario perdido. Pedir adelanto a *todas* aleja pacientes; no pedirlo a nadie no protege la agenda.

**Solución:** al reservar, un modelo de **regresión logística** estima la probabilidad de inasistencia a partir de la conducta y de la reserva
(anticipación, hora, día, historial de asistencia, cancelaciones tardías, reprogramaciones). Con esa probabilidad:

| Riesgo | Probabilidad | Adelanto |
|---|---|---|
| Bajo | < 20 % | Opcional (30 %) o pagar en el consultorio |
| Medio | 20 %–40 % | Obligatorio 30 % |
| Alto | ≥ 40 % | Obligatorio 50 % |

**Diseño responsable:**
- **No usa** edad, servicio, embarazo ni datos de salud (para no discriminar ni inferir condiciones médicas).
- Es **transparente**: la paciente ve por qué se le pide adelanto («hay inasistencias en tu historial», «es tu primera cita»…) y la obstetra puede exonerarlo agendando ella misma.
- Es solo una herramienta **económica**; nunca interviene en decisiones clínicas.
- Si el modelo falta, se usa una fórmula de respaldo.

**Reentrenar:** `python -m ml.inasistencia` (genera datos sintéticos, compara 3 modelos con validación cruzada, evalúa en prueba y guarda el modelo y las métricas).
Con datos reales del consultorio, se reemplaza el generador por el historial de citas y se vuelve a ejecutar.

### Resultados actuales (¡sobre datos SINTÉTICOS!)
El historial lo genera el propio script con un proceso estadístico inventado y ruido, así que estas cifras **validan el pipeline, no la precisión real**.

| Métrica (prueba, 1 500 citas) | Valor |
|---|---|
| AUC-ROC | 0.70 |
| AUC-PR (azar ≈ 0.14) | 0.30 |
| Brier (sin modelo: 0.119) | 0.111 |
| Inasistencia real en riesgo bajo / medio / alto | 10 % / 29 % / 43 % |
| Citas con depósito obligatorio | 18 % (82 % queda libre de adelanto obligatorio) |
| Inasistencias alcanzadas por el depósito obligatorio | 41 % |

Lectura honesta: el modelo **separa** los niveles de riesgo y está **mejor calibrado que no tener modelo**, pero es un modelo modesto (AUC 0.70).
Un adelanto fijo del 30 % para todas retendría más dinero en las inasistencias (≈ S/ 4 968 vs ≈ S/ 2 385 en la prueba), a costa de pedir adelanto al 100 % de las
pacientes. El depósito dinámico apuesta por **no incomodar a quien sí cumple**. Cuál conviene es una decisión de negocio que debe medirse con datos reales.

## 4. Pantallas nuevas
- **Paciente:** «💳 Mis pagos» (historial, saldos, comprobantes), pestaña «Pagar» en «Mis citas», pago al reservar, y miraIA con formulario seguro en el chat.
- **Obstetra:** «💳 Pagos e ingresos» (cobrado, reembolsos, neto, por cobrar, por método, registro de pagos en el consultorio), columnas de **pago** y **riesgo de inasistencia** en la agenda,
  botón «La paciente no asistió», precio por servicio y la pestaña **«Riesgo de inasistencia (ML)»** en «Estadísticas y ML».

## 5. Cómo pasar a producción (para vender)
1. **Pasarela real:** crear una clase con los mismos métodos que `PasarelaSimulada` (`cobrar_tarjeta`, `cobrar_yape`, `reembolsar`) conectada a la pasarela elegida
   (por ejemplo Culqi, Niubiz o Izipay: confirma con cada una cómo cobran con Yape, comisiones y requisitos de afiliación) y pasarla a `pagos.pagar(..., pasarela=...)`.
2. **Tarjeta tokenizada:** reemplazar `ui/checkout.py` por los campos seguros de la pasarela.
3. **Comprobantes electrónicos:** el comprobante actual es de demostración y **no reemplaza** la boleta/factura electrónica (SUNAT). Hay que integrarlo con un proveedor de facturación.
4. **Datos personales y pagos:** revisar la Ley N.° 29733 (datos personales) y las exigencias de seguridad de la pasarela (PCI DSS).
5. **Base de datos:** SQLite sirve para una demostración o un consultorio pequeño; para varios consultorios conviene PostgreSQL.
6. **Reentrenar** el modelo de inasistencia con datos reales y revisar los umbrales (`UMBRAL_RIESGO_*`, `DEPOSITO_RIESGO_*` en `config/settings.py`).

## 6. Parámetros ajustables (`config/settings.py`)
`PORCENTAJE_ADELANTO_BASE` (30) · `MINUTOS_RETENCION_HORARIO` (15) · `HORAS_REEMBOLSO` (24) · `UMBRAL_RIESGO_MEDIO` (0.20) ·
`UMBRAL_RIESGO_ALTO` (0.40) · `DEPOSITO_RIESGO_MEDIO` (30) · `DEPOSITO_RIESGO_ALTO` (50).

## 7. Limitaciones conocidas
- La interfaz se verificó con un **doble de Streamlit** en las pruebas automáticas, **no con Streamlit real** (no estaba instalado en el entorno de desarrollo): ejecuta `streamlit run app.py` y revisa el aspecto.
- Los precios y los porcentajes son de ejemplo; la obstetra debe fijarlos.
- El historial del modelo de inasistencia es sintético (ver arriba).
- Las reglas de intención de pagos se ajustaron con el conjunto de **desarrollo**; el conjunto **final** se volvió a evaluar después del ajuste, por lo que para esas 3 intenciones ya no es un conjunto totalmente virgen.
- miraIA sigue siendo IA clásica (reglas + ML pequeño): entiende bien lo que está en su catálogo y deriva o pide aclarar lo demás. No es un modelo de lenguaje generativo.
