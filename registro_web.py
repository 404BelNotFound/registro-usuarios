import csv
import os
import threading
from pathlib import Path
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, FileResponse
from pydantic import BaseModel, Field, field_validator
import uvicorn

app = FastAPI(title="Registro Autoreserva UNSAAC")

RUTA_CSV = Path(__file__).resolve().parent / "usuarios.csv"
LOCK_CSV = threading.Lock()
API_AUTH = "https://ccsvc1.unsaac.edu.pe:8000/api"

# ==============================================================================
# CONFIGURA AQUÍ TU NÚMERO DE WHATSAPP (Código de Perú 51 + tus 9 dígitos)
# Ejemplo: "51984123456"
# ==============================================================================
NUMERO_WHATSAPP = "51999999999" 
COSTO_SERVICIO = "10.00"


def inicializar_csv():
    """Asegura que usuarios.csv exista con cabecera."""
    if not RUTA_CSV.exists() or RUTA_CSV.stat().st_size == 0:
        with open(RUTA_CSV, "w", encoding="utf-8", newline="") as f:
            f.write("codigo,password,nombre\n")


inicializar_csv()


def obtener_codigos_registrados() -> set[str]:
    """Lee todos los códigos ya guardados en el CSV."""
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
    """Consulta la API de la UNSAAC para certificar el acceso."""
    try:
        async with httpx.AsyncClient(timeout=7.0, verify=False) as client:
            r = await client.post(
                f"{API_AUTH}/autenticaralumno",
                json={"username": codigo, "password": password},
            )
            if r.status_code == 200:
                data = r.json()
                if data.get("token") or data.get("tokenJwt"):
                    return True, "Credenciales válidas"
                return False, "El portal no entregó un token válido."
            elif r.status_code in (400, 401, 403):
                return False, "Código o contraseña incorrectos en el portal UNSAAC."
            elif r.status_code == 429:
                return False, "Portal saturado temporalmente. Intenta en 1 minuto."
            else:
                return False, f"Respuesta inesperada del portal (HTTP {r.status_code})."
    except httpx.TimeoutException:
        return False, "El servidor de la UNSAAC tardó demasiado en responder."
    except Exception as e:
        return False, f"Error de conexión con la UNSAAC: {type(e).__name__}"


class SolicitudRegistro(BaseModel):
    codigo: str = Field(..., description="Código de 6 dígitos")
    password: str = Field(..., min_length=5, description="Contraseña")
    nombre: str = Field(default="", description="Nombre del alumno")

    @field_validator("codigo")
    @classmethod
    def validar_codigo(cls, v: str) -> str:
        v = v.strip()
        if not v.isdigit() or len(v) != 6:
            raise ValueError("El código institucional debe tener exactamente 6 dígitos.")
        return v

    @field_validator("password")
    @classmethod
    def validar_password(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 5:
            raise ValueError("La contraseña debe tener al menos 5 caracteres.")
        if "," in v or "\n" in v:
            raise ValueError("La contraseña no puede contener comas ni saltos de línea.")
        return v

    @field_validator("nombre")
    @classmethod
    def limpiar_nombre(cls, v: str) -> str:
        v = v.strip().replace(",", " ").replace(";", " ")
        return v[:40]


class SolicitudEliminar(BaseModel):
    codigo: str


@app.post("/api/registrar")
async def registrar_usuario(datos: SolicitudRegistro):
    with LOCK_CSV:
        inicializar_csv()
        codigos_existentes = obtener_codigos_registrados()

    # 1. Comprobar si ya existe
    if datos.codigo in codigos_existentes:
        raise HTTPException(
            status_code=400,
            detail=f"El código {datos.codigo} ya se encuentra registrado en el sistema.",
        )

    # 2. Validación con UNSAAC
    valido, mensaje_error = await verificar_credenciales_unsaac(datos.codigo, datos.password)
    if not valido:
        raise HTTPException(
            status_code=401,
            detail=f"Verificación fallida: {mensaje_error}",
        )

    # 3. Guardar en CSV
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
            raise HTTPException(status_code=404, detail="Archivo CSV no encontrado.")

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
            raise HTTPException(status_code=404, detail=f"No se encontró el código {codigo}.")

        with open(RUTA_CSV, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerows(filas_nuevas)

    return {"ok": True, "mensaje": f"Código {codigo} eliminado correctamente."}


@app.get("/descargar-csv")
def descargar_csv():
    if not RUTA_CSV.exists():
        raise HTTPException(status_code=404, detail="Archivo usuarios.csv no encontrado.")
    return FileResponse(
        path=RUTA_CSV,
        filename="usuarios.csv",
        media_type="text/csv",
    )


@app.get("/ver", response_class=HTMLResponse)
def ver_usuarios():
    """Panel de administración con tabla y botón para eliminar alumnos."""
    if not RUTA_CSV.exists():
        return "<h2 style='color:white;text-align:center;'>Aún no hay usuarios registrados.</h2>"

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
                <td style='padding: 10px; border-bottom: 1px solid #334155; text-align: center; color: #94a3b8;'>{total}</td>
                <td style='padding: 10px; border-bottom: 1px solid #334155; font-weight: 600; color: #38bdf8;'>{codigo}</td>
                <td style='padding: 10px; border-bottom: 1px solid #334155; color: #cbd5e1;'>{nombre}</td>
                <td style='padding: 10px; border-bottom: 1px solid #334155; text-align: center;'>
                    <button onclick="eliminarAlumno('{codigo}')" style="background:#ef4444; color:#fff; border:none; padding:6px 12px; border-radius:6px; cursor:pointer; font-size:0.8rem; font-weight:bold;">🗑️ Eliminar</button>
                </td>
            </tr>
            """

    return f"""
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Panel de Alumnos Registrados</title>
        <style>
            * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
            body {{ background: #0f172a; color: #f8fafc; padding: 24px 16px; min-height: 100vh; }}
            .container {{ max-width: 720px; margin: 0 auto; background: #1e293b; border-radius: 16px; padding: 24px; border: 1px solid #334155; box-shadow: 0 10px 25px rgba(0,0,0,0.5); }}
            .header {{ display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #334155; padding-bottom: 16px; margin-bottom: 16px; }}
            h1 {{ font-size: 1.25rem; color: #fff; }}
            .badge {{ background: rgba(56, 189, 248, 0.2); color: #38bdf8; padding: 4px 12px; border-radius: 20px; font-weight: bold; font-size: 0.9rem; border: 1px solid rgba(56, 189, 248, 0.3); }}
            table {{ width: 100%; border-collapse: collapse; margin-top: 10px; }}
            th {{ background: #0f172a; color: #94a3b8; font-size: 0.8rem; text-transform: uppercase; padding: 10px; text-align: left; }}
            th:first-child {{ text-align: center; border-top-left-radius: 8px; }}
            th:last-child {{ border-top-right-radius: 8px; text-align: center; }}
            .actions {{ margin-top: 24px; display: flex; gap: 10px; }}
            .btn {{ flex: 1; text-align: center; padding: 12px; border-radius: 8px; font-weight: 600; text-decoration: none; font-size: 0.9rem; transition: 0.2s; }}
            .btn-download {{ background: #10b981; color: #022c22; }}
            .btn-download:hover {{ background: #059669; color: #fff; }}
            .btn-reg {{ background: #334155; color: #f8fafc; }}
            .btn-reg:hover {{ background: #475569; }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <h1>Control de Alumnos Registrados</h1>
                <span class="badge">Total: {total}</span>
            </div>
            <table>
                <thead>
                    <tr>
                        <th style="width: 45px;">#</th>
                        <th style="width: 130px;">Código</th>
                        <th>Nombre / Apodo</th>
                        <th style="width: 90px; text-align:center;">Acción</th>
                    </tr>
                </thead>
                <tbody>
                    {filas_html if total > 0 else '<tr><td colspan="4" style="text-align:center; padding:20px; color:#64748b;">No hay alumnos registrados aún.</td></tr>'}
                </tbody>
            </table>
            <div class="actions">
                <a href="/descargar-csv" class="btn btn-download">📥 Descargar CSV</a>
                <a href="/" class="btn btn-reg">➕ Registrar Otro</a>
            </div>
        </div>

        <script>
            async function eliminarAlumno(codigo) {{
                if (!confirm(`¿Estás seguro de que deseas ELIMINAR al alumno con código ${{codigo}}?`)) {{
                    return;
                }}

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
                        alert(`✅ ${{data.mensaje}}`);
                        location.reload();
                    }} else {{
                        alert(`❌ ${{data.detail || 'Error al eliminar'}}`);
                    }}
                }} catch (e) {{
                    alert('❌ Error de comunicación.');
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
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Registro Autoreserva Comedor UNSAAC</title>
    <style>
        * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
        body {
            background: #0f172a;
            color: #f8fafc;
            min-height: 100vh;
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 1.5rem;
        }
        .card {
            background: #1e293b;
            border: 1px solid #334155;
            border-radius: 16px;
            width: 100%;
            max-width: 440px;
            padding: 2.2rem;
            box-shadow: 0 20px 25px -5px rgba(0, 0, 0, 0.5);
        }
        .header { text-align: center; margin-bottom: 1.8rem; }
        .badge {
            display: inline-block;
            background: rgba(16, 185, 129, 0.15);
            color: #34d399;
            padding: 0.3rem 0.8rem;
            border-radius: 9999px;
            font-size: 0.8rem;
            font-weight: 700;
            margin-bottom: 0.6rem;
            border: 1px solid rgba(16, 185, 129, 0.3);
        }
        h1 { font-size: 1.5rem; color: #fff; margin-bottom: 0.3rem; }
        p.sub { font-size: 0.88rem; color: #94a3b8; }
        .form-group { margin-bottom: 1.2rem; }
        label { display: block; font-size: 0.85rem; font-weight: 600; color: #cbd5e1; margin-bottom: 0.4rem; }
        .input-wrapper { position: relative; }
        input {
            width: 100%;
            background: #0f172a;
            border: 1px solid #475569;
            color: #fff;
            padding: 0.75rem 1rem;
            border-radius: 10px;
            font-size: 0.95rem;
            outline: none;
            transition: all 0.2s;
        }
        input:focus { border-color: #38bdf8; box-shadow: 0 0 0 3px rgba(56, 189, 248, 0.2); }
        .toggle-pwd {
            position: absolute; right: 12px; top: 50%; transform: translateY(-50%);
            background: none; border: none; color: #94a3b8; cursor: pointer; font-size: 0.8rem; padding: 4px;
        }
        .toggle-pwd:hover { color: #f8fafc; }
        .hint { font-size: 0.75rem; color: #64748b; margin-top: 0.3rem; display: flex; justify-content: space-between; }
        
        button.btn-submit {
            width: 100%;
            background: linear-gradient(135deg, #e11d48, #be123c);
            color: #fff;
            border: none;
            padding: 0.85rem;
            border-radius: 10px;
            font-size: 1rem;
            font-weight: 700;
            cursor: pointer;
            transition: all 0.2s;
            margin-top: 0.8rem;
            box-shadow: 0 10px 15px -3px rgba(225, 29, 72, 0.3);
        }
        button.btn-submit:hover:not(:disabled) {
            transform: translateY(-1px);
            filter: brightness(1.1);
        }
        button.btn-submit:disabled { opacity: 0.6; cursor: not-allowed; }
        
        .alert {
            margin-top: 1.2rem;
            padding: 0.9rem;
            border-radius: 10px;
            font-size: 0.88rem;
            line-height: 1.4;
            display: none;
        }
        .alert-warning { background: rgba(245, 158, 11, 0.15); border: 1px solid rgba(245, 158, 11, 0.4); color: #fbbf24; }
        .alert-error { background: rgba(239, 68, 68, 0.15); border: 1px solid rgba(239, 68, 68, 0.4); color: #f87171; }
        
        /* Pantalla de Éxito / Estado */
        #pantallaExito {
            display: none;
            text-align: center;
            animation: fadeIn 0.3s ease;
        }
        .banner-registrado {
            font-size: 2.2rem;
            font-weight: 900;
            color: #10b981;
            letter-spacing: 2px;
            margin: 10px 0;
            text-shadow: 0 0 15px rgba(16, 185, 129, 0.4);
        }
        .deuda-card {
            background: rgba(239, 68, 68, 0.15);
            border: 1px solid rgba(239, 68, 68, 0.4);
            border-radius: 12px;
            padding: 16px;
            margin: 18px 0;
            text-align: left;
            line-height: 1.5;
        }
        .deuda-card h4 { color: #f87171; font-size: 1rem; margin-bottom: 6px; }
        .deuda-card p { font-size: 0.88rem; color: #fecaca; }
        .btn-wa-reenviar {
            display: block;
            background: #25d366;
            color: #075e54;
            padding: 12px;
            border-radius: 10px;
            font-weight: 800;
            font-size: 0.95rem;
            text-decoration: none;
            margin-bottom: 12px;
            box-shadow: 0 4px 12px rgba(37, 211, 102, 0.3);
        }
        .btn-otro {
            display: block;
            width: 100%;
            background: #334155;
            color: #f8fafc;
            border: none;
            padding: 12px;
            border-radius: 10px;
            font-weight: 700;
            font-size: 0.95rem;
            cursor: pointer;
            transition: 0.2s;
        }
        .btn-otro:hover { background: #475569; }
        @keyframes fadeIn { from { opacity: 0; transform: scale(0.98); } to { opacity: 1; transform: scale(1); } }
    </style>
</head>
<body>
    <div class="card">
        <!-- VISTA 1: FORMULARIO -->
        <div id="vistaFormulario">
            <div class="header">
                <span class="badge">UNSAAC 2025 • Validación Real</span>
                <h1>Registro Comedor</h1>
                <p class="sub">Tus credenciales se verificarán con el portal antes de guardar</p>
            </div>

            <form id="formRegistro" onsubmit="enviarRegistro(event)">
                <div class="form-group">
                    <label for="codigo">Código Institucional</label>
                    <div class="input-wrapper">
                        <input type="text" id="codigo" maxlength="6" placeholder="Ej. 261850" required oninput="limitarNumeros(this)">
                    </div>
                    <div class="hint">
                        <span>Debe tener 6 números</span>
                        <span id="charCount">0/6</span>
                    </div>
                </div>

                <div class="form-group">
                    <label for="password">Contraseña del Portal</label>
                    <div class="input-wrapper">
                        <input type="password" id="password" placeholder="Tu contraseña de la intranet" required minlength="5">
                        <button type="button" class="toggle-pwd" onclick="togglePassword()">Ver</button>
                    </div>
                    <div class="hint"><span>La misma que usas en el portal</span></div>
                </div>

                <div class="form-group">
                    <label for="nombre">Nombre (Opcional)</label>
                    <input type="text" id="nombre" placeholder="Ej. Sebastian">
                </div>

                <button type="submit" id="btnSubmit" class="btn-submit">Verificar y Registrar</button>
            </form>

            <div id="alertBox" class="alert"></div>
        </div>

        <!-- VISTA 2: PANTALLA DE ÉXITO Y REGISTRADO -->
        <div id="pantallaExito">
            <div class="badge" style="background:rgba(16,185,129,0.2); color:#34d399;">✅ Verificación Exitosa</div>
            <div class="banner-registrado">REGISTRADO</div>
            
            <p style="font-size: 0.9rem; color: #94a3b8;" id="datosAlumnoConfirmado"></p>

            <div class="deuda-card">
                <h4>⚠️ AVISO DE PAGO OBLIGATORIO</h4>
                <p>Tienes una deuda de <strong>S/ 10.00</strong> por el servicio del bot. Debes realizar el pago <strong>antes o después de haber logrado la reserva</strong>.</p>
                <p style="margin-top: 6px; font-size: 0.8rem; color:#cbd5e1;">Tu confirmación fue enviada por WhatsApp para asegurar tu cupo.</p>
            </div>

            <a href="#" id="linkWaReenviar" target="_blank" class="btn-wa-reenviar">📲 Abrir WhatsApp de nuevo</a>
            <button onclick="volverARegistrar()" class="btn-otro">🔄 Registrar a otra persona</button>
        </div>
    </div>

    <script>
        function limitarNumeros(el) {
            el.value = el.value.replace(/[^0-9]/g, '');
            document.getElementById('charCount').innerText = `${el.value.length}/6`;
        }

        function togglePassword() {
            const pwd = document.getElementById('password');
            const btn = event.target;
            if (pwd.type === 'password') {
                pwd.type = 'text';
                btn.innerText = 'Ocultar';
            } else {
                pwd.type = 'password';
                btn.innerText = 'Ver';
            }
        }

        async function enviarRegistro(e) {
            e.preventDefault();
            const btn = document.getElementById('btnSubmit');
            const alertBox = document.getElementById('alertBox');
            const codigo = document.getElementById('codigo').value.trim();
            const password = document.getElementById('password').value.trim();
            const nombre = document.getElementById('nombre').value.trim();

            if (codigo.length !== 6) {
                mostrarAlerta('error', 'El código debe tener exactamente 6 números.');
                return;
            }

            btn.disabled = true;
            btn.innerText = 'Validando con la UNSAAC...';
            alertBox.style.display = 'none';

            try {
                const res = await fetch('/api/registrar', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ codigo, password, nombre })
                });

                const data = await res.json();

                if (res.ok) {
                    // Armar mensaje directo para WhatsApp
                    const mensajeWa = `Hola, ya me registré en el sistema de auto-reserva del comedor UNSAAC.%0A%0A` +
                                      `📌 *Código:* ${data.codigo}%0A` +
                                      `👤 *Alumno:* ${data.nombre}%0A` +
                                      `✅ *ESTADO:* REGISTRADO%0A%0A` +
                                      `Tengo una deuda de S/ ${data.costo} que me comprometo a pagar antes o después de lograr la reserva. Envío esta confirmación para validar mi cupo.`;
                    
                    const urlWa = `https://wa.me/${data.telefono_wa}?text=${mensajeWa}`;

                    // 1. Abrir WhatsApp automáticamente en una pestaña/app
                    window.open(urlWa, '_blank');

                    // 2. Cambiar la vista de la página a REGISTRADO
                    document.getElementById('vistaFormulario').style.display = 'none';
                    document.getElementById('datosAlumnoConfirmado').innerText = `Alumno: ${data.nombre} | Código: ${data.codigo}`;
                    document.getElementById('linkWaReenviar').href = urlWa;
                    document.getElementById('pantallaExito').style.display = 'block';

                } else if (res.status === 400 && data.detail && data.detail.includes('ya se encuentra registrado')) {
                    mostrarAlerta('warning', `⚠️ ${data.detail}`);
                } else if (res.status === 401) {
                    mostrarAlerta('error', `❌ ${data.detail}`);
                } else {
                    mostrarAlerta('error', `❌ ${data.detail || 'Error al procesar el registro.'}`);
                }
            } catch (err) {
                mostrarAlerta('error', '❌ Error de comunicación con el servidor.');
            } finally {
                btn.disabled = false;
                btn.innerText = 'Verificar y Registrar';
            }
        }

        function mostrarAlerta(tipo, mensaje) {
            const alertBox = document.getElementById('alertBox');
            alertBox.className = `alert alert-${tipo}`;
            alertBox.innerText = mensaje;
            alertBox.style.display = 'block';
        }

        // Permite registrar a otra persona volviendo a la pantalla inicial
        function volverARegistrar() {
            document.getElementById('formRegistro').reset();
            document.getElementById('charCount').innerText = '0/6';
            document.getElementById('pantallaExito').style.display = 'none';
            document.getElementById('vistaFormulario').style.display = 'block';
        }
    </script>
</body>
</html>
    """


if __name__ == "__main__":
    puerto = int(os.environ.get("PORT", 8080))
    print(f"Servidor web iniciado en el puerto {puerto}")
    uvicorn.run("registro_web:app", host="0.0.0.0", port=puerto)
