import csv
import io
import os
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field, field_validator
import uvicorn

app = FastAPI(title="CiberWariior - Terminal Supabase Core")

API_AUTH = "https://ccsvc1.unsaac.edu.pe:8000/api"

# ==============================================================================
# PEGA AQUÍ TUS DATOS DE SUPABASE
# ==============================================================================
SUPABASE_URL = "https://sb_publishable_dddOMY-Am9HBDyitMxylpw_Bvfcxp5G.supabase.co"  # Tu Project URL
SUPABASE_KEY = "https://itmlzaufbcsanlmrfquo.supabase.co/rest/v1/"                     # Tu clave (sb_publishable_... o sb_secret_...)

# Configuración CiberWariior
NUMERO_WHATSAPP = "51943069184"  # Tu número con prefijo 51
COSTO_SERVICIO = "10.00"


def obtener_headers_supabase():
    """Genera las cabeceras compatibles con claves nuevas y heredadas."""
    headers = {
        "apikey": SUPABASE_KEY.strip(),
        "Content-Type": "application/json",
        "Prefer": "return=representation"
    }
    # Solo agregar Authorization si es JWT o secret
    headers["Authorization"] = f"Bearer {SUPABASE_KEY.strip()}"
    return headers


# ==========================
# FUNCIONES SUPABASE REST
# ==========================

async def obtener_alumnos_supabase() -> list[dict]:
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/usuarios?select=codigo,password,nombre"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.get(url, headers=obtener_headers_supabase())
            if r.status_code == 200:
                return r.json()
    except Exception as e:
        print(f"Error consultando Supabase: {e}")
    return []


async def alumno_existe_en_supabase(codigo: str) -> bool:
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/usuarios?codigo=eq.{codigo}&select=codigo"
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.get(url, headers=obtener_headers_supabase())
            if r.status_code == 200:
                data = r.json()
                return len(data) > 0
    except Exception as e:
        print(f"Error verificando duplicado: {e}")
    return False


async def guardar_alumno_supabase(codigo: str, password: str, nombre: str) -> tuple[bool, str]:
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/usuarios"
    payload = {
        "codigo": str(codigo).strip(),
        "password": str(password),
        "nombre": str(nombre).strip()
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.post(url, json=payload, headers=obtener_headers_supabase())
            if r.status_code in (200, 201):
                return True, ""
            return False, f"Supabase HTTP {r.status_code}: {r.text}"
    except Exception as e:
        return False, f"Excepción de conexión: {type(e).__name__}"


async def eliminar_alumno_supabase(codigo: str) -> bool:
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/usuarios?codigo=eq.{codigo}"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.delete(url, headers=obtener_headers_supabase())
            return r.status_code in (200, 204)
    except Exception as e:
        print(f"Error eliminando de Supabase: {e}")
        return False


async def verificar_credenciales_unsaac(codigo: str, password: str) -> tuple[bool, str]:
    try:
        async with httpx.AsyncClient(timeout=8.0, verify=False) as client:
            r = await client.post(
                f"{API_AUTH}/autenticaralumno",
                json={"username": codigo, "password": password},
            )
            if r.status_code == 200:
                data = r.json()
                if data.get("token") or data.get("tokenJwt"):
                    return True, "Credenciales válidas."
                return False, "El portal central denegó el token de sesión."
            elif r.status_code in (400, 401, 403):
                return False, "Código o contraseña incorrectos en el portal."
            elif r.status_code == 429:
                return False, "Portal saturado temporalmente. Reintenta en 1 min."
            else:
                return False, f"Respuesta inesperada (HTTP {r.status_code})."
    except httpx.TimeoutException:
        return False, "Tiempo de espera agotado con la plataforma."
    except Exception as e:
        return False, f"Fallo de enlace externo: {type(e).__name__}"


class SolicitudRegistro(BaseModel):
    codigo: str = Field(..., description="Código universitario de 6 dígitos")
    password: str = Field(..., min_length=1, description="Contraseña")
    nombre: str = Field(default="", description="Nombre o alias")

    @field_validator("codigo")
    @classmethod
    def validar_codigo(cls, v: str) -> str:
        v = v.strip()
        if not v.isdigit() or len(v) != 6:
            raise ValueError("El código debe contener exactamente 6 dígitos numéricos.")
        return v

    @field_validator("password")
    @classmethod
    def validar_password(cls, v: str) -> str:
        if not v or len(v.strip()) == 0:
            raise ValueError("La contraseña no puede estar vacía.")
        return v

    @field_validator("nombre")
    @classmethod
    def limpiar_nombre(cls, v: str) -> str:
        v = v.strip().replace("\n", " ").replace("\r", " ")
        return v[:40]


class SolicitudEliminar(BaseModel):
    codigo: str


# ==========================
# RUTAS DE LA API
# ==========================

@app.post("/api/registrar")
async def registrar_usuario(datos: SolicitudRegistro):
    # 1. Comprobar duplicado
    if await alumno_existe_en_supabase(datos.codigo):
        raise HTTPException(
            status_code=400,
            detail=f"El código {datos.codigo} ya se encuentra cargado en el clúster.",
        )

    # 2. Validar con UNSAAC
    valido, mensaje_error = await verificar_credenciales_unsaac(datos.codigo, datos.password)
    if not valido:
        raise HTTPException(
            status_code=401,
            detail=mensaje_error,
        )

    # 3. Guardar en Supabase
    nombre_final = datos.nombre if datos.nombre else f"Alumno_{datos.codigo}"
    guardado, err_msg = await guardar_alumno_supabase(datos.codigo, datos.password, nombre_final)
    if not guardado:
        raise HTTPException(
            status_code=500,
            detail=f"Error en Supabase: {err_msg}",
        )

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
    ok = await eliminar_alumno_supabase(codigo)
    if not ok:
        raise HTTPException(status_code=500, detail="Fallo al eliminar de Supabase.")
    return {"ok": True, "mensaje": f"Registro [{codigo}] retirado de la base de datos."}


@app.get("/descargar-csv")
async def descargar_csv():
    """Descarga en vivo el usuarios.csv consultando Supabase."""
    alumnos = await obtener_alumnos_supabase()
    
    output = io.StringIO()
    writer = csv.writer(output, quoting=csv.QUOTE_MINIMAL)
    writer.writerow(["codigo", "password", "nombre"])
    
    for a in alumnos:
        writer.writerow([a.get("codigo", ""), a.get("password", ""), a.get("nombre", "")])
        
    csv_bytes = output.getvalue().encode("utf-8")
    return Response(
        content=csv_bytes,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=usuarios.csv"}
    )


@app.get("/ver", response_class=HTMLResponse)
async def ver_usuarios():
    alumnos = await obtener_alumnos_supabase()
    total = len(alumnos)

    filas_html = ""
    for i, a in enumerate(alumnos, 1):
        codigo = a.get("codigo", "")
        nombre = a.get("nombre", "Sin nombre")
        filas_html += f"""
        <tr id="fila-{codigo}">
            <td style='padding: 12px 14px; border-bottom: 1px solid #1e293b; color: #64748b; font-family: monospace;'>#{i:02d}</td>
            <td style='padding: 12px 14px; border-bottom: 1px solid #1e293b; font-weight: 700; color: #38bdf8; font-family: monospace;'>{codigo}</td>
            <td style='padding: 12px 14px; border-bottom: 1px solid #1e293b; color: #f1f5f9;'>{nombre}</td>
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
                    <span style="font-size: 0.75rem; color: #64748b; font-weight: normal;">| PANEL SUPABASE V.2026</span>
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
                    {filas_html if total > 0 else '<tr><td colspan="4" style="text-align:center; padding:30px; color:#475569;">No hay inscripciones registradas en Supabase.</td></tr>'}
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
    <title>CiberWariior • Protocolo de Gestión</title>
    <style>
        :root {
            --bg-deep: #030712;
            --surface: rgba(11, 18, 33, 0.88);
            --border: rgba(56, 189, 248, 0.2);
            --primary: #38bdf8;
            --accent: #10b981;
            --danger: #ef4444;
            --text-main: #f8fafc;
            --text-muted: #94a3b8;
        }

        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, monospace;
            -webkit-tap-highlight-color: transparent;
        }

        body {
            background-color: var(--bg-deep);
            color: var(--text-main);
            min-height: 100vh;
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 16px;
            position: relative;
            overflow-x: hidden;
        }

        #bgCanvas {
            position: fixed;
            top: 0;
            left: 0;
            width: 100vw;
            height: 100vh;
            z-index: 0;
            pointer-events: none;
        }

        .terminal-card {
            background: var(--surface);
            backdrop-filter: blur(16px);
            -webkit-backdrop-filter: blur(16px);
            border: 1px solid var(--border);
            border-radius: 20px;
            width: 100%;
            max-width: 440px;
            padding: 30px 24px;
            box-shadow: 0 20px 50px rgba(0, 0, 0, 0.8), 0 0 30px rgba(56, 189, 248, 0.1);
            position: relative;
            z-index: 1;
        }

        .terminal-card::before {
            content: "";
            position: absolute;
            top: 0;
            left: 0;
            right: 0;
            height: 3px;
            background: linear-gradient(90deg, #0284c7, #38bdf8, #10b981);
            border-radius: 20px 20px 0 0;
        }

        .header-section {
            text-align: center;
            margin-bottom: 22px;
        }

        .status-badge {
            display: inline-flex;
            align-items: center;
            gap: 7px;
            background: rgba(16, 185, 129, 0.1);
            border: 1px solid rgba(16, 185, 129, 0.3);
            padding: 4px 12px;
            border-radius: 9999px;
            font-size: 0.72rem;
            color: #34d399;
            letter-spacing: 0.8px;
            margin-bottom: 10px;
            text-transform: uppercase;
        }

        .dot {
            width: 6px;
            height: 6px;
            background: #10b981;
            border-radius: 50%;
            box-shadow: 0 0 8px #10b981;
            animation: pulse 2s infinite;
        }

        .brand-title {
            font-size: 1.7rem;
            font-weight: 900;
            letter-spacing: 2px;
            background: linear-gradient(135deg, #ffffff 40%, #38bdf8 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            text-transform: uppercase;
        }

        .brand-sub {
            font-size: 0.78rem;
            color: var(--text-muted);
            letter-spacing: 0.6px;
            margin-top: 3px;
        }

        .form-group {
            margin-bottom: 16px;
        }

        label {
            display: block;
            font-size: 0.78rem;
            font-weight: 600;
            letter-spacing: 0.5px;
            color: #cbd5e1;
            margin-bottom: 6px;
            text-transform: uppercase;
        }

        .input-wrapper {
            position: relative;
        }

        input {
            width: 100%;
            background: rgba(4, 8, 18, 0.8);
            border: 1px solid #1e2c47;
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
            background: rgba(6, 11, 24, 0.95);
        }

        .field-info {
            display: flex;
            justify-content: space-between;
            font-size: 0.72rem;
            color: #64748b;
            margin-top: 4px;
        }

        .toggle-btn {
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

        .toggle-btn:hover {
            color: #38bdf8;
        }

        .btn-submit {
            width: 100%;
            background: linear-gradient(135deg, #0284c7 0%, #0369a1 100%);
            border: 1px solid #38bdf8;
            color: #fff;
            padding: 14px;
            border-radius: 10px;
            font-size: 0.92rem;
            font-weight: 800;
            letter-spacing: 1px;
            cursor: pointer;
            text-transform: uppercase;
            transition: all 0.2s ease;
            box-shadow: 0 8px 20px -4px rgba(2, 132, 199, 0.4);
            margin-top: 8px;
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

        .console-box {
            margin-top: 14px;
            padding: 11px 13px;
            border-radius: 8px;
            font-size: 0.8rem;
            line-height: 1.4;
            display: none;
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

        #pantallaExito {
            display: none;
            animation: fadeIn 0.3s ease forwards;
        }

        .voucher-box {
            background: rgba(4, 9, 20, 0.85);
            border: 1px dashed #243b61;
            border-radius: 14px;
            padding: 20px 18px;
            text-align: center;
            margin-bottom: 18px;
        }

        .voucher-stamp {
            font-size: 2.2rem;
            font-weight: 900;
            letter-spacing: 3px;
            color: #10b981;
            text-shadow: 0 0 16px rgba(16, 185, 129, 0.4);
            margin-bottom: 6px;
        }

        .voucher-details {
            font-size: 0.88rem;
            color: #cbd5e1;
            margin-bottom: 14px;
            line-height: 1.5;
        }

        .voucher-details strong {
            color: #38bdf8;
        }

        .warning-notice {
            background: rgba(239, 68, 68, 0.1);
            border: 1px solid rgba(239, 68, 68, 0.3);
            border-radius: 10px;
            padding: 12px;
            text-align: left;
        }

        .warning-notice-title {
            color: #f87171;
            font-size: 0.78rem;
            font-weight: 800;
            letter-spacing: 0.5px;
            text-transform: uppercase;
            margin-bottom: 4px;
        }

        .warning-notice-text {
            font-size: 0.78rem;
            color: #fecaca;
            line-height: 1.35;
        }

        .btn-wa-action {
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            width: 100%;
            background: #25d366;
            color: #032d18;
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

        .btn-wa-action:hover {
            filter: brightness(1.1);
            transform: scale(1.01);
        }

        .btn-reset {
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

        .btn-reset:hover {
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
    <canvas id="bgCanvas"></canvas>

    <div class="terminal-card">
        <div id="vistaFormulario">
            <div class="header-section">
                <div class="status-badge">
                    <span class="dot"></span>
                    <span>NODO ACTIVO // V.2026</span>
                </div>
                <h1 class="brand-title">CIBERWARIIOR</h1>
                <p class="brand-sub">Protocolo de Asignación y Procesamiento</p>
            </div>

            <form id="registroForm" onsubmit="enviarDatos(event)">
                <div class="form-group">
                    <label for="codigo">Código Institucional</label>
                    <div class="input-wrapper">
                        <input type="text" id="codigo" maxlength="6" inputmode="numeric" placeholder="Ej: 211234" required oninput="limpiarNumeros(this)">
                    </div>
                    <div class="field-info">
                        <span>6 dígitos requeridos</span>
                        <span id="contador">0/6</span>
                    </div>
                </div>

                <div class="form-group">
                    <label for="password">Contraseña de Acceso</label>
                    <div class="input-wrapper">
                        <input type="password" id="password" placeholder="Tu clave de ingreso" required>
                        <button type="button" class="toggle-btn" onclick="togglePass()">VER</button>
                    </div>
                    <div class="field-info">
                        <span>Verificación por enlace cifrado SSL</span>
                    </div>
                </div>

                <div class="form-group">
                    <label for="nombre">Identificador / Alias (Opcional)</label>
                    <div class="input-wrapper">
                        <input type="text" id="nombre" placeholder="Ej: Sebastian">
                    </div>
                </div>

                <button type="submit" id="btnSubmit" class="btn-submit">
                    VERIFICAR Y REGISTRAR
                </button>
            </form>

            <div id="statusConsole" class="console-box"></div>
        </div>

        <div id="pantallaExito">
            <div class="header-section">
                <div class="status-badge" style="background:rgba(16,185,129,0.1); border-color:rgba(16,185,129,0.3);">
                    <span class="dot"></span>
                    <span style="color:#34d399;">CERTIFICADO // CIBERWARIIOR</span>
                </div>
            </div>

            <div class="voucher-box">
                <div class="voucher-stamp">REGISTRADO</div>
                <div class="voucher-details">
                    Estudiante: <strong id="resNombre">--</strong><br>
                    Identificador: <strong id="resCodigo">--</strong>
                </div>

                <div class="warning-notice">
                    <div class="warning-notice-title">⚠️ AVISO DE CONFIRMACIÓN OBLIGATORIA</div>
                    <div class="warning-notice-text">
                        Existe un compromiso de pago de <strong>S/ 10.00</strong> por la gestión del sistema. El abono se realiza <strong>antes o después de confirmada la reserva</strong>. Es imprescindible enviar la confirmación inmediata a WhatsApp; de no validarse el registro, la solicitud será cancelada de la lista.
                    </div>
                </div>
            </div>

            <a href="#" id="linkWa" target="_blank" class="btn-wa-action">
                📲 ENVIAR CONFIRMACIÓN A WHATSAPP
            </a>

            <button onclick="nuevoRegistro()" class="btn-reset">
                🔄 REGISTRAR A OTRA PERSONA
            </button>
        </div>
    </div>

    <script>
        const canvas = document.getElementById('bgCanvas');
        const ctx = canvas.getContext('2d');
        let width, height, points = [];

        function resize() {
            width = canvas.width = window.innerWidth;
            height = canvas.height = window.innerHeight;
            points = [];
            const count = Math.floor((width * height) / 22000);
            for (let i = 0; i < count; i++) {
                points.push({
                    x: Math.random() * width,
                    y: Math.random() * height,
                    vx: (Math.random() - 0.5) * 0.4,
                    vy: (Math.random() - 0.5) * 0.4
                });
            }
        }
        window.addEventListener('resize', resize);
        resize();

        function draw() {
            ctx.clearRect(0, 0, width, height);
            ctx.fillStyle = 'rgba(56, 189, 248, 0.25)';
            ctx.strokeStyle = 'rgba(56, 189, 248, 0.04)';

            for (let i = 0; i < points.length; i++) {
                let p = points[i];
                p.x += p.vx;
                p.y += p.vy;

                if (p.x < 0 || p.x > width) p.vx *= -1;
                if (p.y < 0 || p.y > height) p.vy *= -1;

                ctx.beginPath();
                ctx.arc(p.x, p.y, 1.5, 0, Math.PI * 2);
                ctx.fill();

                for (let j = i + 1; j < points.length; j++) {
                    let p2 = points[j];
                    let dist = Math.hypot(p.x - p2.x, p.y - p2.y);
                    if (dist < 100) {
                        ctx.beginPath();
                        ctx.moveTo(p.x, p.y);
                        ctx.lineTo(p2.x, p2.y);
                        ctx.stroke();
                    }
                }
            }
            requestAnimationFrame(draw);
        }
        draw();

        function limpiarNumeros(el) {
            el.value = el.value.replace(/[^0-9]/g, '');
            document.getElementById('contador').innerText = `${el.value.length}/6`;
        }

        function togglePass() {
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

        async function enviarDatos(e) {
            e.preventDefault();
            const btn = document.getElementById('btnSubmit');
            const consoleBox = document.getElementById('statusConsole');
            const codigo = document.getElementById('codigo').value.trim();
            const password = document.getElementById('password').value;
            const nombre = document.getElementById('nombre').value.trim();

            if (codigo.length !== 6) {
                mostrarAlerta('status-error', 'El código debe contener exactamente 6 dígitos.');
                return;
            }

            btn.disabled = true;
            btn.innerText = 'AUTENTICANDO CON SERVIDOR...';
            consoleBox.style.display = 'none';

            try {
                const res = await fetch('/api/registrar', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ codigo, password, nombre })
                });

                const data = await res.json();

                if (res.ok) {
                    const mensajeWa = `Hola CiberWariior, completé mi inscripción en el sistema.%0A%0A` +
                                      `📌 *Código:* ${data.codigo}%0A` +
                                      `👤 *Identificador:* ${data.nombre}%0A` +
                                      `⚡ *ESTADO:* REGISTRADO%0A%0A` +
                                      `Confirmo el compromiso por el servicio de S/ ${data.costo} para asegurar la reserva. Envío este mensaje para validar mi cupo en la lista.`;

                    const linkWhatsapp = `https://wa.me/${data.telefono_wa}?text=${mensajeWa}`;

                    window.open(linkWhatsapp, '_blank');

                    document.getElementById('resNombre').innerText = data.nombre;
                    document.getElementById('resCodigo').innerText = data.codigo;
                    document.getElementById('linkWa').href = linkWhatsapp;

                    document.getElementById('vistaFormulario').style.display = 'none';
                    document.getElementById('pantallaExito').style.display = 'block';
                } else if (res.status === 400 && data.detail && data.detail.includes('ya se encuentra cargado')) {
                    mostrarAlerta('status-warn', `⚠️ ${data.detail}`);
                } else {
                    mostrarAlerta('status-error', `❌ ${data.detail || 'Fallo de autenticación.'}`);
                }
            } catch (err) {
                mostrarAlerta('status-error', '❌ Error de comunicación con los nodos centrales.');
            } finally {
                btn.disabled = false;
                btn.innerText = 'VERIFICAR Y REGISTRAR';
            }
        }

        function mostrarAlerta(clase, texto) {
            const consoleBox = document.getElementById('statusConsole');
            consoleBox.className = `console-box ${clase}`;
            consoleBox.innerText = texto;
            consoleBox.style.display = 'block';
        }

        function nuevoRegistro() {
            document.getElementById('registroForm').reset();
            document.getElementById('contador').innerText = '0/6';
            document.getElementById('pantallaExito').style.display = 'none';
            document.getElementById('vistaFormulario').style.display = 'block';
        }
    </script>
</body>
</html>
    """


if __name__ == "__main__":
    puerto = int(os.environ.get("PORT", 8080))
    print(f"Terminal CiberWariior activo en puerto {puerto}")
    uvicorn.run("registro_web:app", host="0.0.0.0", port=puerto)
