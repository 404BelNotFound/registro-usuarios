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
        return "<h2 style='color:#38bdf8;text-align:center;font-family:sans-serif;'>No hay registros aún.</h2>"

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
                <td style='padding: 12px 14px; border-bottom: 1px solid #1e293b; color: #64748b; font-family: monospace;'>#{total:02d}</td>
                <td style='padding: 12px 14px; border-bottom: 1px solid #1e293b; font-weight: 700; color: #38bdf8; font-family: monospace;'>{codigo}</td>
                <td style='padding: 12px 14px; border-bottom: 1px solid #1e293b; color: #f1f5f9; font-weight: 500;'>{nombre}</td>
                <td style='padding: 12px 14px; border-bottom: 1px solid #1e293b; text-align: center;'>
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
        <style>
            * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, monospace; }}
            body {{ background: #060911; color: #f8fafc; padding: 30px 16px; min-height: 100vh; }}
            .container {{ max-width: 760px; margin: 0 auto; background: #0c1220; border-radius: 14px; padding: 26px; border: 1px solid #1e293b; box-shadow: 0 20px 40px rgba(0,0,0,0.8); }}
            .header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #1e293b; padding-bottom: 18px; margin-bottom: 20px; }}
            .brand {{ font-size: 1.15rem; font-weight: 800; letter-spacing: 1.5px; color: #38bdf8; display: flex; align-items: center; gap: 8px; }}
            .badge-counter {{ background: rgba(56, 189, 248, 0.1); color: #38bdf8; padding: 5px 14px; border-radius: 20px; font-weight: 700; font-size: 0.85rem; border: 1px solid rgba(56, 189, 248, 0.3); font-family: monospace; }}
            table {{ width: 100%; border-collapse: collapse; }}
            th {{ background: #10182b; color: #94a3b8; font-size: 0.75rem; text-transform: uppercase; letter-spacing: 1px; padding: 12px 14px; text-align: left; }}
            th:first-child {{ border-top-left-radius: 8px; }}
            th:last-child {{ border-top-right-radius: 8px; text-align: center; }}
            .btn-del {{ background: rgba(239, 68, 68, 0.15); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.4); padding: 5px 10px; border-radius: 6px; cursor: pointer; font-size: 0.75rem; font-weight: 700; transition: 0.2s; }}
            .btn-del:hover {{ background: #ef4444; color: #fff; }}
            .actions {{ margin-top: 24px; display: flex; gap: 12px; }}
            .btn {{ flex: 1; text-align: center; padding: 12px; border-radius: 8px; font-weight: 700; text-decoration: none; font-size: 0.88rem; transition: 0.2s; }}
            .btn-download {{ background: #0284c7; color: #fff; border: 1px solid #38bdf8; }}
            .btn-download:hover {{ background: #0369a1; }}
            .btn-reg {{ background: #1e293b; color: #cbd5e1; border: 1px solid #334155; }}
            .btn-reg:hover {{ background: #334155; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <div class="brand">
                    <span>⚡ CIBERWARIIOR</span>
                    <span style="font-size: 0.75rem; color: #64748b; font-weight: normal;">| PANEL MAESTRO</span>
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
    <title>CiberWariior • Protocolo de Reserva UNSAAC</title>
    <style>
        :root {
            --bg: #070a12;
            --surface: #0e1424;
            --surface-border: #1e2942;
            --primary: #38bdf8;
            --primary-glow: rgba(56, 189, 248, 0.25);
            --accent: #10b981;
            --danger: #ef4444;
            --text-main: #f8fafc;
            --text-muted: #94a3b8;
        }

        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            -webkit-tap-highlight-color: transparent;
        }

        body {
            background-color: var(--bg);
            background-image: 
                radial-gradient(circle at 50% 0%, rgba(14, 165, 233, 0.12) 0%, transparent 60%),
                linear-gradient(180deg, #070a12 0%, #04060a 100%);
            color: var(--text-main);
            min-height: 100vh;
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 16px;
        }

        .terminal-wrapper {
            background: rgba(14, 20, 36, 0.92);
            backdrop-filter: blur(14px);
            border: 1px solid var(--surface-border);
            border-radius: 18px;
            width: 100%;
            max-width: 440px;
            padding: 28px 24px;
            box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.75), 0 0 30px rgba(56, 189, 248, 0.05);
            position: relative;
            overflow: hidden;
        }

        /* Barra decorativa superior */
        .terminal-wrapper::before {
            content: "";
            position: absolute;
            top: 0;
            left: 0;
            right: 0;
            height: 3px;
            background: linear-gradient(90deg, #0284c7, #38bdf8, #818cf8);
        }

        /* Branding CiberWariior */
        .brand-header {
            text-align: center;
            margin-bottom: 22px;
        }

        .status-pill {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            background: rgba(16, 185, 129, 0.08);
            border: 1px solid rgba(16, 185, 129, 0.25);
            padding: 4px 12px;
            border-radius: 9999px;
            font-size: 0.72rem;
            color: #34d399;
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, monospace;
            letter-spacing: 0.5px;
            margin-bottom: 10px;
        }

        .status-dot {
            width: 6px;
            height: 6px;
            background: #10b981;
            border-radius: 50%;
            box-shadow: 0 0 8px #10b981;
            animation: pulse 1.8s infinite;
        }

        .brand-title {
            font-size: 1.6rem;
            font-weight: 900;
            letter-spacing: 2px;
            color: #fff;
            text-transform: uppercase;
            background: linear-gradient(135deg, #ffffff 30%, #38bdf8 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }

        .brand-subtitle {
            font-size: 0.8rem;
            color: var(--text-muted);
            letter-spacing: 0.5px;
            margin-top: 2px;
        }

        /* Formulario y Campos */
        .form-group {
            margin-bottom: 16px;
        }

        .field-label {
            display: block;
            font-size: 0.8rem;
            font-weight: 600;
            letter-spacing: 0.3px;
            color: #cbd5e1;
            margin-bottom: 6px;
            text-transform: uppercase;
            font-family: ui-monospace, SFMono-Regular, monospace;
        }

        .input-box {
            position: relative;
        }

        input {
            width: 100%;
            background: #080c16;
            border: 1px solid #24314c;
            color: #fff;
            padding: 12px 14px;
            border-radius: 10px;
            font-size: 0.95rem;
            outline: none;
            transition: all 0.25s ease;
        }

        input:focus {
            border-color: #38bdf8;
            box-shadow: 0 0 0 3px rgba(56, 189, 248, 0.15);
            background: #0a0f1c;
        }

        .input-hint {
            display: flex;
            justify-content: space-between;
            font-size: 0.72rem;
            color: #64748b;
            margin-top: 4px;
            font-family: ui-monospace, SFMono-Regular, monospace;
        }

        .pwd-toggle {
            position: absolute;
            right: 12px;
            top: 50%;
            transform: translateY(-50%);
            background: transparent;
            border: none;
            color: #64748b;
            cursor: pointer;
            font-size: 0.75rem;
            font-weight: 700;
            padding: 4px 6px;
        }

        .pwd-toggle:hover {
            color: #38bdf8;
        }

        /* Botón de Enviar */
        .btn-submit {
            width: 100%;
            background: linear-gradient(135deg, #0284c7 0%, #0369a1 100%);
            border: 1px solid #38bdf8;
            color: #fff;
            padding: 13px;
            border-radius: 10px;
            font-size: 0.95rem;
            font-weight: 800;
            letter-spacing: 1px;
            cursor: pointer;
            text-transform: uppercase;
            transition: all 0.2s ease;
            box-shadow: 0 8px 18px -4px rgba(2, 132, 199, 0.4);
            margin-top: 10px;
        }

        .btn-submit:hover:not(:disabled) {
            filter: brightness(1.15);
            transform: translateY(-1px);
        }

        .btn-submit:disabled {
            opacity: 0.55;
            cursor: not-allowed;
            transform: none;
        }

        /* Consola de feedback y alerta */
        .console-status {
            margin-top: 14px;
            padding: 11px 13px;
            border-radius: 8px;
            font-size: 0.82rem;
            line-height: 1.4;
            display: none;
            font-family: ui-monospace, SFMono-Regular, monospace;
        }

        .status-error {
            background: rgba(239, 68, 68, 0.1);
            border: 1px solid rgba(239, 68, 68, 0.35);
            color: #fca5a5;
        }

        .status-warn {
            background: rgba(245, 158, 11, 0.1);
            border: 1px solid rgba(245, 158, 11, 0.35);
            color: #fde68a;
        }

        /* PANTALLA ÉXITO / VOUCHER DIGITAL */
        #pantallaExito {
            display: none;
            animation: fadeIn 0.35s ease forwards;
        }

        .ticket-box {
            background: #070c18;
            border: 1px dashed #223456;
            border-radius: 14px;
            padding: 20px 18px;
            text-align: center;
            margin-bottom: 18px;
            position: relative;
        }

        .ticket-seal {
            font-size: 2.1rem;
            font-weight: 900;
            letter-spacing: 3px;
            color: #10b981;
            text-shadow: 0 0 16px rgba(16, 185, 129, 0.4);
            font-family: ui-monospace, SFMono-Regular, monospace;
            margin-bottom: 6px;
        }

        .ticket-info {
            font-size: 0.88rem;
            color: #cbd5e1;
            margin-bottom: 12px;
            line-height: 1.5;
        }

        .ticket-info strong {
            color: #38bdf8;
            font-family: ui-monospace, SFMono-Regular, monospace;
        }

        .deuda-banner {
            background: rgba(239, 68, 68, 0.1);
            border: 1px solid rgba(239, 68, 68, 0.3);
            border-radius: 10px;
            padding: 12px;
            text-align: left;
            margin-top: 10px;
        }

        .deuda-banner-title {
            color: #f87171;
            font-size: 0.8rem;
            font-weight: 800;
            letter-spacing: 0.5px;
            text-transform: uppercase;
            font-family: ui-monospace, SFMono-Regular, monospace;
            margin-bottom: 4px;
        }

        .deuda-banner-text {
            font-size: 0.8rem;
            color: #fecaca;
            line-height: 1.35;
        }

        .btn-whatsapp {
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            width: 100%;
            background: #25d366;
            color: #042f1a;
            padding: 14px;
            border-radius: 10px;
            font-size: 0.95rem;
            font-weight: 800;
            text-decoration: none;
            text-transform: uppercase;
            letter-spacing: 0.5px;
            transition: all 0.2s ease;
            box-shadow: 0 8px 18px -4px rgba(37, 211, 102, 0.4);
            margin-bottom: 10px;
        }

        .btn-whatsapp:hover {
            filter: brightness(1.1);
            transform: scale(1.01);
        }

        .btn-reintentar {
            width: 100%;
            background: #1e293b;
            border: 1px solid #334155;
            color: #cbd5e1;
            padding: 12px;
            border-radius: 10px;
            font-size: 0.88rem;
            font-weight: 700;
            cursor: pointer;
            transition: all 0.2s ease;
        }

        .btn-reintentar:hover {
            background: #27354f;
            color: #fff;
        }

        @keyframes pulse {
            0% { transform: scale(0.95); opacity: 0.8; }
            50% { transform: scale(1.2); opacity: 1; }
            100% { transform: scale(0.95); opacity: 0.8; }
        }

        @keyframes fadeIn {
            from { opacity: 0; transform: translateY(6px); }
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
                    <span>NODO ACTIVO // V.2025</span>
                </div>
                <h1 class="brand-title">CIBERWARIIOR</h1>
                <p class="brand-subtitle">Módulo de Autoreserva Institucional UNSAAC</p>
            </div>

            <form id="formulario" onsubmit="procesarInscripcion(event)">
                <div class="form-group">
                    <label class="field-label" for="codigo">Código Universitario</label>
                    <div class="input-box">
                        <input type="text" id="codigo" maxlength="6" inputmode="numeric" placeholder="Ej: 211234" required oninput="filtrarCodigo(this)">
                    </div>
                    <div class="input-hint">
                        <span>Requiere 6 dígitos numéricos</span>
                        <span id="charCounter">0/6</span>
                    </div>
                </div>

                <div class="form-group">
                    <label class="field-label" for="password">Contraseña Portal</label>
                    <div class="input-box">
                        <input type="password" id="password" placeholder="Tu contraseña del portal institucional" required minlength="4">
                        <button type="button" class="pwd-toggle" onclick="togglePasswordVisibility()">VER</button>
                    </div>
                    <div class="input-hint">
                        <span>Verificación SSL directa con el servidor</span>
                    </div>
                </div>

                <div class="form-group">
                    <label class="field-label" for="nombre">Nombre / Alias (Opcional)</label>
                    <div class="input-box">
                        <input type="text" id="nombre" placeholder="Ej: Sebastian">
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
            <div class="brand-header">
                <div class="status-pill" style="background:rgba(16,185,129,0.1); border-color:rgba(16,185,129,0.3);">
                    <span class="status-dot"></span>
                    <span style="color:#34d399;">ACCESO CONCEDIDO // CIBERWARIIOR</span>
                </div>
            </div>

            <div class="ticket-box">
                <div class="ticket-seal">REGISTRADO</div>
                <div class="ticket-info">
                    Alumno: <strong id="lblNombre">--</strong><br>
                    Código UNSAAC: <strong id="lblCodigo">--</strong>
                </div>

                <div class="deuda-banner">
                    <div class="deuda-banner-title">⚠️ COMPROMISO DE PAGO OBLIGATORIO</div>
                    <div class="deuda-banner-text">
                        Mantienes una deuda de <strong>S/ 10.00</strong> por la gestión del bot. El pago se efectúa <strong>antes o después de confirmada tu vacante</strong>. Envía el mensaje de WhatsApp a continuación para activar tu cupo en la lista.
                    </div>
                </div>
            </div>

            <a href="#" id="btnWa" target="_blank" class="btn-whatsapp">
                📲 ENVIAR CONFIRMACIÓN A WHATSAPP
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
                lanzarAlerta('status-error', 'El código institucional debe poseer exactamente 6 dígitos.');
                return;
            }

            btn.disabled = true;
            btn.innerText = 'AUTENTICANDO CON UNSAAC...';
            consoleBox.style.display = 'none';

            try {
                const res = await fetch('/api/registrar', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ codigo, password, nombre })
                });

                const data = await res.json();

                if (res.ok) {
                    const mensajeWa = `Hola CiberWariior, ya me registré en el sistema de auto-reserva del comedor.%0A%0A` +
                                      `📌 *Código:* ${data.codigo}%0A` +
                                      `👤 *Estudiante:* ${data.nombre}%0A` +
                                      `⚡ *ESTADO:* REGISTRADO%0A%0A` +
                                      `Tengo presente la deuda de S/ ${data.costo} que abonaré antes o después de concretar la reserva. Adjunto esta confirmación para validar mi cupo.`;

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
                    lanzarAlerta('status-warn', `⚠️ ${data.detail}`);
                } else {
                    lanzarAlerta('status-error', `❌ ${data.detail || 'Fallo al autenticar credenciales.'}`);
                }
            } catch (err) {
                lanzarAlerta('status-error', '❌ Error de comunicación con los nodos del servidor.');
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
