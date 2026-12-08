import sys
import os
import re
import logging
import requests
from datetime import datetime

# --- CONFIGURACIÓN ---
PRINTER_DATA_DIR = os.environ.get("PLR_PRINTER_DATA_DIR", "/home/pi/printer_data/gcodes")
MOONRAKER_URL = os.environ.get("PLR_MOONRAKER_URL", "http://127.0.0.1:7125/printer/gcode/script")

NOZZLE_TEMP_RE = r'M10[49].*?S([1-9]\d*(?:\.\d+)?)'
BED_TEMP_RE = r'M1[49]0.*?S([1-9]\d*(?:\.\d+)?)'

logging.basicConfig(level=logging.INFO, format="%(asctime)s [PLR] %(levelname)s: %(message)s")
logger = logging.getLogger("plr_resume")

def alinear_byte_a_inicio_linea(fullpath, byte_pos):
    try:
        with open(fullpath, 'rb') as f:
            if byte_pos <= 0: return 0
            current_pos = byte_pos
            f.seek(current_pos)
            while current_pos > 0:
                f.seek(current_pos - 1)
                char = f.read(1)
                if char in (b'\n', b'\r'):
                    return current_pos
                current_pos -= 1
            return 0
    except Exception as e:
        logger.error("Error alineando byte a inicio de línea: %s", e)
        return byte_pos

def obtener_proximo_movimiento(fullpath, byte_pos):
    try:
        with open(fullpath, 'rb') as f:
            f.seek(byte_pos)
            future_data = f.read(1048576).decode('utf-8', errors='ignore')
            next_move = re.search(
                r'^G[01]\b.*(?:X[-+]?\d*\.?\d+|Y[-+]?\d*\.?\d+)',
                future_data,
                re.MULTILINE,
            )
            if next_move:
                line = next_move.group(0)
                x_match = re.search(r'X([-+]?\d*\.?\d*)', line)
                y_match = re.search(r'Y([-+]?\d*\.?\d*)', line)
                target = ""
                if x_match: target += f" X{x_match.group(1)}"
                if y_match: target += f" Y{y_match.group(1)}"
                return target
    except Exception as e:
        logger.error("Error obteniendo próximo movimiento: %s", e)
    return ""

def extraer_todos_los_bloques(fullpath, start_pattern, end_pattern, max_bytes=20000000):
    bloques = []
    try:
        with open(fullpath, 'rb') as f:
            content = f.read(max_bytes).decode('utf-8', errors='ignore')
            regex = f"{re.escape(start_pattern)}.*?{re.escape(end_pattern)}"
            matches = re.finditer(regex, content, re.DOTALL)
            for match in matches:
                bloques.append(match.group(0))
        return "\n".join(bloques) + "\n" if bloques else ""
    except Exception as e:
        logger.error("Error extrayendo bloques (%s -> %s): %s", start_pattern, end_pattern, e)
        return ""

def extraer_lineas_grep(fullpath, pattern, max_bytes=20000000):
    try:
        with open(fullpath, 'rb') as f:
            content = f.read(max_bytes).decode('utf-8', errors='ignore')
            lines = re.findall(f".*{re.escape(pattern)}.*", content)
            return "\n".join(lines) + "\n" if lines else ""
    except Exception as e:
        logger.error("Error extrayendo líneas con patrón '%s': %s", pattern, e)
        return ""

def buscar_desde_principio(fullpath, regex, max_bytes=150000, default=""):
    try:
        regex_compiled = re.compile(regex, re.MULTILINE)
        with open(fullpath, 'rb') as f:
            chunk = f.read(max_bytes).decode('utf-8', errors='ignore')
            match = regex_compiled.search(chunk)
            return match.group(0).strip() if match else default
    except Exception as e:
        logger.error("Error buscando desde principio con regex '%s': %s", regex, e)
        return default

def buscar_desde_elfinal(fullpath, regex, max_bytes=1000000, default="250"):
    try:
        regex_compiled = re.compile(regex, re.MULTILINE)
        with open(fullpath, 'rb') as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            leer_desde = max(0, file_size - max_bytes)
            f.seek(leer_desde)
            chunk = f.read().decode('utf-8', errors='ignore')
            matches = list(regex_compiled.finditer(chunk))
            if matches:
                return matches[-1].group(0).strip()
    except Exception as e:
        logger.error("Error buscando desde el final con regex '%s': %s", regex, e)
    return default

def buscar_ultimo_estado_rango(fullpath, desde, hasta, regex, default=""):
    """Ultima coincidencia de `regex` que empieza en [desde, hasta).

    Lee hacia atras en bloques de 64 KB con 4 KB de solape, de modo que una
    linea que cae justo en el limite de un bloque tambien se encuentra.
    """
    regex_compiled = re.compile(
        regex.encode('utf-8') if isinstance(regex, str) else regex,
        re.MULTILINE,
    )
    chunk_size = 65536
    overlap = 4096
    desde = max(0, int(desde))
    hasta = max(0, int(hasta))
    current_end = hasta
    try:
        with open(fullpath, 'rb') as f:
            while current_end > desde:
                chunk_start = max(desde, current_end - chunk_size)
                f.seek(chunk_start)
                data = f.read(current_end - chunk_start + overlap)
                matches = [
                    m for m in regex_compiled.finditer(data)
                    if desde <= chunk_start + m.start() < hasta
                ]
                if matches:
                    return matches[-1].group(0).decode(
                        'utf-8', errors='ignore').strip()
                current_end = chunk_start
    except Exception as e:
        logger.error("Error buscando ultimo estado con regex '%s': %s", regex, e)
    return default

def buscar_ultimo_estado(fullpath, start_byte, regex, default=""):
    return buscar_ultimo_estado_rango(fullpath, 0, start_byte, regex, default)

def buscar_start_print(fullpath, hasta, max_bytes=10000000):
    """Devuelve (linea, offset_inicio, offset_fin) del primer START_PRINT.

    Se busca sobre bytes para que los offsets se puedan usar directamente al
    buscar estados en un rango del archivo.
    """
    limite = max(0, min(int(hasta), max_bytes))
    try:
        with open(fullpath, 'rb') as f:
            data = f.read(limite)
        match = re.search(rb'^START_PRINT\s+[^\r\n]*', data, re.MULTILINE)
        if not match:
            return None
        linea = match.group(0).decode('utf-8', errors='ignore').strip()
        return linea, match.start(), match.end()
    except Exception as e:
        logger.error("Error buscando START_PRINT: %s", e)
        return None

def resolver_temperaturas(fullpath, byte_pos):
    """Temperaturas a restaurar.

    Prioridad:
      1. Ultimo M104/M109 (y M140/M190) posterior a START_PRINT.
      2. Parametros NOZZLETEMPERATURE/BEDTEMPERATURE de START_PRINT.
      3. Ultimo M104/M109 (y M140/M190) de todo el prefijo: archivos sin
         START_PRINT o con la linea incompleta.
      4. 200/60, solo si no hay ninguna pista, con aviso en el log.

    Asi un precalentamiento (M104 S150) anterior a START_PRINT no sustituye a
    la temperatura real de impresion.
    """
    def ultimo_numero(texto):
        if not texto:
            return None
        numeros = re.findall(r'(\d+\.?\d*)', texto)
        return numeros[-1] if numeros else None

    extru = cama = None
    start = buscar_start_print(fullpath, byte_pos)
    if start:
        linea, _inicio, fin = start
        extru = ultimo_numero(
            buscar_ultimo_estado_rango(fullpath, fin, byte_pos, NOZZLE_TEMP_RE))
        cama = ultimo_numero(
            buscar_ultimo_estado_rango(fullpath, fin, byte_pos, BED_TEMP_RE))
        if not extru:
            t_match = re.search(r'NOZZLETEMPERATURE=(\d+)', linea)
            if t_match:
                extru = t_match.group(1)
        if not cama:
            b_match = re.search(r'BEDTEMPERATURE=(\d+)', linea)
            if b_match:
                cama = b_match.group(1)

    if not extru:
        extru = ultimo_numero(
            buscar_ultimo_estado_rango(fullpath, 0, byte_pos, NOZZLE_TEMP_RE))
    if not cama:
        cama = ultimo_numero(
            buscar_ultimo_estado_rango(fullpath, 0, byte_pos, BED_TEMP_RE))

    if not extru:
        logger.warning("Sin temperatura de extrusor en el G-code; uso 200 C")
        extru = "200"
    if not cama:
        logger.warning("Sin temperatura de cama en el G-code; uso 60 C")
        cama = "60"

    logger.info("Temperaturas del G-code: extrusor=%s C, cama=%s C", extru, cama)
    return extru, cama


def buscar_z_maxima_hasta_corte(fullpath, byte_pos):
    z_max_encontrada = 0.0
    try:
        with open(fullpath, 'rb') as f:
            contenido_previo = f.read(byte_pos).decode('utf-8', errors='ignore')
            matches = re.findall(r'^G[01]\b.*?Z([0-9.]+)', contenido_previo, re.MULTILINE)
            if matches:
                z_max_encontrada = max(float(z) for z in matches)
    except Exception as e:
        logger.error("Error buscando Z máxima hasta corte: %s", e)
    return z_max_encontrada

def leer_altura_maquina(fullpath):
    """Altura util declarada por el laminador, validada.

    Un `printable_height = 0` en el bloque de ajustes (Orca lo emite para
    perfiles modificados) no puede convertirse en un `G1 Z-2`.
    """
    linea = buscar_desde_elfinal(
        fullpath, r';\s*printable_height\s*=\s*[0-9.]+', default="")
    match = re.search(r'=\s*([0-9.]+)', linea)
    try:
        valor = float(match.group(1)) if match else 260.0
    except (TypeError, ValueError, AttributeError):
        valor = 260.0
    if not 50.0 <= valor <= 1000.0:
        logger.warning(
            "Altura de maquina no valida (%s); uso 260 mm", linea or "sin dato")
        valor = 260.0
    return valor

def calcular_z_segura(z_max_objeto, z_pos, z_max_maquina):
    """Z de elevacion segura antes de hacer homing X/Y.

    Sube 2 mm sobre lo impreso, pero nunca baja de la Z guardada ni supera el
    tope fisico de la maquina (con 0,5 mm de margen).
    """
    objetivo = max(z_max_objeto + 2.0, z_pos + 2.0, 5.0)
    tope = max(z_pos, z_max_maquina - 0.5)
    return min(objetivo, tope)

def generar_archivo_recuperacion(original_fullpath, filename, byte_pos, z_pos, estado, metadatos, z_offset):
    name_part, ext = os.path.splitext(filename)
    sello = datetime.now().strftime("%Y%m%d-%H%M%S")
    recovery_filename = f"{name_part}_recovery_{sello}{ext}"
    recovery_fullpath = os.path.join(PRINTER_DATA_DIR, recovery_filename)

    # Borrado de rescates anteriores sin glob: un nombre con [ * ? en el
    # archivo original no debe coincidir con otros.
    recovery_dir = os.path.dirname(recovery_fullpath) or "."
    recovery_base = os.path.basename(recovery_filename)
    prefijo = os.path.basename(name_part) + "_recovery_"
    try:
        for entrada in os.listdir(recovery_dir):
            if (entrada == recovery_base or not entrada.startswith(prefijo)
                    or not entrada.endswith(ext)):
                continue
            try:
                os.remove(os.path.join(recovery_dir, entrada))
            except OSError:
                pass
    except OSError:
        pass

    byte_limpio = alinear_byte_a_inicio_linea(original_fullpath, byte_pos)

    z_max_maquina = leer_altura_maquina(original_fullpath)

    # Determinar Z_UP real (Techo de todos los objetos impresos)
    z_max_objeto = buscar_z_maxima_hasta_corte(original_fullpath, byte_limpio)
    z_segura = calcular_z_segura(z_max_objeto, z_pos, z_max_maquina)

    target_xy = obtener_proximo_movimiento(original_fullpath, byte_limpio)

    with open(recovery_fullpath, 'w', encoding='utf-8',
              errors='surrogateescape', newline='\n') as out:
        out.write("; ########## METADATA RECOVERY ##########\n")
        out.write(metadatos['headers'] + metadatos['thumbnails'] + metadatos['exclude_objects'])

        out.write("\n; ########## RECOVERY CONFIG ##########\n")
        if estado['tool']: out.write(f"{estado['tool']}\n")
        if estado['filament']: out.write(f"{estado['filament']}\n")
        if estado['total_layer']: out.write(f"{estado['total_layer']}\n")
        if estado['curr_layer']: out.write(f"{estado['curr_layer']}\n")
        if estado['pa']: out.write(f"{estado['pa']}\n")
        if estado.get('velocidad'): out.write(f"{estado['velocidad']}\n")
        if estado['obj_activo'] and metadatos['exclude_objects']:
            out.write(f"{estado['obj_activo']}\n")
        elif estado['obj_activo']:
            logger.warning(
                "EXCLUDE_OBJECT_START sin definiciones; no se restaura el objeto")
        out.write(f"SET_GCODE_OFFSET Z={z_offset}\n")

        out.write(f"_PLR_HOME_SURE Z_UP={z_segura} Z_POS={z_pos} \n")

        # Calentamiento
        out.write(f"{estado['fan']}\n")
        out.write(f"M140 S{estado['temp_cama']}\nM104 S{estado['temp_extru']}\n")
        out.write(f"M190 S{estado['temp_cama']}\nM109 S{estado['temp_extru']}\n")

        out.write("G90 ; Coordenadas Absolutas\n")
        out.write("M83 ; Extrusor Relativo para cebado\n")

        out.write("_PLR_AFTER_RECOVERY_ACTIONS\n")

        # Movimiento en L
        if target_xy:
            out.write(f"G1{target_xy} F6000\n")

        # Descenso a pieza
        out.write(f"G1 Z{z_pos + 2.0} F3000 ; Aproximación rápida\n")
        out.write(f"G1 Z{z_pos} F300 ; Aproximación lenta anti-impacto\n")

        # Sincronización de Extrusión
        if estado['e_mode'] == "M82":
            last_e = buscar_ultimo_estado(original_fullpath, byte_limpio, r'E(\d+\.?\d*)', "0")
            e_match = re.search(r'E(\d+\.?\d*)', last_e)
            e_val = e_match.group(1) if e_match else "0"
            out.write(f"G92 E{e_val}\nM82\n")
        else:
            out.write("G92 E0\nM83\n")

        if estado.get('m220') and estado['m220'] != "100":
            out.write(f"M220 S{estado['m220']} ; Restaurar override de velocidad\n")

        if estado.get('feedrate'):
            out.write(f"G1 F{estado['feedrate']} ; Restaurar feedrate base\n")

        out.write("\n; ########## CONTINUACIÓN ORIGINAL ##########\n")
        with open(original_fullpath, 'rb') as original:
            original.seek(byte_limpio)
            out.write(original.read().decode('utf-8', errors='surrogateescape'))

    return recovery_filename

def main():
    if len(sys.argv) < 5:
        logger.error("Argumentos insuficientes. Uso: plr_resume.py <archivo> <byte_pos> <z_pos> <z_offset>")
        sys.exit(1)

    raw_byte, raw_z, raw_z_offset = sys.argv[-3], sys.argv[-2], sys.argv[-1]
    filename = " ".join(sys.argv[1:-3]).replace('"', '').strip()

    try:
        byte_pos = int(float(raw_byte))
        z_pos = float(raw_z)
        z_offset = float(raw_z_offset)
    except ValueError:
        logger.error("Error convirtiendo parámetros numéricos: byte=%s z=%s z_offset=%s", raw_byte, raw_z, raw_z_offset)
        sys.exit(1)

    fullpath = os.path.join(PRINTER_DATA_DIR, filename)
    if not os.path.exists(fullpath):
        logger.error("Archivo no encontrado: %s", fullpath)
        sys.exit(1)

    logger.info("Procesando recuperación: archivo=%s byte=%d z=%.2f z_offset=%.2f", filename, byte_pos, z_pos, z_offset)
    byte_limpio = alinear_byte_a_inicio_linea(fullpath, byte_pos)
    with open(fullpath, 'rb') as f:
        cabecera = f.read(500000).decode('utf-8', errors='ignore')

    marcas = [
        cabecera.find('SET_PRINT_STATS_INFO CURRENT_LAYER=1'),
        cabecera.find(';LAYER_CHANGE'),
    ]
    marcas = [m for m in marcas if m != -1]

    if marcas:
        min_byte = len(cabecera[:min(marcas)].encode('utf-8'))
        if byte_limpio < min_byte:
            logger.error(
                "El corte es anterior a la primera capa util (byte %d < %d). "
                "No se genera recuperacion: reinicia la impresion.",
                byte_limpio, min_byte,
            )
            sys.exit(2)
            
    metadatos = {
        'headers': extraer_todos_los_bloques(fullpath, "; HEADER_BLOCK_START", "; HEADER_BLOCK_END"),
        'thumbnails': extraer_todos_los_bloques(fullpath, "; THUMBNAIL_BLOCK_START", "; THUMBNAIL_BLOCK_END"),
        'exclude_objects': extraer_lineas_grep(fullpath, "EXCLUDE_OBJECT_DEFINE")
    }

    estado = {
        'total_layer': buscar_desde_principio(fullpath, r'SET_PRINT_STATS_INFO TOTAL_LAYER=\d+', 2000),
        'curr_layer': buscar_ultimo_estado(fullpath, byte_pos, r'SET_PRINT_STATS_INFO CURRENT_LAYER=\d+'),
        'fan': buscar_ultimo_estado(fullpath, byte_pos, r'(M10[67][^;\n\r]*)', "M107"),
        'filament': buscar_ultimo_estado(fullpath, byte_pos, r'ASSERT_ACTIVE_FILAMENT\s+ID=\d+'),
        'pa': buscar_ultimo_estado(fullpath, byte_pos, r'SET_PRESSURE_ADVANCE\s+[^;\n\r]*'),
        'velocidad': buscar_ultimo_estado(fullpath, byte_pos, r'SET_VELOCITY_LIMIT\s+[^;\n\r]*'),
        'obj_activo': buscar_ultimo_estado(fullpath, byte_pos, r'EXCLUDE_OBJECT_START NAME=([^;\n\r]*)'),
        'tool': buscar_ultimo_estado(fullpath, byte_pos, r'^T\d+'),
        'e_mode': buscar_ultimo_estado(fullpath, byte_pos, r'(M8[23])', "M83"),
        'feedrate': buscar_ultimo_estado(fullpath, byte_pos, r'G[0123].*?F(\d+\.?\d*)', ""),
        'm220': buscar_ultimo_estado(fullpath, byte_pos, r'M220\s+S(\d+)', "100"),
    }

    estado['temp_extru'], estado['temp_cama'] = resolver_temperaturas(fullpath, byte_pos)

    if estado.get('feedrate'):
        f_match = re.findall(r'F(\d+\.?\d*)', str(estado['feedrate']))
        estado['feedrate'] = f_match[-1] if f_match else ""

    if estado.get('m220'):
        m_match = re.findall(r'S(\d+)', str(estado['m220']))
        estado['m220'] = m_match[-1] if m_match else "100"
        try:
            if float(estado['m220']) <= 0:
                estado['m220'] = "100"
        except ValueError:
            estado['m220'] = "100"

    start_print = buscar_start_print(fullpath, byte_pos)

    if start_print and not estado["total_layer"]:
        l_match = re.search(r'LAYERCOUNT=(\d+)', start_print[0])
        if l_match:
            estado["total_layer"] = f"SET_PRINT_STATS_INFO TOTAL_LAYER={l_match.group(1)}"

    try:
        rec_file = generar_archivo_recuperacion(
            fullpath, filename, byte_pos, z_pos, estado, metadatos, z_offset)
    except Exception:
        logger.exception("Error generando el archivo de recuperacion")
        sys.exit(1)

    try:
        respuesta = requests.post(
            MOONRAKER_URL,
            json={"script": f'_PLR_AUTO_PRINT_RECOVERY FILE="{rec_file}"'},
            timeout=3,
        )
        respuesta.raise_for_status()
        logger.info("Rescate exitoso: %s", rec_file)
    except requests.exceptions.ReadTimeout:
        # Klipper esta bloqueado ejecutando este mismo script (RUN_SHELL_COMMAND):
        # el comando ya esta encolado y se ejecutara al salir.
        logger.info("Comando encolado (Klipper ocupado con el script): %s", rec_file)
    except Exception as e:
        logger.error("Archivo generado: %s (Error Moonraker: %s)", rec_file, e)
        sys.exit(1)

if __name__ == "__main__":
    main()
