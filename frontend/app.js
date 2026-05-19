const API_BASE = "";

const SANA = {
  usuario: null,
  polling: null,
  mitigacionTimer: null,
  mitigacionRestante: 10,

  async request(path, options = {}) {
    try {
      const res = await fetch(API_BASE + path, {
        headers: { "Content-Type": "application/json" },
        ...options
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || "Error de comunicación");
      return data;
    } catch (error) {
      console.error("SANA API ERROR:", error);
      throw error;
    }
  },

  notificar(mensaje, tipo = "info") {
    const div = document.createElement("div");
    div.className = `notificacion notificacion-${tipo}`;
    div.textContent = mensaje;
    div.style.position = "fixed";
    div.style.right = "18px";
    div.style.bottom = "18px";
    div.style.zIndex = "3000";
    document.body.appendChild(div);
    setTimeout(() => div.style.opacity = "0", 2600);
    setTimeout(() => div.remove(), 3200);
  },

  async iniciarSesion() {
    const usuario = document.getElementById("inputUsuario")?.value.trim();
    const password = document.getElementById("inputPassword")?.value.trim();
    const msg = document.getElementById("msgError");

    try {
      const data = await this.request("/api/login", {
        method: "POST",
        body: JSON.stringify({ usuario, password })
      });

      this.usuario = data;
      document.getElementById("panelLogin")?.classList.add("oculto");
      document.getElementById("panelPrincipal")?.classList.remove("oculto");
      this.setText("nombreUsuario", data.paciente?.nombre || usuario);
      document.getElementById("indicadorConexion")?.classList.add("activo");
      this.notificar("Sesión iniciada. Monitoreo activo.", "exito");
      this.iniciarPolling();
    } catch (error) {
      if (msg) {
        msg.className = "msg-error";
        msg.textContent = error.message;
      }
      this.notificar(error.message, "error");
    }
  },

  async simularCaida() {
    await this.request("/api/paciente", {
      method: "POST",
      body: JSON.stringify({
        bpm: 78,
        g_force: 4.8,
        vertical: false,
        alerta: true,
        device_id: "SANA-HW-001"
      })
    });
    this.notificar("Caída simulada: mitigación iniciada.", "info");
    await this.actualizar();
  },

  async simularProblemaCardiaco() {
    await this.request("/api/paciente", {
      method: "POST",
      body: JSON.stringify({
        bpm: 39,
        g_force: 1.0,
        vertical: true,
        alerta: true,
        device_id: "SANA-HW-001"
      })
    });
    this.notificar("BPM crítico: mitigación iniciada.", "info");
    await this.actualizar();
  },

  iniciarMitigacion(tipo) {
    const panel = document.getElementById("panelAlertaMitigacion");
    if (!panel || !panel.classList.contains("oculto")) return;

    this.mitigacionRestante = 10;
    this.setText("tipoAlertaTexto", tipo || "EVENTO CRÍTICO DETECTADO");
    this.setText("contadorRegresivo", "10");
    const barra = document.getElementById("barraTemporizador");
    if (barra) barra.style.width = "100%";
    panel.classList.remove("oculto");

    clearInterval(this.mitigacionTimer);
    this.mitigacionTimer = setInterval(async () => {
      this.mitigacionRestante--;
      this.setText("contadorRegresivo", this.mitigacionRestante);
      if (barra) barra.style.width = `${this.mitigacionRestante * 10}%`;

      if (this.mitigacionRestante <= 0) {
        clearInterval(this.mitigacionTimer);
        panel.classList.add("oculto");
        await this.confirmarEmergencia();
      }
    }, 1000);
  },

  async cancelarAlerta() {
    clearInterval(this.mitigacionTimer);
    document.getElementById("panelAlertaMitigacion")?.classList.add("oculto");
    await this.request("/api/alerta/cancelar", { method: "POST" });
    this.notificar("Falso positivo mitigado.", "exito");
    await this.actualizar();
  },

  async confirmarEmergencia() {
    await this.request("/api/alerta/confirmar", { method: "POST" });
    this.notificar("Emergencia confirmada.", "info");
    await this.actualizar();
  },

  async despacharAmbulancia() {
    await this.request("/api/despachar", { method: "POST" });
    this.notificar("Ambulancia despachada. SANA-V activo.", "exito");
    await this.actualizar();
  },

  async heartbeat() {
    try {
      await this.request("/api/heartbeat", { method: "POST" });
    } catch (_) {
      const indicador = document.getElementById("indicadorConexion");
      indicador?.classList.remove("activo");
      indicador?.classList.add("error");
    }
  },

  iniciarPolling() {
    if (this.polling) return;
    this.actualizar().catch(console.error);
    this.polling = setInterval(() => this.actualizar().catch(console.error), 2000);
    setInterval(() => this.heartbeat(), 5000);
  },

  async actualizar() {
    const data = await this.request("/api/estado");
    const estado = data.estado;

    if (document.getElementById("valorBPM")) this.renderPaciente(estado);
    if (document.getElementById("badgeEstado")) this.renderAdmin(estado);
  },

  renderPaciente(estado) {
    const bpm = estado.telemetria.bpm;
    const g = estado.telemetria.g_force;

    this.setText("valorBPM", bpm);
    this.setText("valorG", Number(g).toFixed(1));

    const bpmEl = document.getElementById("valorBPM");
    const gEl = document.getElementById("valorG");

    if (bpmEl) bpmEl.className = `valor-vital ${bpm < 40 || bpm > 130 ? "critico" : "normal"}`;
    if (gEl) gEl.className = `valor-vital ${g >= 4 ? "critico" : "normal"}`;

    const estadoVital = document.getElementById("estadoVital");
    if (estadoVital) {
      if (estado.emergencia.activa) {
        estadoVital.textContent = "● ALERTA EN MITIGACIÓN";
        estadoVital.style.color = "var(--acento-rojo)";
        if (!estado.emergencia.confirmada && !estado.emergencia.ambulancia_despachada) {
          this.iniciarMitigacion(estado.emergencia.tipo);
        }
      } else {
        estadoVital.textContent = "● MONITOREO ACTIVO";
        estadoVital.style.color = "var(--acento-verde)";
      }
    }

    const indicador = document.getElementById("indicadorConexion");
    if (indicador) {
      indicador.classList.toggle("activo", estado.heartbeat.estado === "CONECTADO");
      indicador.classList.toggle("error", estado.heartbeat.estado !== "CONECTADO");
    }
  },

  renderAdmin(estado) {
    const badge = document.getElementById("badgeEstado");

    if (badge) {
      if (estado.heartbeat.estado !== "CONECTADO") {
        badge.textContent = " Enlace perdido";
        badge.className = "badge-estado badge-desconectado";
      } else if (estado.emergencia.ambulancia_despachada) {
        badge.textContent = " Ambulancia despachada";
        badge.className = "badge-estado badge-ambulancia";
      } else if (estado.emergencia.activa) {
        badge.textContent = " Emergencia";
        badge.className = "badge-estado badge-emergencia";
      } else {
        badge.textContent = " Normal";
        badge.className = "badge-estado badge-normal";
      }
    }

    this.setText("adminNombre", estado.paciente.nombre);
    this.setText("adminEdad", estado.paciente.edad);
    this.setText("adminSangre", estado.paciente.rh);
    this.setText("adminAlergias", estado.paciente.alergias.join(", "));
    this.setText("adminDireccion", estado.paciente.direccion);
    this.setText("adminFalsosPositivos", estado.falsos_positivos);

    document.getElementById("sinPaciente")?.classList.add("oculto");
    document.getElementById("fichaPaciente")?.classList.remove("oculto");

    const panelSin = document.getElementById("panelSinEmergencia");
    const panelCon = document.getElementById("panelConEmergencia");

    if (estado.emergencia.activa) {
      panelSin?.classList.add("oculto");
      panelCon?.classList.remove("oculto");
    } else {
      panelSin?.classList.remove("oculto");
      panelCon?.classList.add("oculto");
    }

    this.setText("adminTipoEmergencia", estado.emergencia.tipo || "SIN EVENTO");
    this.setText("adminBPM", estado.telemetria.bpm);
    this.setText("adminG", Number(estado.telemetria.g_force).toFixed(1));
    this.setText("adminTimestampVitales", estado.telemetria.timestamp);

    const btnConfirmar = document.getElementById("btnConfirmarEmergencia");
    const btnDespachar = document.getElementById("btnDespacharAmbulancia");

    if (btnConfirmar) {
      btnConfirmar.disabled = !estado.emergencia.activa;
      btnConfirmar.classList.toggle("btn-activo", estado.emergencia.activa);
    }

    if (btnDespachar) {
      const enabled = estado.emergencia.activa || estado.emergencia.confirmada;
      btnDespachar.disabled = !enabled;
      btnDespachar.classList.toggle("btn-activo", enabled);
    }

    this.renderProtocolo(estado.protocolo_vial);
    this.renderHospital(estado.pre_ingreso);
    this.renderRuta(estado.ambulancia);
  },

  renderProtocolo(p) {
    const cont = document.getElementById("contenedorProtocoloVial");
    const sin = document.getElementById("sinProtocoloVial");
    if (!cont) return;

    if (!p) {
      cont.classList.add("oculto");
      if (sin) sin.classList.remove("oculto");
      return;
    }

    sin?.classList.add("oculto");
    cont.classList.remove("oculto");
    cont.innerHTML = `
      <div class="protocolo-vial-card">
        <div class="protocolo-header">
          <span class="protocolo-badge">${p.protocolo}</span>
          <span class="protocolo-estado activo">ACTIVO</span>
        </div>
        <div class="info-fila"><span>Radio</span><strong>${p.radio_metros} m</strong></div>
        <div class="info-fila"><span>Origen</span><strong>${p.origen.nombre}</strong></div>
        <div class="info-fila"><span>Destino</span><strong>${p.destino.direccion}</strong></div>
        <div class="alerta-mensaje-vial">${p.mensaje}</div>
        ${p.instrucciones.map(x => `<div class="instruccion">• ${x}</div>`).join("")}
      </div>
    `;
  },

  renderHospital(h) {
    const cont = document.getElementById("contenedorPayloadHospital");
    const sin = document.getElementById("sinPayloadHospital");
    if (!cont) return;

    if (!h) {
      cont.classList.add("oculto");
      if (sin) sin.classList.remove("oculto");
      return;
    }

    sin?.classList.add("oculto");
    cont.classList.remove("oculto");
    cont.innerHTML = `
      <div class="hospital-payload-card">
        <div class="payload-header">
          <div class="payload-icon">🏥</div>
          <div>
            <div class="payload-titulo">${h.codigo}</div>
            <div class="payload-subtitulo">Expediente transmitido al hospital receptor</div>
          </div>
          <span class="payload-badge confirmado">ENVIADO</span>
        </div>
        <div class="payload-grid">
          <div class="payload-item"><label>Paciente</label><span>${h.paciente.nombre}</span></div>
          <div class="payload-item"><label>Edad</label><span>${h.paciente.edad}</span></div>
          <div class="payload-item"><label>RH</label><span class="sangre">${h.paciente.rh}</span></div>
          <div class="payload-item"><label>Prioridad</label><span class="prioridad-critica">${h.emergencia.prioridad}</span></div>
          <div class="payload-item"><label>Alerta</label><span>${h.emergencia.tipo_alerta}</span></div>
          <div class="payload-item"><label>BPM</label><span>${h.emergencia.bpm}</span></div>
        </div>
        <div class="payload-json-preview">${JSON.stringify(h, null, 2).slice(0, 220)}...</div>
      </div>
    `;
  },

  renderRuta(ambulancia) {
    const panel = document.getElementById("panelRutaAmbulancia");
    if (!panel) return;

    if (!ambulancia.activa) {
      panel.classList.add("oculto");
      return;
    }

    panel.classList.remove("oculto");
    const progreso = ambulancia.progreso || 0;
    const barra = document.getElementById("barraRutaAmbulancia");
    const icono = document.getElementById("iconoAmbulancia");
    if (barra) barra.style.width = `${progreso}%`;
    if (icono) icono.style.left = `calc(${progreso}% - 10px)`;
    this.setText("porcentajeRuta", `${progreso}%`);
  },

  setText(id, value) {
    const el = document.getElementById(id);
    if (el) el.textContent = value ?? "—";
  }
};

window.SANA = SANA;

document.addEventListener("DOMContentLoaded", () => {
  if (document.getElementById("badgeEstado")) {
    SANA.iniciarPolling();
  }
});
