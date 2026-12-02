import csv
import os
import threading
from pathlib import Path
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, FileResponse
from pydantic import BaseModel, Field, field_validator
import uvicorn

app = FastAPI(title="CiberWariior - Terminal de Autoreserva")

RUTA_CSV = Path(__file__).resolve().parent / "usuarios.csv"
LOCK_CSV = threading.Lock()
API_AUTH = "https://ccsvc1.unsaac.edu.pe:8000/api"

# ==============================================================================
# CONFIGURA AQUÍ TU NÚMERO DE WHATSAPP (Código Perú 51 + tus 9 dígitos)
# Ejemplo: "51984123456"
# ==============================================================================
NUMERO_WHATSAPP = "51943069184" 
COSTO_SERVICIO = "10.00"


def inicializar_csv():
    if not RUTA_CSV.exists() or RUTA_CSV.stat().st_size == 0:
        with open(RUTA_CSV, "w", encoding="utf-8", newline="") as f:
            f.write("codigo,password,nombre\n")


inicializar_csv()


def obtener_codigos_registrados() -> set[str]:
    if not RUTA_CSV.exists():
        return set()
    codigos = set()
    with open(RUTA_CSV, "r", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        for i, fila in enumerate(reader):
            if i == 0 or not fila:
                continue
            cod = fila[0].strip()
            if cod:
                codigos.add(cod)
    return codigos


async def verificar_credenciales_unsaac(codigo: str, password: str) -> tuple[bool, str]:
    try:
        async with httpx.AsyncClient(timeout=7.0, verify=False) as client:
            r = await client.post(
                f"{API_AUTH}/autenticaralumno",
                json={"username": codigo, "password": password},
            )
            if r.status_code == 200:
                data = r.json()
                if data.get("token") or data.get("tokenJwt"):
                    return True, "Credenciales certificadas por la universidad."
                return False, "El portal institucional denegó el token de sesión."
            elif r.status_code in (400, 401, 403):
                return False, "Código institucional o contraseña incorrectos."
            elif r.status_code == 429:
                return False, "Nodo UNSAAC saturado temporalmente. Reintenta en 1 min."
            else:
                return False, f"Error imprevisto en el servidor universitario (HTTP {r.status_code})."
    except httpx.TimeoutException:
        return False, "Tiempo de espera agotado con la plataforma UNSAAC."
    except Exception as e:
        return False, f"Fallo de conexión externa: {type(e).__name__}"


class SolicitudRegistro(BaseModel):
    codigo: str = Field(..., description="Código universitario de 6 dígitos")
    password: str = Field(..., min_length=4, description="Contraseña institucional")
    nombre: str = Field(default="", description="Nombre o alias")

    @field_validator("codigo")
    @classmethod
    def validar_codigo(cls, v: str) -> str:
        v = v.strip()
        if not v.isdigit() or len(v) != 6:
            raise ValueError("El código debe contener obligatoriamente 6 dígitos numéricos.")
        return v

    @field_validator("password")
    @classmethod
    def validar_password(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 4:
            raise ValueError("Contraseña demasiado corta.")
        if "," in v or "\n" in v:
            raise ValueError("La contraseña no puede poseer comas ni saltos de línea.")
        return v

    @field_validator("nombre")
    @classmethod
    def limpiar_nombre(cls, v: str) -> str:
        v = v.strip().replace(",", " ").replace(";", " ")
        return v[:35]


class SolicitudEliminar(BaseModel):
    codigo: str


@app.post("/api/registrar")
async def registrar_usuario(datos: SolicitudRegistro):
    with LOCK_CSV:
        inicializar_csv()
        codigos_existentes = obtener_codigos_registrados()

    if datos.codigo in codigos_existentes:
        raise HTTPException(
            status_code=400,
            detail=f"El código {datos.codigo} ya se encuentra cargado en el clúster.",
        )

    valido, mensaje_error = await verificar_credenciales_unsaac(datos.codigo, datos.password)
    if not valido:
        raise HTTPException(
            status_code=401,
            detail=mensaje_error,
        )

    with LOCK_CSV:
        nombre_final = datos.nombre if datos.nombre else f"Alumno_{datos.codigo}"
        with open(RUTA_CSV, "a", encoding="utf-8", newline="") as f:
            f.write(f"{datos.codigo},{datos.password},{nombre_final}\n")

    return {
        "ok": True,
        "codigo": datos.codigo,
        "nombre": nombre_final,
        "telefono_wa": NUMERO_WHATSAPP,
        "costo": COSTO_SERVICIO,
    }


@app.post("/api/eliminar")
async def eliminar_usuario(datos: SolicitudEliminar):
    codigo = datos.codigo.strip()
    with LOCK_CSV:
        if not RUTA_CSV.exists():
            raise HTTPException(status_code=404, detail="Archivo de datos no encontrado.")

        filas_nuevas = []
        encontrado = False
        with open(RUTA_CSV, "r", encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            for i, fila in enumerate(reader):
                if not fila:
                    continue
                if i == 0 and "codigo" in fila[0].lower():
                    filas_nuevas.append(fila)
                    continue
                if fila[0].strip() == codigo:
                    encontrado = True
                else:
                    filas_nuevas.append(fila)

        if not encontrado:
            raise HTTPException(status_code=404, detail=f"El registro {codigo} no existe.")

        with open(RUTA_CSV, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerows(filas_nuevas)

    return {"ok": True, "mensaje": f"Alumno [{codigo}] desvinculado con éxito."}


@app.get("/descargar-csv")
def descargar_csv():
    if not RUTA_CSV.exists():
        raise HTTPException(status_code=404, detail="Archivo usuarios.csv vacío o inexistente.")
    return FileResponse(
        path=RUTA_CSV,
        filename="usuarios.csv",
        media_type="text/csv",
    )


@app.get("/ver", response_class=HTMLResponse)
def ver_usuarios():
    """Panel de administración CiberWariior."""
    if not RUTA_CSV.exists():
        return "<h2 style='color:#00f0ff;text-align:center;font-family:sans-serif;'>No hay registros aún.</h2>"

    filas_html = ""
    total = 0
    with open(RUTA_CSV, "r", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        for i, fila in enumerate(reader):
            if i == 0 or not fila:
                continue
            total += 1
            codigo = fila[0].strip()
            nombre = fila[2].strip() if len(fila) > 2 else "Sin nombre"
            filas_html += f"""
            <tr id="fila-{codigo}">
                <td style='padding: 12px 14px; border-bottom: 1px solid #1a2333; color: #64748b; font-family: "Share Tech Mono", monospace;'>#{total:02d}</td>
                <td style='padding: 12px 14px; border-bottom: 1px solid #1a2333; font-weight: 700; color: #00f0ff; font-family: "Share Tech Mono", monospace;'>{codigo}</td>
                <td style='padding: 12px 14px; border-bottom: 1px solid #1a2333; color: #f1f5f9; font-weight: 500;'>{nombre}</td>
                <td style='padding: 12px 14px; border-bottom: 1px solid #1a2333; text-align: center;'>
                    <button onclick="eliminarAlumno('{codigo}')" class="btn-del">DEL</button>
                </td>
            </tr>
            """

    return f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>CiberWariior // Consola de Control</title>
        <link href="https://fonts.googleapis.com/css2?family=Orbitron:wght@400;700;900&family=Share+Tech+Mono&display=swap" rel="stylesheet">
        <style>
            * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: 'Share Tech Mono', monospace; }}
            body {{ background: #050814; color: #f8fafc; padding: 30px 16px; min-height: 100vh; background-image: radial-gradient(circle at 50% 0%, rgba(0, 240, 255, 0.05) 0%, transparent 50%); }}
            .container {{ max-width: 760px; margin: 0 auto; background: #0a1122; border-radius: 14px; padding: 26px; border: 1px solid #1a2333; box-shadow: 0 20px 40px rgba(0,0,0,0.8), 0 0 20px rgba(0,240,255,0.1); }}
            .header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #1a2333; padding-bottom: 18px; margin-bottom: 20px; }}
            .brand {{ font-family: 'Orbitron', sans-serif; font-size: 1.15rem; font-weight: 900; letter-spacing: 2px; color: #00f0ff; display: flex; align-items: center; gap: 8px; text-shadow: 0 0 10px rgba(0,240,255,0.3); }}
            .badge-counter {{ background: rgba(0, 240, 255, 0.05); color: #00f0ff; padding: 5px 14px; border-radius: 20px; font-weight: 700; font-size: 0.85rem; border: 1px solid rgba(0, 240, 255, 0.3); font-family: 'Share Tech Mono', monospace; }}
            table {{ width: 100%; border-collapse: collapse; }}
            th {{ background: #070c19; color: #64748b; font-size: 0.75rem; text-transform: uppercase; letter-spacing: 1px; padding: 12px 14px; text-align: left; }}
            th:first-child {{ border-top-left-radius: 8px; }}
            th:last-child {{ border-top-right-radius: 8px; text-align: center; }}
            .btn-del {{ background: rgba(239, 68, 68, 0.1); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.3); padding: 5px 10px; border-radius: 6px; cursor: pointer; font-size: 0.75rem; font-weight: 700; transition: 0.2s; font-family: 'Share Tech Mono', monospace; }}
            .btn-del:hover {{ background: #ef4444; color: #fff; box-shadow: 0 0 10px rgba(239,68,68,0.5); }}
            .actions {{ margin-top: 24px; display: flex; gap: 12px; }}
            .btn {{ flex: 1; text-align: center; padding: 12px; border-radius: 8px; font-weight: 700; text-decoration: none; font-size: 0.88rem; transition: 0.2s; font-family: 'Orbitron', sans-serif; letter-spacing: 1px; }}
            .btn-download {{ background: rgba(0, 240, 255, 0.1); color: #00f0ff; border: 1px solid rgba(0, 240, 255, 0.4); }}
            .btn-download:hover {{ background: #00f0ff; color: #000; box-shadow: 0 0 15px rgba(0,240,255,0.4); }}
            .btn-reg {{ background: #1a2333; color: #cbd5e1; border: 1px solid #334155; }}
            .btn-reg:hover {{ background: #27354f; color: #fff; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <div class="brand">
                    <span>⚡ CIBERWARIIOR</span>
                    <span style="font-size: 0.75rem; color: #64748b; font-weight: normal; font-family:'Share Tech Mono', monospace;">| PANEL MAESTRO V.2026</span>
                </div>
                <span class="badge-counter">NODOS ACTIVOS: {total}</span>
            </div>
            <table>
                <thead>
                    <tr>
                        <th style="width: 60px;">ID</th>
                        <th style="width: 130px;">CÓDIGO</th>
                        <th>ESTUDIANTE / ALIAS</th>
                        <th style="width: 80px; text-align:center;">ACCIÓN</th>
                    </tr>
                </thead>
                <tbody>
                    {filas_html if total > 0 else '<tr><td colspan="4" style="text-align:center; padding:30px; color:#475569;">No hay inscripciones registradas en la base de datos.</td></tr>'}
                </tbody>
            </table>
            <div class="actions">
                <a href="/descargar-csv" class="btn btn-download">📥 DESCARGAR CSV DE CARGA</a>
                <a href="/" class="btn btn-reg">➕ AGREGAR OTRO</a>
            </div>
        </div>

        <script>
            async function eliminarAlumno(codigo) {{
                if (!confirm(`¿Confirmas la baja del código [${{codigo}}] del nodo de inyección?`)) return;
                try {{
                    const res = await fetch('/api/eliminar', {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ codigo: codigo }})
                    }});
                    const data = await res.json();
                    if (res.ok) {{
                        const fila = document.getElementById(`fila-${{codigo}}`);
                        if (fila) fila.remove();
                        location.reload();
                    }} else {{
                        alert(data.detail || 'Fallo de operación.');
                    }}
                }} catch (e) {{
                    alert('Error de enlace.');
                }}
            }}
        </script>
    </body>
    </html>
    """


@app.get("/", response_class=HTMLResponse)
def index():
    return """
<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
    <title>CiberWariior • Protocolo de Reserva UNSAAC 2026</title>
    
    <!-- Fuentes futuristas -->
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Orbitron:wght@500;700;900&family=Share+Tech+Mono&display=swap" rel="stylesheet">

    <style>
        :root {
            --bg: #050814;
            --surface: rgba(10, 17, 34, 0.85);
            --surface-border: #1a2333;
            --primary: #00f0ff;
            --primary-glow: rgba(0, 240, 255, 0.25);
            --accent: #10b981;
            --danger: #ef4444;
            --text-main: #f8fafc;
            --text-muted: #94a3b8;
        }

        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
            -webkit-tap-highlight-color: transparent;
        }

        body {
            background-color: var(--bg);
            background-image: 
                linear-gradient(rgba(26, 35, 51, 0.3) 1px, transparent 1px),
                linear-gradient(90deg, rgba(26, 35, 51, 0.3) 1px, transparent 1px),
                radial-gradient(circle at 50% 0%, rgba(0, 240, 255, 0.1) 0%, transparent 60%);
            background-size: 40px 40px, 40px 40px, 100% 100%;
            color: var(--text-main);
            min-height: 100vh;
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 16px;
            font-family: 'Share Tech Mono', monospace;
        }

        .terminal-wrapper {
            background: var(--surface);
            backdrop-filter: blur(16px);
            -webkit-backdrop-filter: blur(16px);
            border: 1px solid var(--surface-border);
            border-radius: 16px;
            width: 100%;
            max-width: 440px;
            padding: 28px 24px;
            box-shadow: 0 25px 60px -12px rgba(0, 0, 0, 0.9), 0 0 30px rgba(0, 240, 255, 0.05);
            position: relative;
            overflow: hidden;
        }

        /* Línea superior de energía */
        .terminal-wrapper::before {
            content: "";
            position: absolute;
            top: 0;
            left: 0;
            right: 0;
            height: 2px;
            background: linear-gradient(90deg, transparent, var(--primary), transparent);
            animation: scan 3s infinite linear;
        }

        /* Encabezado CiberWariiior */
        .brand-header {
            text-align: center;
            margin-bottom: 24px;
        }

        .status-pill {
            display: inline-flex;
            align-items: center;
            gap: 8px;
            background: rgba(0, 240, 255, 0.05);
            border: 1px solid rgba(0, 240, 255, 0.2);
            padding: 6px 14px;
            border-radius: 9999px;
            font-size: 0.75rem;
            color: var(--primary);
            letter-spacing: 1px;
            margin-bottom: 12px;
            text-transform: uppercase;
            box-shadow: 0 0 10px rgba(0, 240, 255, 0.1);
        }

        .status-dot {
            width: 8px;
            height: 8px;
            background: var(--primary);
            border-radius: 50%;
            box-shadow: 0 0 10px var(--primary);
            animation: pulse 1.5s infinite;
        }

        .brand-title {
            font-family: 'Orbitron', sans-serif;
            font-size: 1.8rem;
            font-weight: 900;
            letter-spacing: 3px;
            color: #fff;
            text-transform: uppercase;
            text-shadow: 0 0 15px var(--primary-glow);
            margin-bottom: 4px;
        }

        .brand-subtitle {
            font-size: 0.8rem;
            color: var(--text-muted);
            letter-spacing: 1px;
            text-transform: uppercase;
        }

        /* Formulario */
        .form-group {
            margin-bottom: 18px;
            position: relative;
        }

        .field-label {
            display: block;
            font-size: 0.8rem;
            font-weight: 700;
            letter-spacing: 1px;
            color: var(--primary);
            margin-bottom: 6px;
            text-transform: uppercase;
        }

        .input-box {
            position: relative;
        }

        input {
            width: 100%;
            background: rgba(5, 8, 20, 0.7);
            border: 1px solid #22304a;
            color: #fff;
            padding: 13px 14px;
            border-radius: 8px;
            font-size: 1rem;
            font-family: 'Share Tech Mono', monospace;
            outline: none;
            transition: all 0.3s ease;
        }

        input:focus {
            border-color: var(--primary);
            box-shadow: 0 0 0 3px rgba(0, 240, 255, 0.15), inset 0 0 10px rgba(0, 240, 255, 0.05);
            background: rgba(10, 17, 34, 0.9);
        }

        .input-hint {
            display: flex;
            justify-content: space-between;
            font-size: 0.7rem;
            color: #64748b;
            margin-top: 5px;
            letter-spacing: 0.5px;
        }

        .pwd-toggle {
            position: absolute;
            right: 12px;
            top: 50%;
            transform: translateY(-50%);
            background: transparent;
            border: none;
            color: var(--primary);
            cursor: pointer;
            font-size: 0.75rem;
            font-weight: 700;
            padding: 4px 6px;
            font-family: 'Orbitron', sans-serif;
            opacity: 0.7;
            transition: 0.2s;
        }

        .pwd-toggle:hover {
            opacity: 1;
            text-shadow: 0 0 8px var(--primary);
        }

        /* Botón de Enviar con efecto de escaneo */
        .btn-submit {
            width: 100%;
            background: transparent;
            border: 1px solid var(--primary);
            color: var(--primary);
            padding: 14px;
            border-radius: 8px;
            font-size: 0.95rem;
            font-weight: 700;
            font-family: 'Orbitron', sans-serif;
            letter-spacing: 2px;
            cursor: pointer;
            text-transform: uppercase;
            transition: all 0.3s ease;
            position: relative;
            overflow: hidden;
            margin-top: 10px;
            box-shadow: 0 0 15px rgba(0, 240, 255, 0.1);
        }

        .btn-submit::before {
            content: '';
            position: absolute;
            top: 0; left: -100%; width: 100%; height: 100%;
            background: linear-gradient(90deg, transparent, rgba(0, 240, 255, 0.2), transparent);
            transition: 0.5s;
        }

        .btn-submit:hover::before {
            left: 100%;
        }

        .btn-submit:hover:not(:disabled) {
            background: var(--primary);
            color: #000;
            box-shadow: 0 0 25px var(--primary-glow);
        }

        .btn-submit:disabled {
            opacity: 0.5;
            cursor: not-allowed;
            border-color: #64748b;
            color: #64748b;
            box-shadow: none;
        }

        /* Consola de errores */
        .console-status {
            margin-top: 16px;
            padding: 12px 14px;
            border-radius: 8px;
            font-size: 0.82rem;
            line-height: 1.4;
            display: none;
            border-left: 3px solid transparent;
        }

        .status-error {
            background: rgba(239, 68, 68, 0.1);
            border-left-color: var(--danger);
            color: #fca5a5;
        }

        .status-warn {
            background: rgba(245, 158, 11, 0.1);
            border-left-color: #f59e0b;
            color: #fde68a;
        }

        /* PANTALLA ÉXITO / VOUCHER */
        #pantallaExito {
            display: none;
            animation: fadeIn 0.4s ease forwards;
        }

        .ticket-box {
            background: linear-gradient(180deg, rgba(10,17,34,0.9) 0%, rgba(5,8,20,0.9) 100%);
            border: 1px dashed #2a3a55;
            border-radius: 12px;
            padding: 24px 20px;
            text-align: center;
            margin-bottom: 20px;
            position: relative;
            box-shadow: inset 0 0 20px rgba(0,0,0,0.5);
        }

        .ticket-box::after {
            content: 'SECURE PASS';
            position: absolute;
            bottom: 10px;
            right: 15px;
            font-size: 0.6rem;
            color: rgba(0, 240, 255, 0.2);
            font-family: 'Orbitron', sans-serif;
            letter-spacing: 2px;
            transform: rotate(-90deg);
            transform-origin: right bottom;
        }

        .ticket-seal {
            font-family: 'Orbitron', sans-serif;
            font-size: 2.2rem;
            font-weight: 900;
            letter-spacing: 4px;
            color: var(--accent);
            text-shadow: 0 0 20px rgba(16, 185, 129, 0.6);
            margin-bottom: 10px;
        }

        .ticket-info {
            font-size: 0.9rem;
            color: #cbd5e1;
            margin-bottom: 16px;
            line-height: 1.6;
        }

        .ticket-info strong {
            color: var(--primary);
            font-size: 1.05rem;
        }

        .deuda-banner {
            background: rgba(239, 68, 68, 0.08);
            border: 1px solid rgba(239, 68, 68, 0.3);
            border-left: 4px solid var(--danger);
            border-radius: 6px;
            padding: 14px;
            text-align: left;
            margin-top: 15px;
        }

        .deuda-banner-title {
            color: var(--danger);
            font-family: 'Orbitron', sans-serif;
            font-size: 0.75rem;
            font-weight: 700;
            letter-spacing: 1px;
            margin-bottom: 6px;
            display: flex;
            align-items: center;
            gap: 6px;
        }

        .deuda-banner-title::before {
            content: '⚠️';
            font-size: 1rem;
        }

        .deuda-banner-text {
            font-size: 0.8rem;
            color: #fecaca;
            line-height: 1.5;
        }

        /* Botón Whatsapp */
        .btn-whatsapp {
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            width: 100%;
            background: #25d366;
            color: #042f1a;
            padding: 14px;
            border-radius: 8px;
            font-size: 0.9rem;
            font-weight: 700;
            font-family: 'Orbitron', sans-serif;
            text-decoration: none;
            text-transform: uppercase;
            letter-spacing: 1px;
            transition: all 0.2s ease;
            box-shadow: 0 0 20px rgba(37, 211, 102, 0.3);
            margin-bottom: 12px;
        }

        .btn-whatsapp:hover {
            filter: brightness(1.15);
            transform: scale(1.02);
            box-shadow: 0 0 30px rgba(37, 211, 102, 0.5);
        }

        .btn-reintentar {
            width: 100%;
            background: transparent;
            border: 1px solid #334155;
            color: #94a3b8;
            padding: 12px;
            border-radius: 8px;
            font-size: 0.8rem;
            font-family: 'Orbitron', sans-serif;
            font-weight: 700;
            letter-spacing: 1px;
            cursor: pointer;
            transition: all 0.2s ease;
            text-transform: uppercase;
        }

        .btn-reintentar:hover {
            background: rgba(51, 65, 85, 0.3);
            color: #fff;
            border-color: #64748b;
        }

        @keyframes pulse {
            0% { transform: scale(0.9); opacity: 0.8; box-shadow: 0 0 0 0 rgba(0, 240, 255, 0.7); }
            50% { transform: scale(1.1); opacity: 1; box-shadow: 0 0 0 6px rgba(0, 240, 255, 0); }
            100% { transform: scale(0.9); opacity: 0.8; box-shadow: 0 0 0 0 rgba(0, 240, 255, 0); }
        }

        @keyframes scan {
            0% { transform: translateX(-100%); }
            100% { transform: translateX(100%); }
        }

        @keyframes fadeIn {
            from { opacity: 0; transform: translateY(10px); }
            to { opacity: 1; transform: translateY(0); }
        }
    </style>
</head>
<body>
    <div class="terminal-wrapper">
        <!-- VISTA FORMULARIO -->
        <div id="vistaFormulario">
            <div class="brand-header">
                <div class="status-pill">
                    <span class="status-dot"></span>
                    <span>SISTEMA EN LÍNEA // V.2026</span>
                </div>
                <h1 class="brand-title">CIBERWARIIOR</h1>
                <p class="brand-subtitle">Módulo de Autoreserva UNSAAC</p>
            </div>

            <form id="formulario" onsubmit="procesarInscripcion(event)">
                <div class="form-group">
                    <label class="field-label" for="codigo">CÓDIGO UNIVERSITARIO</label>
                    <div class="input-box">
                        <input type="text" id="codigo" maxlength="6" inputmode="numeric" placeholder="Ej: 261850" required oninput="filtrarCodigo(this)">
                    </div>
                    <div class="input-hint">
                        <span>[ REQUIERE 6 DÍGITOS ]</span>
                        <span id="charCounter">0/6</span>
                    </div>
                </div>

                <div class="form-group">
                    <label class="field-label" for="password">CONTRASEÑA PORTAL</label>
                    <div class="input-box">
                        <input type="password" id="password" placeholder="••••••••" required minlength="4">
                        <button type="button" class="pwd-toggle" onclick="togglePasswordVisibility()">VER</button>
                    </div>
                    <div class="input-hint">
                        <span>[ HANDSHAKE SSL DIRECTO ]</span>
                    </div>
                </div>

                <div class="form-group">
                    <label class="field-label" for="nombre">NOMBRE / ALIAS (OPCIONAL)</label>
                    <div class="input-box">
                        <input type="text" id="nombre" placeholder="Ej: Sebastian" autocomplete="off">
                    </div>
                </div>

                <button type="submit" id="btnSubmit" class="btn-submit">
                    VERIFICAR Y REGISTRAR
                </button>
            </form>

            <div id="statusConsole" class="console-status"></div>
        </div>

        <!-- VISTA ÉXITO / VOUCHER -->
        <div id="pantallaExito">
            <div class="brand-header" style="margin-bottom: 15px;">
                <div class="status-pill" style="background:rgba(16,185,129,0.1); border-color:rgba(16,185,129,0.4); color:var(--accent);">
                    <span class="status-dot" style="background:var(--accent); box-shadow:0 0 10px var(--accent);"></span>
                    <span>ACCESO CONCEDIDO</span>
                </div>
            </div>

            <div class="ticket-box">
                <div class="ticket-seal">REGISTRADO</div>
                <div class="ticket-info">
                    ESTUDIANTE: <strong id="lblNombre">--</strong><br>
                    CÓDIGO: <strong id="lblCodigo">--</strong>
                </div>

                <div class="deuda-banner">
                    <div class="deuda-banner-title">COMPROMISO DE PAGO OBLIGATORIO</div>
                    <div class="deuda-banner-text">
                        Mantienes una deuda de <strong>S/ 10.00</strong> por la gestión del sistema. El pago se efectúa <strong>antes o después de confirmada tu vacante</strong>. 
                        <br><br>
                        <strong style="color:#fff;">De no realizar el pago, tus datos serán eliminados del sistema, perderás tu reserva y estarás expuesto a la desmatriculación del semestre.</strong>
                        <br><br>
                        Envía el mensaje de WhatsApp para activar tu cupo de forma inmediata.
                    </div>
                </div>
            </div>

            <a href="#" id="btnWa" target="_blank" class="btn-whatsapp">
                📲 ENVIAR CONFIRMACIÓN
            </a>

            <button onclick="registrarNuevo()" class="btn-reintentar">
                🔄 REGISTRAR A OTRA PERSONA
            </button>
        </div>
    </div>

    <script>
        function filtrarCodigo(el) {
            el.value = el.value.replace(/[^0-9]/g, '');
            document.getElementById('charCounter').innerText = `${el.value.length}/6`;
        }

        function togglePasswordVisibility() {
            const pwd = document.getElementById('password');
            const btn = event.target;
            if (pwd.type === 'password') {
                pwd.type = 'text';
                btn.innerText = 'OCULTAR';
            } else {
                pwd.type = 'password';
                btn.innerText = 'VER';
            }
        }

        async function procesarInscripcion(e) {
            e.preventDefault();
            const btn = document.getElementById('btnSubmit');
            const consoleBox = document.getElementById('statusConsole');
            const codigo = document.getElementById('codigo').value.trim();
            const password = document.getElementById('password').value.trim();
            const nombre = document.getElementById('nombre').value.trim();

            if (codigo.length !== 6) {
                lanzarAlerta('status-error', 'ERR_01: El código debe tener exactamente 6 dígitos.');
                return;
            }

            btn.disabled = true;
            btn.innerText = 'AUTENTICANDO...';
            consoleBox.style.display = 'none';

            try {
                const res = await fetch('/api/registrar', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ codigo, password, nombre })
                });

                const data = await res.json();

                if (res.ok) {
                    const mensajeWa = `Hola, ya me registré en el sistema de auto-reserva del comedor UNSAAC.%0A%0A` +
                                      `📌 *Código:* ${data.codigo}%0A` +
                                      `👤 *Estudiante:* ${data.nombre}%0A` +
                                      `⚡ *ESTADO:* REGISTRADO%0A%0A` +
                                      `Tengo presente la deuda de S/ ${data.costo} que abonaré antes o después de concretar la reserva. Adjunto esta confirmación para validar mi cupo y evitar sanciones.`;

                    const linkWhatsapp = `https://wa.me/${data.telefono_wa}?text=${mensajeWa}`;

                    // Intento de apertura automática
                    window.open(linkWhatsapp, '_blank');

                    // Despliegue de credencial
                    document.getElementById('lblNombre').innerText = data.nombre;
                    document.getElementById('lblCodigo').innerText = data.codigo;
                    document.getElementById('btnWa').href = linkWhatsapp;

                    document.getElementById('vistaFormulario').style.display = 'none';
                    document.getElementById('pantallaExito').style.display = 'block';
                } else if (res.status === 400 && data.detail && data.detail.includes('ya se encuentra cargado')) {
                    lanzarAlerta('status-warn', `ERR_02: ${data.detail}`);
                } else {
                    lanzarAlerta('status-error', `ERR_03: ${data.detail || 'Fallo al autenticar credenciales.'}`);
                }
            } catch (err) {
                lanzarAlerta('status-error', 'ERR_04: Error de comunicación con los nodos del servidor.');
            } finally {
                btn.disabled = false;
                btn.innerText = 'VERIFICAR Y REGISTRAR';
            }
        }

        function lanzarAlerta(clase, texto) {
            const consoleBox = document.getElementById('statusConsole');
            consoleBox.className = `console-status ${clase}`;
            consoleBox.innerText = texto;
            consoleBox.style.display = 'block';
        }

        function registrarNuevo() {
            document.getElementById('formulario').reset();
            document.getElementById('charCounter').innerText = '0/6';
            document.getElementById('pantallaExito').style.display = 'none';
            document.getElementById('vistaFormulario').style.display = 'block';
        }
    </script>
</body>
</html>
    """


if __name__ == "__main__":
    puerto = int(os.environ.get("PORT", 8080))
    print(f"Servidor CiberWariior iniciado en puerto {puerto}")
    uvicorn.run("registro_web:app", host="0.0.0.0", port=puerto)
