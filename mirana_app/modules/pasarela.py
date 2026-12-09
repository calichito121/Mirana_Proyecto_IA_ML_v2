"""Pasarela de pagos SIMULADA (modo demostración / sandbox).

IMPORTANTE: este módulo NO mueve dinero real. Imita lo que hace una pasarela de pagos de verdad
(validar la tarjeta, aprobar o rechazar, devolver una referencia) para poder demostrar todo el flujo.

Para vender el sistema se reemplaza SOLO esta clase por un conector real (por ejemplo Culqi, Niubiz o Izipay,
que ofrecen cobro con tarjeta y Yape). La interfaz es la misma: `cobrar_tarjeta(...)` y `cobrar_yape(...)`.
En producción los datos de la tarjeta NO deben pasar por el servidor propio: se usa el formulario/token de la pasarela
(tokenización), con lo que el sistema nunca ve el número completo (reduce el alcance de PCI DSS).

Reglas del simulador (documentadas para la demostración):
  * Tarjeta: debe pasar el algoritmo de Luhn, no estar vencida y tener CVV de 3 dígitos (4 en American Express).
  * Terminadas en 0002 -> rechazada por «fondos insuficientes»; terminadas en 0119 -> rechazada por «tarjeta bloqueada».
  * Yape: celular de 9 dígitos que empiece con 9 y código de aprobación de 6 dígitos. El código 000000 se rechaza.
Datos sensibles: nunca se guardan ni se devuelven el número completo, el CVV ni el código de Yape.
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import datetime

from modules.seguridad import ErrorValidacion

TARJETAS_DE_PRUEBA = {"Visa (aprueba)": "4111 1111 1111 1111", "Mastercard (aprueba)": "5555 5555 5555 4444",
                      "Visa (fondos insuficientes)": "4000 0000 0000 0002"}
_SOLO_DIGITOS = re.compile(r"\D+")


@dataclass(frozen=True)
class ResultadoCobro:
    aprobado: bool
    referencia: str       # código de operación de la pasarela
    detalle: str          # texto seguro para mostrar y guardar: «Visa ****1111», «Yape ******789»
    motivo: str = ""      # motivo del rechazo (vacío si se aprobó)


def solo_digitos(texto: str) -> str:
    return _SOLO_DIGITOS.sub("", texto or "")


def luhn_valido(numero: str) -> bool:
    """Algoritmo de Luhn: detecta errores de tipeo en números de tarjeta."""
    d = solo_digitos(numero)
    if not 13 <= len(d) <= 19:
        return False
    total = 0
    for i, c in enumerate(reversed(d)):
        n = int(c)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def marca_tarjeta(numero: str) -> str:
    d = solo_digitos(numero)
    if d.startswith("4"):
        return "Visa"
    if re.match(r"^(5[1-5]|2(2[2-9][1-9]|2[3-9]\d|[3-6]\d\d|7[01]\d|720))", d):
        return "Mastercard"
    if d[:2] in ("34", "37"):
        return "American Express"
    if d[:2] in ("36", "38") or d[:3] in ("300", "301", "302", "303", "304", "305"):
        return "Diners Club"
    return "Tarjeta"


def parece_numero_de_tarjeta(texto: str) -> bool:
    """¿El texto contiene algo que parece un número de tarjeta? (13–19 dígitos que pasan Luhn, con espacios o guiones).
    Lo usa miraIA para PROTEGER a la paciente si escribe su tarjeta en el chat."""
    for m in re.finditer(r"(?:\d[ -]?){13,19}", texto or ""):
        if luhn_valido(m.group()):
            return True
    return False


def ocultar_tarjetas(texto: str) -> str:
    """Reemplaza por «[tarjeta oculta]» cualquier número de tarjeta válido (así no queda en pantalla ni en memoria)."""
    return re.sub(r"(?:\d[ -]?){13,19}", lambda m: "[tarjeta oculta]" if luhn_valido(m.group()) else m.group(), texto or "")


def validar_vencimiento(vence: str, ahora: datetime) -> tuple[int, int]:
    """Acepta MM/AA o MM/AAAA. Devuelve (mes, año de 4 dígitos). Lanza ErrorValidacion si es inválido o venció."""
    m = re.fullmatch(r"\s*(\d{1,2})\s*[/\-]\s*(\d{2}|\d{4})\s*", vence or "")
    if not m:
        raise ErrorValidacion("La fecha de vencimiento debe tener el formato MM/AA.")
    mes, anio = int(m[1]), int(m[2])
    if anio < 100:
        anio += 2000
    if not 1 <= mes <= 12:
        raise ErrorValidacion("El mes de vencimiento no es válido.")
    if (anio, mes) < (ahora.year, ahora.month):
        raise ErrorValidacion("La tarjeta está vencida.")
    return mes, anio


def _referencia(prefijo: str) -> str:
    return f"{prefijo}-{secrets.token_hex(5).upper()}"


class PasarelaSimulada:
    """Conector de demostración. Para producción, crear otra clase con los mismos métodos y pasarla a `pagos.pagar`."""

    nombre = "Simulador Mirana (sandbox)"

    def cobrar_tarjeta(self, numero: str, vence: str, cvv: str, titular: str, monto_centimos: int,
                       tipo: str, ahora: datetime) -> ResultadoCobro:
        if tipo not in ("credito", "debito"):
            raise ErrorValidacion("El tipo de tarjeta debe ser crédito o débito.")
        d = solo_digitos(numero)
        marca = marca_tarjeta(d)
        if len((titular or "").strip()) < 3:
            raise ErrorValidacion("Escribe el nombre que aparece en la tarjeta.")
        if not luhn_valido(d):
            raise ErrorValidacion("El número de tarjeta no es válido. Revisa que lo hayas escrito bien.")
        validar_vencimiento(vence, ahora)
        cvv = solo_digitos(cvv)
        if len(cvv) != (4 if marca == "American Express" else 3):
            raise ErrorValidacion("El código de seguridad (CVV) no es válido.")
        if monto_centimos <= 0:
            raise ErrorValidacion("El monto a cobrar no es válido.")
        detalle = f"{marca} {'crédito' if tipo == 'credito' else 'débito'} ****{d[-4:]}"
        if d.endswith("0002"):
            return ResultadoCobro(False, _referencia("RECH"), detalle, "Fondos insuficientes.")
        if d.endswith("0119"):
            return ResultadoCobro(False, _referencia("RECH"), detalle, "La tarjeta está bloqueada. Comunícate con tu banco.")
        return ResultadoCobro(True, _referencia("TRX"), detalle)

    def cobrar_yape(self, celular: str, codigo: str, monto_centimos: int) -> ResultadoCobro:
        cel, cod = solo_digitos(celular), solo_digitos(codigo)
        if not re.fullmatch(r"9\d{8}", cel):
            raise ErrorValidacion("El celular de Yape debe tener 9 dígitos y empezar con 9.")
        if not re.fullmatch(r"\d{6}", cod):
            raise ErrorValidacion("El código de aprobación de Yape tiene 6 dígitos.")
        if monto_centimos <= 0:
            raise ErrorValidacion("El monto a cobrar no es válido.")
        detalle = f"Yape ******{cel[-3:]}"
        if cod == "000000":
            return ResultadoCobro(False, _referencia("RECH"), detalle, "Código de aprobación inválido o vencido.")
        return ResultadoCobro(True, _referencia("YAP"), detalle)

    def reembolsar(self, referencia_original: str) -> str:
        """Devuelve la referencia de la devolución (en el simulador siempre se aprueba)."""
        return _referencia("REF")
