#!/usr/bin/env python3
"""Pruebas de las funciones internas de plr_resume.py, sin impresora.

Cubre los fallos detectados en la revision del 2026-12-08:
  - una linea de estado que cruza el limite de 64 KB,
  - la prioridad de temperaturas (en plr_temp_test.py),
  - la validacion de la altura de maquina y el calculo de Z segura,
  - la busqueda de START_PRINT con offsets en bytes.

Uso: python3 tests/plr_resume_test.py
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


def con_archivo(data: bytes):
    fd, ruta = tempfile.mkstemp(suffix=".gcode")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return ruta
    except Exception:
        os.remove(ruta)
        raise


print("== plr_resume: utilidades ==")

# 1. Una linea que cruza el limite de 64 KB debe encontrarse igual.
data = bytearray(b" " * 200000)
data[0:10] = b"M104 S210\n"
data[134460:134470] = b"M104 S230\n"  # cruza el limite en 200000-65536
ruta = con_archivo(bytes(data))
try:
    check(
        "linea que cruza el limite de 64 KB",
        plr_resume.buscar_ultimo_estado(ruta, 200000, plr_resume.NOZZLE_TEMP_RE),
        "M104 S230",
    )
finally:
    os.remove(ruta)

# 2. El limite inferior del rango tambien se respeta.
ruta = con_archivo(bytes(data))
try:
    check(
        "busqueda con limite inferior",
        plr_resume.buscar_ultimo_estado_rango(
            ruta, 134465, 200000, plr_resume.NOZZLE_TEMP_RE),
        "",
    )
finally:
    os.remove(ruta)

# 3. START_PRINT se localiza con offsets de bytes utilizables.
texto = (
    "; header\n"
    "START_PRINT NOZZLE=0.4 BEDTEMPERATURE=75 NOZZLETEMPERATURE=220 LAYERCOUNT=261\n"
    "G1 X1 Y1\n"
).encode()
ruta = con_archivo(texto)
try:
    linea, inicio, fin = plr_resume.buscar_start_print(ruta, len(texto))
    check("START_PRINT: texto", linea.startswith("START_PRINT NOZZLE=0.4"), True)
    check("START_PRINT: offset inicio", inicio, texto.find(b"START_PRINT"))
    check("START_PRINT: offset fin", fin, inicio + len(linea))
    check("START_PRINT: sin linea", plr_resume.buscar_start_print(ruta, 5), None)
finally:
    os.remove(ruta)

# 4. Altura de maquina: se toma el valor del ultimo ajuste y se valida.
ruta = con_archivo(
    b"; printable_height = 0\nG1 X1 Y1\n; printable_height = 250\nG1 X2 Y2\n")
try:
    check("altura de maquina: ultimo valor", plr_resume.leer_altura_maquina(ruta), 250.0)
finally:
    os.remove(ruta)

ruta = con_archivo(b"; printable_height = 0\nG1 X1 Y1\n")
try:
    check("altura de maquina: 0 no vale", plr_resume.leer_altura_maquina(ruta), 260.0)
finally:
    os.remove(ruta)

ruta = con_archivo(b"; printable_height = 250 ; otra nota 2\n")
try:
    check("altura de maquina: solo el valor del ajuste",
          plr_resume.leer_altura_maquina(ruta), 250.0)
finally:
    os.remove(ruta)

# 5. Z segura: nunca baja de la Z guardada y no pasa del tope fisico.
check("z segura normal", plr_resume.calcular_z_segura(30.0, 30.0, 250.0), 32.0)
check("z segura con Z guardada alta", plr_resume.calcular_z_segura(0.0, 12.0, 250.0), 14.0)
check("z segura cerca del tope", plr_resume.calcular_z_segura(249.0, 249.0, 250.0), 249.5)
check("z segura ya en el tope", plr_resume.calcular_z_segura(249.8, 249.8, 250.0), 249.8)
check("z segura minima", plr_resume.calcular_z_segura(0.0, 0.0, 250.0), 5.0)

# 6. Alineado a inicio de linea.
ruta = con_archivo(b"G1 X1\nG1 X2\n")
try:
    check("alinear byte dentro de linea",
          plr_resume.alinear_byte_a_inicio_linea(ruta, 9), 6)
finally:
    os.remove(ruta)

print()
print(f"Resultado: {PASS} OK, {FAIL} FAIL")
sys.exit(0 if FAIL == 0 else 1)
