"""Riesgo de inasistencia y DEPÓSITO DINÁMICO (módulo de machine learning n.º 2).

Idea: no todas las citas tienen el mismo riesgo de que la paciente no llegue. Un modelo de regresión logística, entrenado
con el historial de citas, estima la probabilidad de inasistencia al reservar. Con esa probabilidad el sistema decide cuánto
adelanto pedir:

    riesgo BAJO   -> adelanto opcional (30 %) o pagar en el consultorio
    riesgo MEDIO  -> adelanto obligatorio del 30 %
    riesgo ALTO   -> adelanto obligatorio del 50 %

Diseño responsable:
  * Solo usa variables de CONDUCTA y de la reserva (anticipación, hora, día, historial de asistencia). NO usa edad, servicio,
    embarazo ni ningún dato de salud, para no discriminar ni inferir condiciones médicas.
  * Es TRANSPARENTE: `explicar` dice qué factores subieron el riesgo, y la paciente ve el motivo del adelanto.
  * Es solo un apoyo económico: la obstetra puede exonerar un adelanto, y el modelo nunca toca decisiones clínicas.
  * Si el modelo no está disponible, se usa una fórmula de respaldo con los mismos pesos aproximados.
"""
from __future__ import annotations

import json
import math

import pandas as pd
from datetime import datetime
from functools import lru_cache

from config import settings

FEATURES = ["dias_anticipacion", "hora", "dia_semana", "citas_previas", "inasistencias_previas",
            "cancelaciones_tardias_previas", "es_primera_cita", "canal_asistente", "reprogramaciones"]
ETIQUETAS = {
    "dias_anticipacion": "reservaste con mucha anticipación",
    "hora": "el horario es en la tarde",
    "dia_semana": "el día de la cita",
    "citas_previas": "tienes pocas citas previas",
    "inasistencias_previas": "hay inasistencias en tu historial",
    "cancelaciones_tardias_previas": "has cancelado con poca anticipación antes",
    "es_primera_cita": "es tu primera cita",
    "canal_asistente": "reservaste por el asistente",
    "reprogramaciones": "la cita ya fue reprogramada",
}
# Pesos de respaldo (solo se usan si falta el modelo entrenado); intercepto elegido para ~14 % de inasistencia base.
_RESPALDO = {"intercepto": -2.9, "dias_anticipacion": 0.035, "hora": 0.0, "dia_semana": 0.0, "citas_previas": -0.10,
             "inasistencias_previas": 0.9, "cancelaciones_tardias_previas": 0.4, "es_primera_cita": 0.4,
             "canal_asistente": 0.0, "reprogramaciones": 0.25}
_FMT = "%Y-%m-%d %H:%M:%S"


@lru_cache(maxsize=1)
def _cargar():
    import joblib

    if not settings.MODELO_INASISTENCIA_PATH.exists():
        return None
    try:
        return joblib.load(settings.MODELO_INASISTENCIA_PATH)
    except Exception:  # noqa: BLE001 - versión incompatible: se usa la fórmula de respaldo
        return None


def recargar() -> None:
    _cargar.cache_clear()


def disponible() -> bool:
    return _cargar() is not None


def metricas() -> dict | None:
    if not settings.METRICAS_INASISTENCIA_PATH.exists():
        return None
    return json.loads(settings.METRICAS_INASISTENCIA_PATH.read_text(encoding="utf-8"))


def extraer_features(conn, paciente_id: int, inicio: datetime, canal: str = "web", reprogramaciones: int = 0,
                     ahora: datetime | None = None, excluir_cita_id: int | None = None) -> dict:
    """Arma las variables del modelo a partir del historial REAL de la paciente en la base de datos."""
    ahora = ahora or settings.ahora_lima()
    sql = "SELECT estado, asistencia, inicio, actualizado_en FROM citas WHERE paciente_id=? AND estado IN ('atendida','cancelada') "
    sql += "AND NOT (estado='cancelada' AND retencion_hasta IS NOT NULL)"
    params: list = [paciente_id]
    if excluir_cita_id:
        sql += " AND id<>?"
        params.append(excluir_cita_id)
    previas = conn.execute(sql, params).fetchall()
    inasist = sum(1 for c in previas if c["asistencia"] == "no_asistio")
    tardias = 0
    for c in previas:
        if c["estado"] == "cancelada" and c["asistencia"] is None:
            try:
                horas = (datetime.strptime(c["inicio"], _FMT) - datetime.strptime(c["actualizado_en"], _FMT)).total_seconds() / 3600
            except ValueError:
                continue
            if horas < settings.HORAS_REEMBOLSO:
                tardias += 1
    return {"dias_anticipacion": min(max((inicio.date() - ahora.date()).days, 0), 60),
            "hora": inicio.hour + inicio.minute / 60, "dia_semana": inicio.weekday(), "citas_previas": len(previas),
            "inasistencias_previas": inasist, "cancelaciones_tardias_previas": tardias,
            "es_primera_cita": int(len(previas) == 0), "canal_asistente": int(canal == "asistente"),
            "reprogramaciones": int(reprogramaciones or 0)}


def probabilidad(f: dict) -> float:
    """Probabilidad (0–1) de que la paciente NO asista, dado el diccionario de variables."""
    modelo = _cargar()
    if modelo is not None:
        try:
            return float(modelo.predict_proba(pd.DataFrame([f], columns=FEATURES))[0][1])
        except Exception:  # noqa: BLE001 - el modelo nunca debe impedir una reserva
            pass
    z = _RESPALDO["intercepto"] + sum(_RESPALDO[k] * f[k] for k in FEATURES)
    return 1 / (1 + math.exp(-z))


def nivel(p: float) -> str:
    return "alto" if p >= settings.UMBRAL_RIESGO_ALTO else "medio" if p >= settings.UMBRAL_RIESGO_MEDIO else "bajo"


def politica(p: float) -> dict:
    """Política de depósito: % obligatorio de adelanto y si puede pagar todo en el consultorio."""
    n = nivel(p)
    pct = {"bajo": 0, "medio": settings.DEPOSITO_RIESGO_MEDIO, "alto": settings.DEPOSITO_RIESGO_ALTO}[n]
    return {"nivel": n, "porcentaje": pct, "permite_pagar_en_consultorio": pct == 0}


def explicar(f: dict, maximo: int = 3) -> list[str]:
    """Factores que MÁS subieron el riesgo (transparencia). Con regresión logística: contribución = coeficiente × valor estandarizado."""
    modelo = _cargar()
    try:
        esc, clf = modelo.named_steps["escala"], modelo.named_steps["clf"]
        x = esc.transform(pd.DataFrame([f], columns=FEATURES))[0]
        contrib = {k: float(c * v) for k, c, v in zip(FEATURES, clf.coef_[0], x)}
    except Exception:  # noqa: BLE001 - respaldo
        base = {"dias_anticipacion": 20, "hora": 13, "dia_semana": 2.5, "citas_previas": 2, "inasistencias_previas": 0.2,
                "cancelaciones_tardias_previas": 0.2, "es_primera_cita": 0.3, "canal_asistente": 0.3, "reprogramaciones": 0.1}
        contrib = {k: _RESPALDO[k] * (f[k] - base[k]) for k in FEATURES}
    ordenados = sorted(((v, k) for k, v in contrib.items() if v > 0.12), reverse=True)
    return [ETIQUETAS[k] for _, k in ordenados[:maximo]]


def evaluar(conn, paciente_id: int, inicio: datetime, canal: str = "web", reprogramaciones: int = 0,
            ahora: datetime | None = None, excluir_cita_id: int | None = None) -> dict:
    """Todo junto: variables, probabilidad, nivel, depósito exigido y factores explicativos."""
    f = extraer_features(conn, paciente_id, inicio, canal, reprogramaciones, ahora, excluir_cita_id)
    p = probabilidad(f)
    return {"probabilidad": round(p, 4), **politica(p), "factores": explicar(f), "variables": f}
