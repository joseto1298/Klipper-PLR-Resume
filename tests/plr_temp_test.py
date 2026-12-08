#!/usr/bin/env python3
"""Pruebas de la temperatura que restaura la recuperacion PLR.

No necesita impresora ni Moonraker: genera G-code sintetico y comprueba
resolver_temperaturas() de plr_resume.py.

Uso: python3 tests/plr_temp_test.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import plr_resume  # noqa: E402

PASS = 0
FAIL = 0


def check(nombre, obtenido, esperado):
    global PASS, FAIL
    if obtenido == esperado:
        print(f"  [OK]   {nombre}: {obtenido}")
        PASS += 1
    else:
        print(f"  [FAIL] {nombre}: obtenido {obtenido}, esperado {esperado}")
        FAIL += 1


def resolver(contenido, corte=None):
    fd, ruta = tempfile.mkstemp(suffix=".gcode", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(contenido)
        byte_pos = len(contenido.encode("utf-8")) if corte is None else corte
        return plr_resume.resolver_temperaturas(ruta, byte_pos)
    finally:
        os.remove(ruta)


print("== Temperaturas de recuperacion ==")

check(
    "M104/M109 y M140/M190 explicitos",
    resolver(
        "START_PRINT NOZZLE=0.4 BEDTEMPERATURE=75 NOZZLETEMPERATURE=220 LAYERCOUNT=261\n"
        "M140 S80\nM104 S215\nM190 S80\nM109 S215\nG1 X1 Y1\n"
    ),
    ("215", "80"),
)

check(
    "solo START_PRINT (Orca delega el calor en el macro)",
    resolver(
        "M140 S75 ; set bed temperature\n"
        "START_PRINT NOZZLE=0.4 BEDTEMPERATURE=75 NOZZLETEMPERATURE=220 LAYERCOUNT=261\n"
        "G1 X1 Y1\n"
    ),
    ("220", "75"),
)

check(
    "el ultimo M104 manda sobre START_PRINT",
    resolver(
        "START_PRINT NOZZLE=0.4 BEDTEMPERATURE=75 NOZZLETEMPERATURE=230 LAYERCOUNT=10\n"
        "M140 S75\nM104 S225\nM109 S225\nG1 X1 Y1\n"
    ),
    ("225", "75"),
)

check(
    "M104 S0 no cuenta como temperatura",
    resolver(
        "START_PRINT NOZZLE=0.4 BEDTEMPERATURE=70 NOZZLETEMPERATURE=240 LAYERCOUNT=10\n"
        "M104 S240\nM104 S0\nG1 X1 Y1\n"
    ),
    ("240", "70"),
)

check(
    "ultimo M104 solo si esta antes del corte",
    resolver(
        "START_PRINT NOZZLE=0.4 BEDTEMPERATURE=75 NOZZLETEMPERATURE=220 LAYERCOUNT=10\n"
        "M104 S210\nM109 S210\nG1 X1 Y1\n"
        "M104 S250\nM109 S250\nG1 X2 Y2\n",
        corte=len(
            "START_PRINT NOZZLE=0.4 BEDTEMPERATURE=75 NOZZLETEMPERATURE=220 LAYERCOUNT=10\n"
            "M104 S210\nM109 S210\nG1 X1 Y1\n"
        ),
    ),
    ("210", "75"),
)

check(
    "precalentamiento anterior a START_PRINT no gana",
    resolver(
        "M104 S150\nM140 S60\n"
        "START_PRINT NOZZLE=0.4 BEDTEMPERATURE=75 NOZZLETEMPERATURE=220 LAYERCOUNT=100\n"
        "G1 X1 Y1\n"
    ),
    ("220", "75"),
)

check(
    "START_PRINT sin NOZZLETEMPERATURE usa el M104 disponible",
    resolver(
        "M104 S150\n"
        "START_PRINT NOZZLE=0.4 BEDTEMPERATURE=75 LAYERCOUNT=10\n"
        "G1 X1 Y1\n"
    ),
    ("150", "75"),
)

check(
    "sin ninguna pista usa 200/60",
    resolver("G1 X1 Y1\n"),
    ("200", "60"),
)

print()
print(f"Resultado: {PASS} OK, {FAIL} FAIL")
sys.exit(0 if FAIL == 0 else 1)
