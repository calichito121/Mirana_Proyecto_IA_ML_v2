"""Modelo de RIESGO DE INASISTENCIA (ML n.º 2): generación de datos SINTÉTICOS, entrenamiento, evaluación y guardado.

Uso:  python -m ml.inasistencia
Genera: data/historial_citas_sintetico.csv, models/modelo_inasistencia.joblib, models/metricas_inasistencia.json
        y figuras en docs/figuras_ml/.

ADVERTENCIA HONESTA: el historial lo genera este mismo script con un proceso estadístico inventado (con ruido, una variable
latente «propensión» que ningún modelo ve y desbalance de clases). Por eso las métricas demuestran que el PIPELINE funciona
(datos -> modelo -> política de depósito), NO cuánto acertará con pacientes reales. Con datos reales de la obstetra hay que
reentrenar (mismo comando) y volver a medir.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import StratifiedKFold, cross_validate, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from config import settings
from modules.riesgo import ETIQUETAS, FEATURES

SEMILLA = 42
N = 6000
TASA_BASE = 0.14
DIR_FIG = settings.BASE_DIR / "docs" / "figuras_ml"


def generar(n: int = N, semilla: int = SEMILLA) -> pd.DataFrame:
    rng = np.random.default_rng(semilla)
    propension = rng.beta(1.0, 6.0, n)                       # variable latente (NO se entrega al modelo)
    citas_prev = rng.poisson(2.2, n)
    inasist = rng.binomial(citas_prev, np.clip(propension, 0, 1))
    tardias = rng.binomial(np.maximum(citas_prev - inasist, 0), np.clip(0.5 * propension + 0.03, 0, 1))
    dias = np.clip(rng.gamma(2.0, 4.5, n).round(), 0, 45)
    hora = rng.choice([9, 9.5, 10, 10.5, 11, 11.5, 12, 15, 15.5, 16, 16.5, 17], n)
    dia = rng.choice(range(6), n, p=[.19, .19, .18, .18, .15, .11])
    primera = (citas_prev == 0).astype(int)
    asistente = rng.binomial(1, 0.45, n)
    reprog = rng.poisson(0.25, n)
    z = (0.055 * dias + 0.12 * (hora >= 15) * 1.0 + 0.25 * (dia == 5) + 0.95 * inasist + 0.4 * tardias + 0.38 * primera
         - 0.09 * np.minimum(citas_prev, 8) + 0.28 * reprog + 2.2 * (propension - 0.14) + rng.normal(0, 0.55, n))
    # intercepto elegido para que la tasa base sea ~TASA_BASE
    lo, hi = -8.0, 2.0
    for _ in range(60):
        b = (lo + hi) / 2
        if (1 / (1 + np.exp(-(z + b)))).mean() > TASA_BASE:
            hi = b
        else:
            lo = b
    y = rng.binomial(1, 1 / (1 + np.exp(-(z + b))))
    precio = rng.choice([60, 70, 80, 90, 100], n)
    return pd.DataFrame({"dias_anticipacion": dias.astype(int), "hora": hora, "dia_semana": dia, "citas_previas": citas_prev,
                         "inasistencias_previas": inasist, "cancelaciones_tardias_previas": tardias, "es_primera_cita": primera,
                         "canal_asistente": asistente, "reprogramaciones": reprog, "precio_soles": precio, "no_asistio": y})


def _pipe(clf, escalar=True):
    return Pipeline([("escala", StandardScaler() if escalar else "passthrough"), ("clf", clf)])


def main() -> dict:
    t0 = time.time()
    df = generar()
    settings.DATASET_INASISTENCIA_PATH.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(settings.DATASET_INASISTENCIA_PATH, index=False)
    X, y = df[FEATURES], df["no_asistio"]
    X_tr, X_te, y_tr, y_te, p_tr, p_te = train_test_split(X, y, df["precio_soles"], test_size=0.25, stratify=y, random_state=SEMILLA)

    candidatos = {
        "Regresión logística": _pipe(LogisticRegression(C=1.0, max_iter=2000, class_weight=None)),
        "Random Forest": _pipe(RandomForestClassifier(n_estimators=250, min_samples_leaf=15, random_state=SEMILLA, n_jobs=-1), False),
        "Gradient Boosting": _pipe(GradientBoostingClassifier(random_state=SEMILLA, max_depth=2, n_estimators=150, learning_rate=0.08), False),
    }
    cv = StratifiedKFold(5, shuffle=True, random_state=SEMILLA)
    comp = {}
    for nombre, pipe in candidatos.items():
        r = cross_validate(pipe, X_tr, y_tr, cv=cv, scoring={"auc": "roc_auc", "ap": "average_precision", "brier": "neg_brier_score"})
        comp[nombre] = {"cv_auc": float(r["test_auc"].mean()), "cv_auc_desv": float(r["test_auc"].std()),
                        "cv_ap": float(r["test_ap"].mean()), "cv_brier": float(-r["test_brier"].mean())}
        print(f"  CV {nombre:20s} AUC={comp[nombre]['cv_auc']:.3f}±{comp[nombre]['cv_auc_desv']:.3f}  AP={comp[nombre]['cv_ap']:.3f}  Brier={comp[nombre]['cv_brier']:.3f}")

    # Regla de selección: se prefiere la regresión logística (interpretable y bien calibrada) salvo que otro modelo la supere por > 0.01 de AUC.
    mejor_auc = max(v["cv_auc"] for v in comp.values())
    elegido = "Regresión logística" if comp["Regresión logística"]["cv_auc"] >= mejor_auc - 0.01 else max(comp, key=lambda k: comp[k]["cv_auc"])
    print("Modelo elegido:", elegido)
    modelo = candidatos[elegido].fit(X_tr, y_tr)

    # Evaluación en prueba (no usada para entrenar ni elegir)
    prob = modelo.predict_proba(X_te)[:, 1]
    base_prob = np.full(len(y_te), y_tr.mean())
    metricas_prueba = {"roc_auc": float(roc_auc_score(y_te, prob)), "pr_auc": float(average_precision_score(y_te, prob)),
                       "brier": float(brier_score_loss(y_te, prob)), "brier_sin_modelo": float(brier_score_loss(y_te, base_prob)),
                       "tasa_base_prueba": float(y_te.mean()), "n_prueba": int(len(y_te))}

    # Calibración por deciles
    bins = pd.qcut(prob, 10, duplicates="drop")
    calib = pd.DataFrame({"p": prob, "y": y_te.values, "b": bins}).groupby("b", observed=True).agg(prob_media=("p", "mean"), tasa_real=("y", "mean"), n=("y", "size"))

    # Política de depósito dinámico evaluada en la prueba
    niveles = np.where(prob >= settings.UMBRAL_RIESGO_ALTO, "alto", np.where(prob >= settings.UMBRAL_RIESGO_MEDIO, "medio", "bajo"))
    pol = {}
    for nv in ("bajo", "medio", "alto"):
        m = niveles == nv
        pol[nv] = {"citas": int(m.sum()), "porcentaje_de_citas": float(m.mean()),
                   "tasa_real_inasistencia": float(y_te[m].mean()) if m.any() else None}
    con_dep = niveles != "bajo"
    no_asist = y_te.values == 1
    pct_dep = np.where(niveles == "alto", settings.DEPOSITO_RIESGO_ALTO, np.where(niveles == "medio", settings.DEPOSITO_RIESGO_MEDIO, 0)) / 100
    perdida_total = float((p_te.values * no_asist).sum())
    recuperado_dinamico = float((p_te.values * pct_dep * no_asist).sum())
    recuperado_plano = float((p_te.values * 0.30 * no_asist).sum())   # adelanto fijo de 30 % para todas
    politica = {
        "por_nivel": pol,
        "inasistencias_capturadas_por_deposito_obligatorio": float((con_dep & no_asist).sum() / max(no_asist.sum(), 1)),
        "pacientes_que_asisten_y_recibieron_deposito_obligatorio": float((con_dep & ~no_asist).sum() / max((~no_asist).sum(), 1)),
        "perdida_total_por_inasistencia_soles": perdida_total,
        "retenido_con_deposito_dinamico_soles": recuperado_dinamico,
        "retenido_con_adelanto_fijo_30_soles": recuperado_plano,
        "nota": "Cifras sobre datos SINTÉTICOS y sin suponer que el adelanto cambie la conducta de la paciente (solo mide cuánto adelanto quedaría retenido en las inasistencias reales de la prueba).",
    }

    coefs = None
    if elegido == "Regresión logística":
        coefs = {k: float(c) for k, c in zip(FEATURES, modelo.named_steps["clf"].coef_[0])}

    # ---- figuras ----
    DIR_FIG.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(5.2, 5))
    ax.plot([0, 1], [0, 1], "--", color="#aaa", label="Perfecta calibración")
    ax.plot(calib["prob_media"], calib["tasa_real"], "o-", color="#C45C7A", label="Modelo")
    ax.set_xlabel("Probabilidad predicha"); ax.set_ylabel("Tasa real de inasistencia")
    ax.set_title("Calibración (prueba, datos sintéticos)", fontsize=10.5); ax.legend(fontsize=9)
    fig.tight_layout(); fig.savefig(DIR_FIG / "inasistencia_calibracion.png", dpi=150); plt.close(fig)
    if coefs:
        fig, ax = plt.subplots(figsize=(7, 4.2))
        orden = sorted(coefs, key=lambda k: coefs[k])
        ax.barh([ETIQUETAS[k] for k in orden], [coefs[k] for k in orden], color=["#5E9EA0" if coefs[k] < 0 else "#C45C7A" for k in orden])
        ax.axvline(0, color="#555", lw=.8); ax.set_xlabel("Coeficiente (variables estandarizadas)")
        ax.set_title("Qué pesa más en el riesgo de inasistencia", fontsize=11); ax.tick_params(labelsize=9)
        fig.tight_layout(); fig.savefig(DIR_FIG / "inasistencia_factores.png", dpi=150); plt.close(fig)

    modelo_final = candidatos[elegido].fit(X, y)  # reentrena con todos los datos para uso en la aplicación (las métricas son de la prueba)
    settings.MODELO_INASISTENCIA_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(modelo_final, settings.MODELO_INASISTENCIA_PATH)
    resultado = {
        "fecha_entrenamiento": datetime.now().isoformat(timespec="seconds"),
        "versiones": {"python": sys.version.split()[0], "scikit_learn": sklearn.__version__, "pandas": pd.__version__},
        "datos": {"origen": "SINTÉTICO (generado por ml/inasistencia.py; no son pacientes reales)", "filas": int(len(df)),
                  "tasa_inasistencia": float(y.mean()), "variables": FEATURES,
                  "variables_excluidas_a_proposito": ["edad", "servicio", "embarazo o datos de salud", "nombre", "teléfono"]},
        "comparacion_cv": comp, "modelo_elegido": elegido, "criterio": "regresión logística si su AUC (CV) está a ≤ 0.01 del mejor",
        "prueba": metricas_prueba, "calibracion_deciles": calib.reset_index(drop=True).round(4).to_dict(orient="records"),
        "politica_deposito": politica, "coeficientes": coefs,
        "umbrales": {"medio": settings.UMBRAL_RIESGO_MEDIO, "alto": settings.UMBRAL_RIESGO_ALTO},
        "segundos_entrenamiento": round(time.time() - t0, 1),
    }
    settings.METRICAS_INASISTENCIA_PATH.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Prueba: AUC={metricas_prueba['roc_auc']:.3f} AP={metricas_prueba['pr_auc']:.3f} Brier={metricas_prueba['brier']:.3f} "
          f"(sin modelo {metricas_prueba['brier_sin_modelo']:.3f}) tasa base={metricas_prueba['tasa_base_prueba']:.3f}")
    print("Política:", json.dumps({k: v for k, v in politica.items() if k != 'nota'}, ensure_ascii=False))
    return resultado


if __name__ == "__main__":
    main()
