from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from pathlib import Path
from datetime import datetime, timezone
import json
import math

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR.parent / "frontend"
USERS_PATH = BASE_DIR / "usuarios.json"
LOG_PATH = BASE_DIR / "logs" / "eventos.log"

app = Flask(__name__, static_folder=str(FRONTEND_DIR), static_url_path="")
CORS(app)

def now_iso():
    return datetime.now(timezone.utc).isoformat()

def to_bool(value):
    return str(value).lower() in ("1", "true", "yes", "si", "sí")

def safe_int(value, default=0):
    try:
        return int(float(value))
    except Exception:
        return default

def safe_float(value, default=0.0):
    try:
        return float(value)
    except Exception:
        return default

def log_event(tipo, mensaje, data=None):
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "timestamp": now_iso(),
        "tipo": tipo,
        "mensaje": mensaje,
        "data": data or {}
    }
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event

def read_logs(limit=80):
    if not LOG_PATH.exists():
        return []
    return LOG_PATH.read_text(encoding="utf-8").splitlines()[-limit:]

def load_users():
    with USERS_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)["usuarios"]

def default_patient():
    user = load_users()[0]
    return {
        "nombre": user["nombre"],
        "edad": user["edad"],
        "rh": user["rh"],
        "alergias": user["alergias"],
        "direccion": user["direccion"],
        "lat": user["lat"],
        "lon": user["lon"]
    }

estado = {
    "sesion": {"activa": False, "usuario": None, "rol": None},
    "paciente": default_patient(),
    "hospital": {
        "nombre": "Hospital Central SANA",
        "lat": 21.170,
        "lon": -102.460
    },
    "telemetria": {
        "device_id": "SANA-HW-001",
        "bpm": 72,
        "g_force": 1.0,
        "vertical": True,
        "alerta_hw": False,
        "ecg": [],
        "timestamp": now_iso()
    },
    "emergencia": {
        "activa": False,
        "tipo": None,
        "severidad": "NORMAL",
        "confirmada": False,
        "ambulancia_despachada": False,
        "timestamp": None
    },
    "heartbeat": {
        "estado": "CONECTADO",
        "ultimo_latido_timestamp": now_iso()
    },
    "ambulancia": {
        "id": "SANA-01",
        "activa": False,
        "lat": 21.162,
        "lon": -102.472,
        "eta_min": None,
        "progreso": 0
    },
    "protocolo_vial": None,
    "pre_ingreso": None,
    "falsos_positivos": 0
}

def classify_event(bpm, g_force, vertical, alerta):
    if g_force >= 4.0 or not vertical:
        return "CAIDA_DETECTADA", "CRITICA"
    if bpm > 0 and bpm < 40:
        return "BRADICARDIA_CRITICA", "CRITICA"
    if bpm > 130:
        return "TAQUICARDIA", "ALTA"
    if alerta:
        return "ALERTA_HARDWARE", "ALTA"
    return None, "NORMAL"

def update_heartbeat():
    estado["heartbeat"]["ultimo_latido_timestamp"] = now_iso()
    estado["heartbeat"]["estado"] = "CONECTADO"
    return estado["heartbeat"]

def check_heartbeat():
    try:
        last = datetime.fromisoformat(estado["heartbeat"]["ultimo_latido_timestamp"])
        delta = (datetime.now(timezone.utc) - last).total_seconds()
    except Exception:
        delta = 999
    if delta > 15:
        if estado["heartbeat"]["estado"] != "DESCONECTADO / RIESGO DE ENLACE":
            log_event("HEARTBEAT_PERDIDO", "Sin latido IoT por más de 15 segundos", {"segundos": delta})
        estado["heartbeat"]["estado"] = "DESCONECTADO / RIESGO DE ENLACE"
    else:
        estado["heartbeat"]["estado"] = "CONECTADO"
    return estado["heartbeat"]

def update_telemetry(bpm, g_force, vertical, alerta, device_id):
    update_heartbeat()
    estado["telemetria"].update({
        "device_id": device_id,
        "bpm": bpm,
        "g_force": g_force,
        "vertical": vertical,
        "alerta_hw": alerta,
        "timestamp": now_iso()
    })

    tipo, severidad = classify_event(bpm, g_force, vertical, alerta)

    if tipo:
        # La alerta queda pendiente: el frontend del paciente hace mitigación de 10 s.
        estado["emergencia"].update({
            "activa": True,
            "tipo": tipo,
            "severidad": severidad,
            "confirmada": False,
            "ambulancia_despachada": False,
            "timestamp": now_iso()
        })
        log_event("ALERTA_PENDIENTE_MITIGACION", "Evento crítico detectado, esperando confirmación pasiva", {
            "tipo": tipo, "bpm": bpm, "g_force": g_force, "vertical": vertical, "device_id": device_id
        })
    else:
        if not estado["emergencia"]["confirmada"] and not estado["emergencia"]["ambulancia_despachada"]:
            estado["emergencia"].update({
                "activa": False,
                "tipo": None,
                "severidad": "NORMAL",
                "confirmada": False,
                "ambulancia_despachada": False,
                "timestamp": None
            })

    log_event("TELEMETRIA", "Telemetría recibida", estado["telemetria"])
    return estado

def confirm_alert():
    if estado["emergencia"]["activa"]:
        estado["emergencia"]["confirmada"] = True
        estado["emergencia"]["timestamp_confirmacion"] = now_iso()
        log_event("EMERGENCIA_CONFIRMADA", "Emergencia confirmada por timeout o central", estado["emergencia"])
    return estado

def cancel_alert():
    estado["falsos_positivos"] += 1
    estado["emergencia"].update({
        "activa": False,
        "tipo": None,
        "severidad": "NORMAL",
        "confirmada": False,
        "ambulancia_despachada": False,
        "timestamp": None
    })
    estado["ambulancia"].update({"activa": False, "eta_min": None, "progreso": 0})
    estado["protocolo_vial"] = None
    estado["pre_ingreso"] = None
    log_event("FALSO_POSITIVO", "Paciente presionó Estoy Bien; alerta cancelada")
    return estado

def generate_geofence():
    paciente = estado["paciente"]
    hospital = estado["hospital"]
    return {
        "protocolo": "SANA-V-EMERGENCY",
        "tipo": "CAP-LIKE-GEOFENCING",
        "radio_metros": 300,
        "origen": {
            "nombre": hospital["nombre"],
            "lat": hospital["lat"],
            "lon": hospital["lon"]
        },
        "destino": {
            "direccion": paciente["direccion"],
            "lat": paciente["lat"],
            "lon": paciente["lon"]
        },
        "mensaje": "ALERTA VIAL SANA: Unidad de emergencia circulando. Despeje carriles y ceda el paso.",
        "instrucciones": [
            "Priorizar semáforos en ruta EMS",
            "Emitir alerta local dentro de la geocerca",
            "Notificar a conductores y agentes viales cercanos"
        ]
    }

def generate_pre_ingreso():
    return {
        "codigo": "PRE-INGRESO-SANA",
        "timestamp": now_iso(),
        "paciente": {
            "nombre": estado["paciente"]["nombre"],
            "edad": estado["paciente"]["edad"],
            "rh": estado["paciente"]["rh"],
            "alergias": estado["paciente"]["alergias"]
        },
        "emergencia": {
            "tipo_alerta": estado["emergencia"]["tipo"],
            "prioridad": estado["emergencia"]["severidad"],
            "bpm": estado["telemetria"]["bpm"],
            "g_force": estado["telemetria"]["g_force"],
            "ecg": estado["telemetria"].get("ecg", [])
        }
    }

def dispatch_ambulance():
    confirm_alert()
    estado["emergencia"]["ambulancia_despachada"] = True
    estado["ambulancia"].update({
        "activa": True,
        "eta_min": 7,
        "progreso": 0
    })
    estado["protocolo_vial"] = generate_geofence()
    estado["pre_ingreso"] = generate_pre_ingreso()
    log_event("DESPACHO_EMS", "Ambulancia despachada y protocolo vial activado", {
        "ambulancia": estado["ambulancia"],
        "protocolo_vial": estado["protocolo_vial"],
        "pre_ingreso": estado["pre_ingreso"]
    })
    return estado

@app.errorhandler(Exception)
def handle_error(error):
    log_event("ERROR_BACKEND", str(error))
    return jsonify({"ok": False, "error": str(error)}), 500

@app.get("/")
def index():
    return send_from_directory(FRONTEND_DIR, "index.html")

@app.get("/admin")
def admin():
    return send_from_directory(FRONTEND_DIR, "admin.html")

@app.get("/app.js")
def app_js():
    return send_from_directory(FRONTEND_DIR, "app.js")

@app.post("/api/login")
def login():
    data = request.get_json(silent=True) or {}
    usuario = data.get("usuario", "")
    password = data.get("password", "")

    for user in load_users():
        if user["usuario"] == usuario and user["password"] == password:
            estado["sesion"] = {"activa": True, "usuario": usuario, "rol": user["rol"]}
            if user["rol"] == "paciente":
                estado["paciente"].update({
                    "nombre": user["nombre"],
                    "edad": user["edad"],
                    "rh": user["rh"],
                    "alergias": user["alergias"],
                    "direccion": user["direccion"],
                    "lat": user["lat"],
                    "lon": user["lon"]
                })
            log_event("LOGIN", "Inicio de sesión exitoso", {"usuario": usuario, "rol": user["rol"]})
            return jsonify({"ok": True, "usuario": usuario, "rol": user["rol"], "paciente": estado["paciente"]})
    log_event("LOGIN_FALLIDO", "Credenciales inválidas", {"usuario": usuario})
    return jsonify({"ok": False, "error": "Credenciales inválidas"}), 401

@app.get("/api/estado")
def api_estado():
    check_heartbeat()

    # Simulación de avance de ambulancia para dashboard.
    if estado["ambulancia"]["activa"] and estado["ambulancia"]["progreso"] < 100:
        estado["ambulancia"]["progreso"] = min(100, estado["ambulancia"]["progreso"] + 2)
        restante = max(0, 100 - estado["ambulancia"]["progreso"])
        estado["ambulancia"]["eta_min"] = math.ceil(restante / 14) if restante else 0

    return jsonify({"ok": True, "estado": estado, "logs": read_logs()})

@app.get("/api/paciente")
def api_paciente_get():
    bpm = safe_int(request.args.get("bpm", 72), 72)
    g_force = safe_float(request.args.get("g", request.args.get("g_force", 1.0)), 1.0)
    vertical = to_bool(request.args.get("vertical", "1"))
    alerta = to_bool(request.args.get("alerta", "0"))
    device_id = request.args.get("device_id", "SANA-HW-001")

    return jsonify({"ok": True, "estado": update_telemetry(bpm, g_force, vertical, alerta, device_id)})

@app.post("/api/paciente")
def api_paciente_post():
    data = request.get_json(silent=True) or {}
    bpm = safe_int(data.get("bpm", 72), 72)
    g_force = safe_float(data.get("g", data.get("g_force", 1.0)), 1.0)
    vertical = bool(data.get("vertical", True))
    alerta = bool(data.get("alerta", False))
    device_id = data.get("device_id", "SANA-HW-001")
    return jsonify({"ok": True, "estado": update_telemetry(bpm, g_force, vertical, alerta, device_id)})

@app.post("/api/heartbeat")
@app.get("/api/heartbeat")
def api_heartbeat():
    return jsonify({"ok": True, "heartbeat": update_heartbeat()})

@app.post("/api/alerta/cancelar")
def api_cancelar():
    return jsonify({"ok": True, "estado": cancel_alert()})

@app.post("/api/alerta/confirmar")
def api_confirmar():
    return jsonify({"ok": True, "estado": confirm_alert()})

@app.post("/api/despachar")
def api_despachar():
    return jsonify({"ok": True, "estado": dispatch_ambulance()})

@app.get("/api/hospital/pre-ingreso")
def api_pre_ingreso():
    if estado["pre_ingreso"] is None:
        estado["pre_ingreso"] = generate_pre_ingreso()
    return jsonify(estado["pre_ingreso"])

@app.get("/api/logs")
def api_logs():
    return jsonify({"ok": True, "logs": read_logs()})

if __name__ == "__main__":
    log_event("SISTEMA", "Servidor SANA iniciado")
    app.run(host="0.0.0.0", port=5000, debug=True)
