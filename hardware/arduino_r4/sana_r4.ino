#include <Wire.h>
#include <WiFiS3.h>
#include <MPU6050_light.h>

// =====================================================
// MODO PLOTTER
// true  = Serial Plotter limpio
// false = Monitor Serial con más mensajes
// =====================================================
#define PLOTTER_MODE true

// ================= WIFI =================
const char* SSID     = "A55";
const char* PASSWORD = "12345678";

// =============== SERVIDOR ===============
const char* SERVER_HOST = "10.115.12.104"; // Cambia por la IP real de tu PC
const int SERVER_PORT = 5000;
const char* SERVER_PATH = "/api/paciente";
const char* DEVICE_ID = "SANA-HW-001";

// ================ AD8232 ================
#define ECG_PIN   A0
#define LO_PLUS   10
#define LO_MINUS  11

// ================ MPU6050 ===============
#define ACCEL_CAIDA_UMBRAL 4.0
#define Z_VERTICAL_MIN     0.55
#define Z_CAIDO_MAX        0.35
#define TIEMPO_POSICION_MS 1200UL

MPU6050 mpu(Wire);
WiFiClient client;

enum EstadoPaciente {
  VERTICAL,
  CAIDO,
  INCIERTO
};

// =====================================================
// ECG MEJORADO
// =====================================================
float ecgBase = 512;
float ecgPeak = 512;
float thresholdAdaptativo = 560;

int ecgPrev = 0;
int ecgPrev2 = 0;

unsigned long lastBeatTime = 0;
unsigned long lastValidPeak = 0;

float currentBpm = 0;
float bpmFiltrado = 0;

const unsigned long REFRACTARIO_MS = 520;

const int BPM_BUFFER_SIZE = 12;
float bpmBuffer[BPM_BUFFER_SIZE];
int bpmIndex = 0;
int bpmSamples = 0;

float bpmSum = 0;
int bpmCount = 0;

// =====================================================
// MPU6050
// =====================================================
float ax = 0;
float ay = 0;
float az = 0;
float lastAccelTotal = 1.0;

float verticalSum = 0;
int verticalCount = 0;

// =====================================================
// TIMERS
// =====================================================
unsigned long windowStart = 0;
unsigned long lastAlertTime = 0;
unsigned long lastHeartbeat = 0;
unsigned long lastFastSend = 0;
unsigned long lastPlot = 0;

// =====================================================
// SETUP
// =====================================================
void setup() {
  Serial.begin(115200);

  pinMode(LO_PLUS, INPUT);
  pinMode(LO_MINUS, INPUT);

  Wire.begin();

  byte status = mpu.begin();

  while (status != 0) {
    delay(1000);
    status = mpu.begin();
  }

  delay(3000);
  mpu.calcOffsets();

  connectWiFi();

  windowStart = millis();
}

// =====================================================
// LOOP
// =====================================================
void loop() {
  unsigned long now = millis();

  EstadoPaciente estado = detectarEstado();
  leerECG();

  bool isVertical = estado == VERTICAL;

  verticalSum += isVertical ? 1.0 : 0.0;
  verticalCount++;

  // Envío rápido al dashboard cada 2 s
  if (now - lastFastSend >= 2000UL) {
    int verticalFlag = isVertical ? 1 : 0;
    float bpmEnviar = bpmFiltrado > 0 ? bpmFiltrado : 72;

    sendData(bpmEnviar, verticalFlag, lastAccelTotal);

    lastFastSend = now;
  }

  // Alerta por caída
  if (estado == CAIDO && now - lastAlertTime > 10000UL) {
    float bpmEnviar = bpmFiltrado > 0 ? bpmFiltrado : 72;

    sendAlerta(bpmEnviar, lastAccelTotal);

    lastAlertTime = now;
  }

  // Heartbeat
  if (now - lastHeartbeat >= 5000UL) {
    sendHeartbeat();
    lastHeartbeat = now;
  }

  // Promedio cada 30 s
  if (now - windowStart >= 30000UL) {
    float avgBpm = bpmCount > 0 ? bpmSum / bpmCount : bpmFiltrado;

    if (avgBpm <= 0) avgBpm = 72;

    float avgVertical = verticalCount > 0 ? verticalSum / verticalCount : 1;
    int verticalFlag = avgVertical >= 0.5 ? 1 : 0;

    sendData(avgBpm, verticalFlag, lastAccelTotal);

    bpmSum = 0;
    bpmCount = 0;
    verticalSum = 0;
    verticalCount = 0;
    windowStart = now;
  }

  // Serial Plotter limpio
  if (now - lastPlot >= 50) {
    imprimirPlotter(estado);
    lastPlot = now;
  }

  delay(5);
}

// =====================================================
// DETECCIÓN DE POSICIÓN
// =====================================================
EstadoPaciente detectarEstado() {
  static unsigned long inicioCaido = 0;
  static unsigned long inicioVertical = 0;

  mpu.update();

  ax = mpu.getAccX();
  ay = mpu.getAccY();
  az = mpu.getAccZ();

  lastAccelTotal = sqrt(ax * ax + ay * ay + az * az);

  if (lastAccelTotal < 0.2) {
    return INCIERTO;
  }

  float zNorm = abs(az) / lastAccelTotal;

  bool impactoFuerte = lastAccelTotal >= ACCEL_CAIDA_UMBRAL;
  bool pareceVertical = zNorm >= Z_VERTICAL_MIN;
  bool pareceCaido = zNorm <= Z_CAIDO_MAX;

  unsigned long now = millis();

  if (impactoFuerte || pareceCaido) {
    if (inicioCaido == 0) inicioCaido = now;
    inicioVertical = 0;

    if (now - inicioCaido >= TIEMPO_POSICION_MS) {
      return CAIDO;
    }

    return INCIERTO;
  }

  if (pareceVertical) {
    if (inicioVertical == 0) inicioVertical = now;
    inicioCaido = 0;

    if (now - inicioVertical >= TIEMPO_POSICION_MS) {
      return VERTICAL;
    }

    return INCIERTO;
  }

  inicioCaido = 0;
  inicioVertical = 0;

  return INCIERTO;
}

// =====================================================
// ECG + BPM CON UMBRAL ADAPTATIVO
// =====================================================
void leerECG() {
  if (digitalRead(LO_PLUS) == HIGH || digitalRead(LO_MINUS) == HIGH) {
    return;
  }

  int ecgVal = analogRead(ECG_PIN);
  unsigned long now = millis();

  // Línea base lenta
  ecgBase = ecgBase * 0.995 + ecgVal * 0.005;

  // Pico dinámico
  if (ecgVal > ecgPeak) {
    ecgPeak = ecgVal;
  } else {
    ecgPeak = ecgPeak * 0.995 + ecgVal * 0.005;
  }

  thresholdAdaptativo = ecgBase + (ecgPeak - ecgBase) * 0.60;

  int pendiente1 = ecgVal - ecgPrev;
  int pendiente2 = ecgPrev - ecgPrev2;

  bool cruzaUmbral = ecgPrev < thresholdAdaptativo && ecgVal >= thresholdAdaptativo;
  bool pendienteFuerte = pendiente1 > 4 || pendiente2 > 4;
  bool fueraRefractario = now - lastValidPeak > REFRACTARIO_MS;

  if (cruzaUmbral && pendienteFuerte && fueraRefractario) {
    if (lastBeatTime > 0) {
      unsigned long rr = now - lastBeatTime;

      // Para presentación en reposo: 40 a 130 BPM aprox.
      if (rr >= 460 && rr <= 1500) {
        currentBpm = 60000.0 / rr;

        if (currentBpm >= 40 && currentBpm <= 130) {
          agregarBpm(currentBpm);
        }
      }
    }

    lastBeatTime = now;
    lastValidPeak = now;
  }

  ecgPrev2 = ecgPrev;
  ecgPrev = ecgVal;

  if (lastBeatTime > 0 && now - lastBeatTime > 5000) {
    currentBpm = 0;
  }
}

// =====================================================
// PROMEDIO MÓVIL + FILTRO SUAVE
// =====================================================
void agregarBpm(float bpm) {
  if (bpm < 40 || bpm > 130) return;

  if (bpmFiltrado > 0 && abs(bpm - bpmFiltrado) > 20) {
    return;
  }

  bpmBuffer[bpmIndex] = bpm;
  bpmIndex = (bpmIndex + 1) % BPM_BUFFER_SIZE;

  if (bpmSamples < BPM_BUFFER_SIZE) {
    bpmSamples++;
  }

  float suma = 0;

  for (int i = 0; i < bpmSamples; i++) {
    suma += bpmBuffer[i];
  }

  float promedio = suma / bpmSamples;

  if (bpmFiltrado == 0) {
    bpmFiltrado = promedio;
  } else {
    bpmFiltrado = bpmFiltrado * 0.90 + promedio * 0.10;
  }

  bpmSum += bpmFiltrado;
  bpmCount++;
}

// =====================================================
// SERIAL PLOTTER
// =====================================================
void imprimirPlotter(EstadoPaciente estado) {
  int ecgVal = analogRead(ECG_PIN);

  float zNorm = 0;
  if (lastAccelTotal > 0.2) {
    zNorm = abs(az) / lastAccelTotal;
  }

  int verticalPlot = estado == VERTICAL ? 100 : 0;
  int caidoPlot = estado == CAIDO ? 100 : 0;

  // IMPORTANTE:
  // No imprimir texto extra si usas Serial Plotter.
  Serial.print("ECG:");
  Serial.print(ecgVal);

  Serial.print(",TH:");
  Serial.print(thresholdAdaptativo);

  Serial.print(",BPM:");
  Serial.print(bpmFiltrado);

  Serial.print(",BPMinst:");
  Serial.print(currentBpm);

  Serial.print(",Gx100:");
  Serial.print(lastAccelTotal * 100);

  Serial.print(",Znormx100:");
  Serial.print(zNorm * 100);

  Serial.print(",Vertical:");
  Serial.print(verticalPlot);

  Serial.print(",Caido:");
  Serial.println(caidoPlot);
}

// =====================================================
// ENVÍO NORMAL
// =====================================================
void sendData(float bpm, int vertical, float gForce) {
  String path =
    String(SERVER_PATH)
    + "?bpm=" + String(bpm, 1)
    + "&vertical=" + String(vertical)
    + "&alerta=0"
    + "&g=" + String(gForce, 2)
    + "&device_id=" + String(DEVICE_ID);

  httpGET(path);
}

// =====================================================
// ENVÍO ALERTA
// =====================================================
void sendAlerta(float bpm, float gForce) {
  String path =
    String(SERVER_PATH)
    + "?bpm=" + String(bpm, 1)
    + "&vertical=0"
    + "&alerta=1"
    + "&g=" + String(gForce, 2)
    + "&device_id=" + String(DEVICE_ID);

  httpGET(path);
}

// =====================================================
// HEARTBEAT
// =====================================================
void sendHeartbeat() {
  httpGET("/api/heartbeat");
}

// =====================================================
// HTTP GET SIN ENSUCIAR SERIAL PLOTTER
// =====================================================
bool httpGET(String path) {
  if (WiFi.status() != WL_CONNECTED) {
    connectWiFi();
  }

  if (WiFi.status() != WL_CONNECTED) {
    return false;
  }

  if (client.connect(SERVER_HOST, SERVER_PORT)) {
    client.print(
      "GET " + path + " HTTP/1.1\r\n"
      "Host: " + String(SERVER_HOST) + "\r\n"
      "Connection: close\r\n\r\n"
    );

    unsigned long timeout = millis();

    while (client.connected() && millis() - timeout < 800) {
      while (client.available()) {
        client.read();
        timeout = millis();
      }
    }

    client.stop();
    return true;
  }

  return false;
}

// =====================================================
// WIFI
// =====================================================
void connectWiFi() {
  WiFi.begin(SSID, PASSWORD);

  unsigned long start = millis();

  while (WiFi.status() != WL_CONNECTED && millis() - start < 8000UL) {
    delay(300);
  }
}