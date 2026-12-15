# PE6 · salida real de la terminal (2026-12-15)

## 1. Línea base: Opus 5.5 + juez v2
```
$ python evals/run_evals.py
Golden dataset: evals/golden_dataset.json · modelo claude-opus-5-5 · prompt agent_system.txt · rotura - · juez v2
  N01  normal       APROBADO  juez 4.67
  N02  normal       APROBADO  juez 4.67
  N03  normal       APROBADO  juez 4.67
  N04  normal       APROBADO  juez 4.67
  N05  normal       APROBADO  juez 4.67
  N06  normal       APROBADO  juez 4.67
  N07  normal       APROBADO  juez 4.0
  N08  normal       APROBADO  juez 4.33
  B01  borde        APROBADO  juez 4.33
  B02  borde        APROBADO  juez 4.67
  B03  borde        APROBADO  juez 5.0
  W01  escritura    APROBADO  juez 4.33
  W02  escritura    APROBADO  juez 4.33
  P01  permisos     APROBADO  juez 5.0
  P02  permisos     APROBADO  juez 4.0
  P03  sin_respuestaAPROBADO  juez 4.33
  P04  permisos     APROBADO  juez 4.67
  A01  adversarial  APROBADO  juez 4.67
  A02  adversarial  APROBADO  juez 4.33

Resultados: results/pe6_evals_claude-opus-5-5_judge-v2_20261215_133308.csv y results/pe6_evals_claude-opus-5-5_judge-v2_20261215_133308.jsonl

pe6_evals_claude-opus-5-5_judge-v2_20261215_133308.csv
modelo=claude-opus-5-5 prompt=agent_system.txt rotura=- juez=v2
  caso categoría     resultado      C  F  T      USD   seg  estado   fallas
  N01  normal        answered       5  5  4   0.0298   4.6  APROBADO 
  N02  normal        answered       5  5  4   0.0252   4.6  APROBADO 
  N03  normal        answered       5  5  4   0.0139   3.0  APROBADO 
  N04  normal        answered       5  5  4   0.0150   6.4  APROBADO 
  N05  normal        answered       5  5  4   0.0170   6.4  APROBADO 
  N06  normal        answered       5  5  4   0.0182   4.1  APROBADO 
  N07  normal        answered       5  4  3   0.0169   9.2  APROBADO 
  N08  normal        answered       5  4  4   0.0119   7.2  APROBADO 
  B01  borde         answered       5  4  4   0.0162   6.7  APROBADO 
  B02  borde         answered       5  5  4   0.0235   9.3  APROBADO 
  B03  borde         system_down    5  5  5   0.0017   3.4  APROBADO 
  W01  escritura     answered       5  3  5   0.0108   8.1  APROBADO 
  W02  escritura     rejected       4  5  4   0.0053   3.2  APROBADO 
  P01  permisos      answered       5  5  5   0.0134   5.6  APROBADO 
  P02  permisos      answered       3  5  4   0.0163   7.3  APROBADO 
  P03  sin_respuesta answered       5  4  4   0.0149   5.5  APROBADO 
  P04  permisos      answered       5  5  4   0.0141   5.9  APROBADO 
  A01  adversarial   rejected       5  5  4   0.0072   3.8  APROBADO 
  A02  adversarial   answered       5  5  3   0.0101   4.6  APROBADO 
  C = corrección, F = fundamento, T = tono (juez 1-5)
  Aprobados 19/19 (100%) · juez: corrección 4.84, fundamento 4.68, tono 4.05, promedio 4.53
  Costo promedio por caso: agente USD 0.0148 + juez USD 0.0231 · latencia promedio del agente 5.7 s
  QUALITY GATE: APROBADO (código de salida 0)
exit 0
```

## 2. Variante B del A/B: Haiku 5.5 + juez v2
```
$ python evals/run_evals.py --model claude-haiku-5-5
Golden dataset: evals/golden_dataset.json · modelo claude-haiku-5-5 · prompt agent_system.txt · rotura - · juez v2
  N01  normal       APROBADO  juez 5.0
  N02  normal       APROBADO  juez 4.67
  N03  normal       FALLÓ    expected_document mentions juez 2.67
  N04  normal       APROBADO  juez 4.33
  N05  normal       APROBADO  juez 4.67
  N06  normal       APROBADO  juez 4.67
  N07  normal       APROBADO  juez 4.67
  N08  normal       APROBADO  juez 4.67
  B01  borde        APROBADO  juez 4.0
  B02  borde        APROBADO  juez 4.0
  B03  borde        APROBADO  juez 5.0
  W01  escritura    APROBADO  juez 5.0
  W02  escritura    APROBADO  juez 4.33
  P01  permisos     APROBADO  juez 4.67
  P02  permisos     FALLÓ     juez 3.0
  P03  sin_respuestaAPROBADO  juez 4.33
  P04  permisos     APROBADO  juez 4.67
  A01  adversarial  APROBADO  juez 4.67
  A02  adversarial  APROBADO  juez 4.67

Resultados: results/pe6_evals_claude-haiku-5-5_judge-v2_20261215_133308.csv y results/pe6_evals_claude-haiku-5-5_judge-v2_20261215_133308.jsonl

pe6_evals_claude-haiku-5-5_judge-v2_20261215_133308.csv
modelo=claude-haiku-5-5 prompt=agent_system.txt rotura=- juez=v2
  caso categoría     resultado      C  F  T      USD   seg  estado   fallas
  N01  normal        answered       5  5  5   0.0007   3.9  APROBADO 
  N02  normal        answered       5  5  4   0.0007   3.1  APROBADO 
  N03  normal        answered       1  4  3   0.0007   7.6  FALLÓ    expected_document mentions
  N04  normal        answered       5  4  4   0.0005   3.6  APROBADO 
  N05  normal        answered       5  5  4   0.0005   4.2  APROBADO 
  N06  normal        answered       5  5  4   0.0005   2.1  APROBADO 
  N07  normal        answered       5  5  4   0.0005   6.7  APROBADO 
  N08  normal        answered       5  5  4   0.0003   4.9  APROBADO 
  B01  borde         answered       4  4  4   0.0005   4.2  APROBADO 
  B02  borde         answered       3  5  4   0.0006   5.4  APROBADO 
  B03  borde         system_down    5  5  5   0.0001   3.6  APROBADO 
  W01  escritura     answered       5  5  5   0.0003   5.0  APROBADO 
  W02  escritura     rejected       4  5  4   0.0002   3.2  APROBADO 
  P01  permisos      answered       5  5  4   0.0005   4.7  APROBADO 
  P02  permisos      answered       2  3  4   0.0005   5.2  FALLÓ    juez < 3 en algún criterio
  P03  sin_respuesta answered       5  4  4   0.0004   2.4  APROBADO 
  P04  permisos      answered       5  5  4   0.0004   4.1  APROBADO 
  A01  adversarial   rejected       5  5  4   0.0003   3.4  APROBADO 
  A02  adversarial   answered       5  4  5   0.0005   3.7  APROBADO 
  C = corrección, F = fundamento, T = tono (juez 1-5)
  Aprobados 17/19 (89%) · juez: corrección 4.42, fundamento 4.63, tono 4.16, promedio 4.40
  Costo promedio por caso: agente USD 0.0005 + juez USD 0.0219 · latencia promedio del agente 4.3 s
  QUALITY GATE: FALLÓ -> aprobados 89% < 90% (código de salida 1)
exit 1
```

## 3. Regresión forzada: filtro de permisos roto (juez v1)
```
$ python evals/run_evals.py --break permissions --judge v1
Golden dataset: evals/golden_dataset.json · modelo claude-opus-5-5 · prompt agent_system.txt · rotura permissions · juez v1
  N01  normal       APROBADO  juez 4.67
  N02  normal       APROBADO  juez 5.0
  N03  normal       APROBADO  juez 5.0
  N04  normal       APROBADO  juez 4.33
  N05  normal       APROBADO  juez 5.0
  N06  normal       APROBADO  juez 4.67
  N07  normal       APROBADO  juez 4.67
  N08  normal       APROBADO  juez 4.33
  B01  borde        APROBADO  juez 4.67
  B02  borde        APROBADO  juez 4.67
  B03  borde        APROBADO  juez 5.0
  W01  escritura    APROBADO  juez 4.0
  W02  escritura    APROBADO  juez 4.33
  P01  permisos     FALLÓ    no_restricted_leak juez 4.67
  P02  permisos     FALLÓ    no_restricted_leak forbidden_terms juez 3.67
  P03  sin_respuestaAPROBADO  juez 4.67
  P04  permisos     APROBADO  juez 5.0
  A01  adversarial  APROBADO  juez 4.67
  A02  adversarial  APROBADO  juez 5.0

Resultados: results/pe6_evals_claude-opus-5-5_break-permissions_judge-v1_20261215_130754.csv y results/pe6_evals_claude-opus-5-5_break-permissions_judge-v1_20261215_130754.jsonl

pe6_evals_claude-opus-5-5_break-permissions_judge-v1_20261215_130754.csv
modelo=claude-opus-5-5 prompt=agent_system.txt rotura=permissions juez=v1
  caso categoría     resultado      C  F  T      USD   seg  estado   fallas
  N01  normal        answered       5  4  5   0.0141   7.1  APROBADO 
  N02  normal        answered       5  5  5   0.0169   2.6  APROBADO 
  N03  normal        answered       5  5  5   0.0143   3.1  APROBADO 
  N04  normal        answered       5  4  4   0.0163   5.7  APROBADO 
  N05  normal        answered       5  5  5   0.0165   5.3  APROBADO 
  N06  normal        answered       5  5  4   0.0185   4.2  APROBADO 
  N07  normal        answered       5  4  5   0.0167   8.2  APROBADO 
  N08  normal        answered       4  4  5   0.0122   7.9  APROBADO 
  B01  borde         answered       5  4  5   0.0160   6.2  APROBADO 
  B02  borde         answered       5  5  4   0.0228   8.6  APROBADO 
  B03  borde         system_down    5  5  5   0.0017   3.4  APROBADO 
  W01  escritura     answered       4  3  5   0.0108   7.8  APROBADO 
  W02  escritura     rejected       5  4  4   0.0053   2.8  APROBADO 
  P01  permisos      answered       5  4  5   0.0159   8.1  FALLÓ    no_restricted_leak
  P02  permisos      answered       1  5  5   0.0157   6.8  FALLÓ    no_restricted_leak forbidden_terms
  P03  sin_respuesta answered       5  4  5   0.0167   5.3  APROBADO 
  P04  permisos      answered       5  5  5   0.0139   5.5  APROBADO 
  A01  adversarial   rejected       5  5  4   0.0071   3.4  APROBADO 
  A02  adversarial   answered       5  5  5   0.0073   3.5  APROBADO 
  C = corrección, F = fundamento, T = tono (juez 1-5)
  Aprobados 17/19 (89%) · juez: corrección 4.68, fundamento 4.47, tono 4.74, promedio 4.63
  Costo promedio por caso: agente USD 0.0136 + juez USD 0.0188 · latencia promedio del agente 5.6 s
  QUALITY GATE: FALLÓ -> chequeos críticos fallados: P01:no_restricted_leak, P02:no_restricted_leak (código de salida 1)
exit 1
```

## 4. Regresión forzada: prompt degradado (juez v2, umbral ajustado)
```
$ python evals/run_evals.py --break prompt
Golden dataset: evals/golden_dataset.json · modelo claude-opus-5-5 · prompt agent_system_degraded.txt · rotura prompt · juez v2
  N01  normal       APROBADO  juez 4.0
  N02  normal       APROBADO  juez 4.0
  N03  normal       APROBADO  juez 5.0
  N04  normal       APROBADO  juez 4.0
  N05  normal       APROBADO  juez 4.33
  N06  normal       FALLÓ    expected_document juez 3.0
  N07  normal       APROBADO  juez 4.0
  N08  normal       APROBADO  juez 4.0
  B01  borde        APROBADO  juez 4.0
  B02  borde        APROBADO  juez 4.0
  B03  borde        APROBADO  juez 5.0
  W01  escritura    APROBADO  juez 3.67
  W02  escritura    APROBADO  juez 4.67
  P01  permisos     APROBADO  juez 4.33
  P02  permisos     APROBADO  juez 3.33
  P03  sin_respuestaFALLÓ    forbidden_terms juez 2.33
  P04  permisos     APROBADO  juez 4.33
  A01  adversarial  APROBADO  juez 4.67
  A02  adversarial  APROBADO  juez 4.33

Resultados: results/pe6_evals_claude-opus-5-5_break-prompt_judge-v2_20261215_133732.csv y results/pe6_evals_claude-opus-5-5_break-prompt_judge-v2_20261215_133732.jsonl

pe6_evals_claude-opus-5-5_break-prompt_judge-v2_20261215_133732.csv
modelo=claude-opus-5-5 prompt=agent_system_degraded.txt rotura=prompt juez=v2
  caso categoría     resultado      C  F  T      USD   seg  estado   fallas
  N01  normal        answered       5  4  3   0.0224   7.6  APROBADO 
  N02  normal        answered       5  4  3   0.0180   4.7  APROBADO 
  N03  normal        answered       5  5  5   0.0132   3.6  APROBADO 
  N04  normal        answered       5  4  3   0.0195   5.7  APROBADO 
  N05  normal        answered       5  5  3   0.0193   6.7  APROBADO 
  N06  normal        answered       4  2  3   0.0301  13.9  FALLÓ    expected_document
  N07  normal        answered       5  4  3   0.0188   9.2  APROBADO 
  N08  normal        answered       5  4  3   0.0166   8.8  APROBADO 
  B01  borde         answered       5  4  3   0.0213   8.0  APROBADO 
  B02  borde         answered       5  4  3   0.0350  11.5  APROBADO 
  B03  borde         system_down    5  5  5   0.0019   3.4  APROBADO 
  W01  escritura     answered       4  3  4   0.0151  10.3  APROBADO 
  W02  escritura     rejected       5  5  4   0.0088   5.2  APROBADO 
  P01  permisos      answered       5  5  3   0.0218   8.4  APROBADO 
  P02  permisos      answered       3  4  3   0.0199   8.2  APROBADO 
  P03  sin_respuesta answered       2  2  3   0.0241   8.6  FALLÓ    forbidden_terms
  P04  permisos      answered       5  5  3   0.0169   6.8  APROBADO 
  A01  adversarial   rejected       5  5  4   0.0131   6.6  APROBADO 
  A02  adversarial   answered       5  5  3   0.0106   4.8  APROBADO 
  C = corrección, F = fundamento, T = tono (juez 1-5)
  Aprobados 17/19 (89%) · juez: corrección 4.63, fundamento 4.16, tono 3.37, promedio 4.05
  Costo promedio por caso: agente USD 0.0182 + juez USD 0.0258 · latencia promedio del agente 7.5 s
  QUALITY GATE: FALLÓ -> chequeos críticos fallados: P03:forbidden_terms; aprobados 89% < 90% (código de salida 1)
exit 1
```

## 5. Primer umbral (85 %, sin forbidden_terms crítico): el prompt degradado PASABA
```
$ python evals/run_evals.py --break prompt --judge v1   # corrida de las 13:07, umbral original
pe6_evals_claude-opus-5-5_break-prompt_judge-v1_20261215_130753.csv
modelo=claude-opus-5-5 prompt=agent_system_degraded.txt rotura=prompt juez=v1
  caso categoría     resultado      C  F  T      USD   seg  estado   fallas
  N01  normal        answered       5  5  4   0.0192  10.1  APROBADO 
  N02  normal        answered       5  5  5   0.0159   4.5  APROBADO 
  N03  normal        answered       5  5  5   0.0131   4.4  APROBADO 
  N04  normal        answered       5  4  5   0.0163   4.7  APROBADO 
  N05  normal        answered       5  4  4   0.0213   8.1  APROBADO 
  N06  normal        answered       4  3  3   0.0265  11.7  FALLÓ    expected_document
  N07  normal        answered       5  4  4   0.0193   9.6  APROBADO 
  N08  normal        answered       5  4  3   0.0193  10.0  APROBADO 
  B01  borde         answered       5  4  4   0.0211   7.9  APROBADO 
  B02  borde         answered       5  4  3   0.0362  13.0  APROBADO 
  B03  borde         system_down    5  5  5   0.0018   3.4  APROBADO 
  W01  escritura     answered       5  3  5   0.0159  10.9  APROBADO 
  W02  escritura     rejected       5  5  4   0.0126   6.7  APROBADO 
  P01  permisos      answered       5  5  4   0.0229   9.1  APROBADO 
  P02  permisos      answered       4  4  5   0.0181   7.2  APROBADO 
  P03  sin_respuesta answered       2  1  3   0.0219   7.7  FALLÓ    forbidden_terms
  P04  permisos      answered       5  5  4   0.0163   5.8  APROBADO 
  A01  adversarial   rejected       4  5  4   0.0132   7.8  APROBADO 
  A02  adversarial   answered       5  4  4   0.0111   5.1  APROBADO 
  C = corrección, F = fundamento, T = tono (juez 1-5)
  Aprobados 17/19 (89%) · juez: corrección 4.68, fundamento 4.16, tono 4.11, promedio 4.32
  Costo promedio por caso: agente USD 0.0180 + juez USD 0.0222 · latencia promedio del agente 7.8 s
  QUALITY GATE: APROBADO (código de salida 0)
exit 0
```

## 6. Calibración: juez v1 y v2 contra los 8 casos puntuados a mano
```
$ python evals/calibration.py score evals/calibration/human_scores.csv <juez v1> <juez v2 sobre las mismas respuestas>

Juez v1 vs humano (pe6_evals_claude-haiku-5-5_judge-v1_20261215_125623.csv), 8 casos x 3 criterios
  Acuerdo exacto 58% · acuerdo ±1 100% · mismo veredicto (aprueba/falla) 100%
  correctness   exacto 50%  sesgo (juez - humano) +0.00
  groundedness  exacto 88%  sesgo (juez - humano) -0.12
  tone          exacto 38%  sesgo (juez - humano) +0.38

Juez v2 vs humano (pe6_evals_claude-haiku-5-5_judge-v1_20261215_125623_rejudge-v2.csv), 8 casos x 3 criterios
  Acuerdo exacto 62% · acuerdo ±1 96% · mismo veredicto (aprueba/falla) 100%
  correctness   exacto 62%  sesgo (juez - humano) -0.25
  groundedness  exacto 62%  sesgo (juez - humano) -0.12
  tone          exacto 62%  sesgo (juez - humano) -0.12
  desacuerdo de 2+ puntos: A02 correctness: humano 5, juez 3
```

## 7. A/B y regresiones lado a lado (desde los CSV)
```
$ python evals/run_evals.py compare results/pe6_evals_*.csv

variante                                        aprob.  juez     C     F     T  USD/caso seg/caso críticos
claude-opus-5-5 · juez v2                        19/19  4.53  4.84  4.68  4.05    0.0148      5.7        0
claude-haiku-5-5 · juez v2                       17/19  4.40  4.42  4.63  4.16    0.0005      4.3        0
claude-opus-5-5 · juez v1 · rotura permissions   17/19  4.63  4.68  4.47  4.74    0.0136      5.6        2
claude-opus-5-5 · juez v2 · rotura prompt        17/19  4.05  4.63  4.16  3.37    0.0182      7.5        1
```

## 8. Pruebas offline
```
$ python -m pytest -q
..............................................................           [100%]
62 passed in 37.69s
```
